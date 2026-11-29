"""Ganchos do rodízio no upstream.

- ``rotate_before_upload``: chamado pelo agendador logo antes de mandar o arquivo para a impressora. Escolhe o
  local da linha, troca o arquivo por uma cópia com o G-code ajustado e reserva o local na memória. Quando a
  peça não cabe com as linhas que já estão na placa, marca o item da fila como falho e avisa por Web Push.
- ``on_print_start``: chamado quando a impressora anuncia o início. Confirma a reserva ou, se a impressão não
  veio do rodízio (Bambu Studio, Handy, tela da impressora), marca o local de fábrica como usado.

Nenhum dos dois levanta exceção para o upstream.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import os
import pathlib
import tempfile
import zipfile
from dataclasses import dataclass
from typing import Any

from . import planner, store
from .layout import MARGIN_ROW_X, Slot, build_slots

log = logging.getLogger("custom.purge_rotation")

# A grade foi medida na placa de 256 x 256 mm da A1; outros modelos seguem sem rodízio.
MODELS = {"A1"}
PLOT_PREFIX = "penplot_"  # trabalhos do plotter de caneta não desenham linha de purga
PLAN_TIMEOUT = 180.0
LOW_FREE = 2  # avisa quando restam até tantos locais
MARGIN_SLOTS = len(MARGIN_ROW_X)  # os primeiros locais ficam na margem da frente, fora da área útil

_tasks: set[asyncio.Task] = set()


def enabled() -> bool:
    """Interruptor geral: ``BAMBUDDY_CUSTOM_PURGE_ROTATION=0`` desliga (o padrão é ligado)."""
    return os.environ.get("BAMBUDDY_CUSTOM_PURGE_ROTATION", "on").strip().lower() not in ("off", "0", "false", "no")


def supports(model: str | None) -> bool:
    return (model or "").strip().upper() in MODELS


def _is_plot(name: str | None) -> bool:
    return pathlib.PurePosixPath(str(name or "")).name.startswith(PLOT_PREFIX)


def _job_name(filename: str) -> str:
    return filename.replace(".gcode.3mf", "").replace(".3mf", "")


def _push(title: str, body: str, *, urgent: bool = False, tag: str | None = None) -> None:
    """Web Push para todos os aparelhos, sem segurar quem chamou."""

    async def send() -> None:
        try:
            from backend.app.custom.webpush.provider import notify

            await notify(None, title, body, "/", tag, urgent=urgent)
        except Exception:
            log.exception("rodízio: falha ao mandar o aviso '%s'", title)

    try:
        task = asyncio.get_running_loop().create_task(send())
    except RuntimeError:
        return
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


@dataclass
class _Prepared:
    plan: planner.Plan
    path: pathlib.Path | None  # cópia do 3MF com o G-code novo; None = o arquivo segue como está


def _md5_like(original: bytes | None, payload: bytes) -> bytes:
    """O ``.gcode.md5`` da impressora (hex maiúsculo, sem quebra de linha), no formato do arquivo de origem."""
    digest = hashlib.md5(payload, usedforsecurity=False).hexdigest()
    if original is None:
        return digest.upper().encode("ascii")
    text = original.decode("ascii", errors="replace")
    body = text.strip()
    if not body or body == body.upper():
        digest = digest.upper()
    return (digest + text[len(text.rstrip()) :]).encode("ascii")


def _prepare(source: pathlib.Path, plate_id: int | None, used: set[int], slots: list[Slot]) -> _Prepared:
    """Lê o G-code da placa, decide o local e, se preciso, grava a cópia do 3MF. Roda fora do laço de eventos."""
    from backend.app.utils.threemf_tools import default_plate_gcode_name, select_plate_gcode_name

    with zipfile.ZipFile(source) as archive:
        names = archive.namelist()
        target = select_plate_gcode_name(names, plate_id) or default_plate_gcode_name(names)
        if target is None:
            raise ValueError("o arquivo não tem G-code")
        text = archive.read(target).decode("utf-8", errors="surrogateescape")
        plan = planner.plan(text, used, slots)
        if plan.block or plan.gcode is None:
            return _Prepared(plan, None)

        payload = plan.gcode.encode("utf-8", errors="surrogateescape")
        md5_name = target + ".md5"
        md5_value = _md5_like(archive.read(md5_name) if md5_name in names else None, payload)
        with tempfile.NamedTemporaryFile(delete=False, suffix=".3mf") as tmp:
            path = pathlib.Path(tmp.name)
        try:
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as out:
                for name in names:
                    info = archive.getinfo(name)
                    if name == target:
                        out.writestr(info, payload)
                    elif name == md5_name:
                        out.writestr(info, md5_value)
                    else:
                        out.writestr(info, archive.read(name))
            with zipfile.ZipFile(path) as check:
                if check.namelist() != names or check.read(target) != payload:
                    raise ValueError("a cópia do 3MF não confere com o G-code novo")
        except Exception:
            path.unlink(missing_ok=True)
            raise
    return _Prepared(plan, path)


async def _block(scheduler: Any, db: Any, item: Any, printer: Any, filename: str, message: str, temp: Any) -> None:
    """Barra a impressão do mesmo jeito que o upstream barra um bico errado, e avisa no celular."""
    if temp is not None:
        with contextlib.suppress(OSError):
            pathlib.Path(temp).unlink(missing_ok=True)
    if not await scheduler._fail_dispatch(db, item, message):
        return  # cancelado no meio do caminho
    log.warning("Queue item %s: barrado pelo rodízio da linha de purga: %s", item.id, message)
    job = _job_name(filename)
    try:
        from backend.app.services.notification_service import notification_service

        await notification_service.on_queue_job_failed(
            job_name=job, printer_id=printer.id, printer_name=printer.name, reason=message, db=db
        )
    except Exception:
        log.exception("rodízio: falha no aviso de fila do upstream")
    try:
        from backend.app.core.websocket import ws_manager

        await ws_manager.send_queue_item_failed(
            user_id=item.created_by_id, queue_item_id=item.id, printer_id=item.printer_id, reason="purge_rotation"
        )
    except Exception:
        pass  # o toast é melhor esforço
    _push(f"Impressão barrada: {job}", message, urgent=True, tag=f"purge-rotation-{printer.id}")
    try:
        await scheduler._power_off_if_needed(db, item)
    except Exception:
        log.exception("rodízio: falha ao agendar o desligamento")


async def rotate_before_upload(
    scheduler: Any,
    db: Any,
    item: Any,
    printer: Any,
    filename: str,
    file_path: Any,
    plate_id: int | None,
    injected_path: Any,
) -> tuple[Any, Any] | None:
    """Devolve ``(file_path, injected_path)`` para o envio; ``None`` quando a impressão foi barrada."""
    unchanged = (file_path, injected_path)
    try:
        if not enabled() or not supports(getattr(printer, "model", None)) or _is_plot(filename):
            return unchanged
    except Exception:
        log.exception("rodízio: falha ao decidir se vale para esta impressão")
        return unchanged

    try:
        state = store.get(printer.id)
        if not state["enabled"]:
            return unchanged
        store.release_redispatch(printer.id, item.id)
        used = store.used_numbers(printer.id)
        slots = build_slots(state["inner_rows"])
    except Exception as exc:
        log.exception("rodízio: memória ilegível")
        await _block(
            scheduler,
            db,
            item,
            printer,
            filename,
            f"{planner.PREFIX}não consegui ler a memória dos locais ({exc}). Confira a placa e o arquivo "
            "data/custom/purge_rotation.json.",
            injected_path,
        )
        return None

    prepared: _Prepared | None = None
    block: str | None = None
    try:
        prepared = await asyncio.wait_for(
            asyncio.to_thread(_prepare, pathlib.Path(file_path), plate_id, used, slots), PLAN_TIMEOUT
        )
        block = prepared.plan.block
    except Exception as exc:
        log.exception("rodízio: falha ao conferir %s", filename)
        if used:
            block = (
                f"{planner.PREFIX}não consegui conferir este arquivo ({type(exc).__name__}) e há linhas antigas "
                f"na placa. {planner.CLEAN_HINT}"
            )
    if block:
        await _block(scheduler, db, item, printer, filename, block, injected_path)
        return None

    plan = prepared.plan if prepared else None
    number = plan.slot.number if plan and plan.slot else 1
    new_path = prepared.path if prepared else None
    try:
        store.reserve(printer.id, number, queue_item_id=item.id, name=filename, rotated=new_path is not None)
        free = len(slots) - len(store.used_numbers(printer.id) & {slot.number for slot in slots})
    except Exception as exc:
        log.exception("rodízio: falha ao gravar a memória")
        if new_path is not None:
            new_path.unlink(missing_ok=True)
        await _block(
            scheduler,
            db,
            item,
            printer,
            filename,
            f"{planner.PREFIX}não consegui gravar a memória dos locais ({exc}).",
            injected_path,
        )
        return None

    log.info(
        "Queue item %s: linha de purga no local %s (%s; reconhecido=%s; folga da peça=%s)",
        item.id,
        number,
        "G-code ajustado" if new_path is not None else "arquivo intacto",
        plan.recognized if plan else None,
        None if plan is None or plan.body_clearance is None else round(plan.body_clearance, 1),
    )
    if free <= LOW_FREE:
        left = (
            "não resta nenhum local livre"
            if free <= 0
            else f"resta{'m' if free > 1 else ''} {free} loca{'is' if free > 1 else 'l'}"
        )
        _push(
            "Linha de purga: locais acabando",
            f"Depois desta impressão {left}. {planner.CLEAN_HINT}",
            tag=f"purge-rotation-low-{printer.id}",
        )
    if new_path is None:
        return unchanged
    if injected_path is not None:
        with contextlib.suppress(OSError):
            pathlib.Path(injected_path).unlink(missing_ok=True)
    return (new_path, new_path)


def on_print_start(printer_id: int, data: dict | None) -> None:
    """A impressora anunciou um início: confirma a reserva ou registra a impressão vinda de fora."""
    try:
        if not enabled():
            return
        info = data or {}
        filename = str(info.get("filename") or "")
        subtask = str(info.get("subtask_name") or "")
        if _is_plot(filename) or _is_plot(subtask):
            return
        key = pathlib.PurePosixPath(subtask or filename).name or None
        before = store.used_numbers(printer_id)
        outcome = store.print_started(printer_id, key)
        if outcome is None:
            return
        log.info("rodízio: início na impressora %s: %s", printer_id, outcome)
        if outcome["kind"] == "external" and before:
            # Linha dentro da área útil (locais 3 em diante) fica no caminho do bico: aviso urgente, enquanto a
            # impressora ainda está aquecendo e dá tempo de pausar.
            inside = any(number > MARGIN_SLOTS for number in before)
            _push(
                "Impressão fora do rodízio da linha de purga",
                "Ela não passou pelo Bambuddy: a linha vai no local de fábrica e o bico sai dali a 0,2 mm de "
                "altura, podendo arrastar linhas antigas. "
                + (
                    "Há linhas dentro da área útil: pause e limpe antes da 1ª camada."
                    if inside
                    else "Confira a 1ª camada."
                ),
                urgent=inside,
                tag=f"purge-rotation-ext-{printer_id}",
            )
    except Exception:
        log.exception("rodízio: falha ao registrar o início da impressão")
