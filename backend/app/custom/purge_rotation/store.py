"""A "memória" do rodízio: quais locais já têm linha de purga, por impressora.

Fica em ``data/custom/purge_rotation.json`` (volume de dados; sem tabela nova). Um local passa a "usado" no
momento em que o Bambuddy manda a impressão (reserva) e é confirmado quando a impressora anuncia o início.
A reserva não é desfeita sozinha: se o envio falhar, o local fica gasto (erro para o lado seguro) e o dono
pode liberá-lo na tela. ``reset`` é o botão "Limpei as linhas".
"""

from __future__ import annotations

import json
import pathlib
import threading
import time
from datetime import datetime, timezone
from typing import Any

from .layout import MAX_INNER_ROWS

# Tempo entre mandar o arquivo e a impressora anunciar o início (o envio por FTP pode levar minutos).
PENDING_SECONDS = 900
# Dois avisos de início com o mesmo arquivo dentro deste intervalo são a mesma impressão (a impressora repete o
# aviso quando reconecta no meio de um trabalho).
SAME_START_SECONDS = 12 * 3600


class StoreError(RuntimeError):
    """O arquivo da memória existe mas não dá para ler: melhor parar do que esquecer onde há linhas."""


_lock = threading.RLock()


def _path() -> pathlib.Path:
    from backend.app.core.config import settings

    return pathlib.Path(settings.base_dir) / "custom" / "purge_rotation.json"


def _load() -> dict[str, Any]:
    path = _path()
    try:
        raw = path.read_text()
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise StoreError(f"não consegui ler {path.name}: {exc}") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise StoreError(f"{path.name} está corrompido: {exc}") from exc
    if not isinstance(data, dict):
        raise StoreError(f"{path.name} não tem o formato esperado")
    return data


def _save(data: dict[str, Any]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False))
    tmp.replace(path)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _entry(data: dict[str, Any], printer_id: int) -> dict[str, Any]:
    entry = data.setdefault(str(printer_id), {})
    entry.setdefault("enabled", False)
    rows = entry.get("inner_rows")
    entry["inner_rows"] = rows if isinstance(rows, int) and 0 <= rows <= MAX_INNER_ROWS else MAX_INNER_ROWS
    if not isinstance(entry.get("used"), dict):
        entry["used"] = {}
    entry.setdefault("pending", None)
    entry.setdefault("cleaned_at", None)
    entry.setdefault("last_start", None)
    return entry


def get(printer_id: int) -> dict[str, Any]:
    """Estado da impressora (cópia; sempre com todas as chaves)."""
    with _lock:
        return json.loads(json.dumps(_entry(_load(), printer_id)))


def used_numbers(printer_id: int) -> set[int]:
    return {int(number) for number in get(printer_id)["used"]}


def configure(printer_id: int, *, enabled: bool | None = None, inner_rows: int | None = None) -> dict[str, Any]:
    with _lock:
        data = _load()
        entry = _entry(data, printer_id)
        if enabled is not None:
            entry["enabled"] = bool(enabled)
        if inner_rows is not None:
            entry["inner_rows"] = max(0, min(MAX_INNER_ROWS, int(inner_rows)))
        _save(data)
        return json.loads(json.dumps(entry))


def set_used(printer_id: int, slot: int, used: bool, *, source: str = "manual", name: str | None = None) -> None:
    """Marca ou libera um local à mão (a tela) ou por uma impressão iniciada fora do Bambuddy."""
    with _lock:
        data = _load()
        entry = _entry(data, printer_id)
        if used:
            entry["used"][str(slot)] = {"at": _now(), "source": source, "name": name, "confirmed": True}
        else:
            entry["used"].pop(str(slot), None)
            if (entry.get("pending") or {}).get("slot") == slot:
                entry["pending"] = None
        _save(data)


def reset(printer_id: int) -> int:
    """ "Limpei as linhas": todos os locais voltam a livres. Devolve quantos estavam usados."""
    with _lock:
        data = _load()
        entry = _entry(data, printer_id)
        count = len(entry["used"])
        entry["used"] = {}
        entry["pending"] = None
        entry["cleaned_at"] = _now()
        _save(data)
        return count


def release_redispatch(printer_id: int, queue_item_id: int | None) -> int | None:
    """O mesmo item da fila está sendo enviado de novo sem a impressão ter começado: devolve o local reservado."""
    if queue_item_id is None:
        return None
    with _lock:
        data = _load()
        entry = _entry(data, printer_id)
        pending = entry.get("pending") or {}
        slot = pending.get("slot")
        if pending.get("queue_item_id") != queue_item_id or slot is None:
            return None
        if (entry["used"].get(str(slot)) or {}).get("confirmed") is False:
            entry["used"].pop(str(slot), None)
        entry["pending"] = None
        _save(data)
        return int(slot)


def reserve(printer_id: int, slot: int, *, queue_item_id: int | None, name: str | None, rotated: bool) -> None:
    """Reserva o local para a impressão que está sendo enviada."""
    with _lock:
        data = _load()
        entry = _entry(data, printer_id)
        previous = entry["used"].get(str(slot)) or {}
        entry["used"][str(slot)] = {
            "at": _now(),
            "source": "dispatch",
            "name": name,
            "confirmed": False,
            "rotated": rotated,
            # Linha sobre linha (início não reconhecido com o local de fábrica já ocupado).
            "overlap": bool(previous),
        }
        entry["pending"] = {"slot": slot, "queue_item_id": queue_item_id, "at": time.time(), "name": name}
        _save(data)


def print_started(printer_id: int, key: str | None) -> dict[str, Any] | None:
    """A impressora anunciou um início. Confirma a reserva ou registra uma impressão vinda de fora.

    Devolve ``{"kind": "dispatch"|"external", "slot": n, "overlap": bool}``; ``None`` quando o rodízio está
    desligado ou o aviso repete o início já registrado.
    """
    with _lock:
        data = _load()
        entry = _entry(data, printer_id)
        if not entry["enabled"]:
            return None
        now = time.time()
        last = entry.get("last_start") or {}
        pending = entry.get("pending") or {}
        slot = pending.get("slot")
        if slot is not None and now - float(pending.get("at") or 0) <= PENDING_SECONDS:
            record = entry["used"].setdefault(
                str(slot), {"at": _now(), "source": "dispatch", "name": pending.get("name")}
            )
            record["confirmed"] = True
            entry["pending"] = None
            entry["last_start"] = {"key": key, "at": now}
            _save(data)
            return {"kind": "dispatch", "slot": int(slot), "overlap": bool(record.get("overlap"))}
        if key and last.get("key") == key and now - float(last.get("at") or 0) < SAME_START_SECONDS:
            return None
        # Impressão que não passou pelo rodízio (Bambu Studio, Handy, tela da impressora): a linha foi no local
        # de fábrica.
        entry["last_start"] = {"key": key, "at": now}
        entry["pending"] = None
        overlap = "1" in entry["used"]
        entry["used"]["1"] = {"at": _now(), "source": "external", "name": key, "confirmed": True, "overlap": overlap}
        _save(data)
        return {"kind": "external", "slot": 1, "overlap": overlap}
