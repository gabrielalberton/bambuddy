"""custom(purge-rotation): o gancho dentro do ``_start_print`` de verdade (banco em memória, envio simulado)."""

from __future__ import annotations

import pathlib
import zipfile
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.app.custom.purge_rotation import hooks, planner, store

START = (pathlib.Path(__file__).parent / "fixtures" / "a1_factory_start_20260513.gcode").read_text()
BODY = "\n".join(
    [
        "G90",
        "M83",
        "G1 E-.8 F1800",
        "G1 X100 Y110 F42000",
        "G1 Z.4",
        "G1 Z.2",
        "G1 E.8 F1800",
        "G1 X150 Y110 E1 F3000",
        "G1 X150 Y150 E1",
        "G1 Z10 F900",
        "; EXECUTABLE_BLOCK_END",
        "",
    ]
)


@pytest.fixture
async def case(tmp_path, monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import backend.app.models  # noqa: F401 - preenche Base.metadata
    from backend.app.core.database import Base
    from backend.app.models.archive import PrintArchive
    from backend.app.models.print_queue import PrintQueueItem
    from backend.app.models.printer import Printer

    monkeypatch.setattr(store, "_path", lambda: tmp_path / "purge_rotation.json")
    monkeypatch.delenv("BAMBUDDY_CUSTOM_PURGE_ROTATION", raising=False)
    pushes: list[tuple] = []
    monkeypatch.setattr(hooks, "_push", lambda title, body, **kw: pushes.append((title, body, kw)))

    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_maker = async_sessionmaker(engine, expire_on_commit=False)

    base_dir = tmp_path / "case"
    relative = pathlib.Path("archives") / "peca.gcode.3mf"
    source = base_dir / relative
    source.parent.mkdir(parents=True)
    with zipfile.ZipFile(source, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Metadata/plate_1.gcode", START + BODY)
        archive.writestr("Metadata/plate_1.gcode.md5", "0" * 32)

    async with session_maker() as db:
        printer = Printer(
            name="A1", serial_number="SERIAL", ip_address="192.0.2.10", access_code="12345678", model="A1"
        )
        db.add(printer)
        await db.flush()
        row = PrintArchive(
            printer_id=printer.id,
            filename="peca.gcode.3mf",
            file_path=str(relative),
            file_size=source.stat().st_size,
            status="completed",
        )
        db.add(row)
        await db.flush()
        item = PrintQueueItem(printer_id=printer.id, archive_id=row.id, status="pending")
        db.add(item)
        await db.commit()
        ids = SimpleNamespace(printer=printer.id, item=item.id)

    try:
        yield SimpleNamespace(session_maker=session_maker, base_dir=base_dir, source=source, ids=ids, pushes=pushes)
    finally:
        await engine.dispose()


async def _dispatch(case):
    """Roda um ``_start_print`` cujo envio falha depois de guardar o que seria mandado para a impressora."""
    import backend.app.services.print_scheduler as scheduler_module
    from backend.app.models.print_queue import PrintQueueItem
    from backend.app.services.print_scheduler import PrintScheduler
    from backend.tests._fixtures.background_tasks import discarding_spawn_patch

    sent: list[SimpleNamespace] = []

    async def upload(*args, **_kwargs):
        path = pathlib.Path(args[2])
        with zipfile.ZipFile(path) as archive:
            sent.append(SimpleNamespace(path=path, gcode=archive.read("Metadata/plate_1.gcode").decode()))
        return False

    notify = AsyncMock()
    scheduler = PrintScheduler()
    async with case.session_maker() as db:
        item = await db.get(PrintQueueItem, case.ids.item)
        patches = [
            patch.object(scheduler_module.settings, "base_dir", case.base_dir),
            patch("backend.app.services.print_scheduler.printer_manager.is_connected", MagicMock(return_value=True)),
            patch("backend.app.services.print_scheduler.printer_manager.get_status", MagicMock(return_value=None)),
            patch(
                "backend.app.services.print_scheduler.get_ftp_retry_settings",
                AsyncMock(return_value=(False, 0, 0, 1.0)),
            ),
            patch("backend.app.services.print_scheduler.delete_file_async", AsyncMock(return_value=True)),
            patch("backend.app.services.print_scheduler.upload_file_async", upload),
            patch("backend.app.services.print_scheduler.notification_service.on_queue_job_failed", notify),
            discarding_spawn_patch(),
            patch.object(scheduler, "_propagate_owner_to_printer_manager", AsyncMock()),
            patch.object(scheduler, "_power_off_if_needed", AsyncMock()),
            patch.object(scheduler, "_preheat_and_soak", AsyncMock()),
        ]
        with ExitStack() as stack:
            for item_patch in patches:
                stack.enter_context(item_patch)
            await scheduler._start_print(db, item)
        refreshed = await db.get(PrintQueueItem, case.ids.item)
        return SimpleNamespace(sent=sent, item=refreshed, notify=notify)


async def test_agendador_manda_a_copia_com_a_linha_no_proximo_local(case):
    store.configure(case.ids.printer, enabled=True)
    store.set_used(case.ids.printer, 1, True)
    result = await _dispatch(case)
    assert len(result.sent) == 1
    sent = result.sent[0]
    assert sent.path != case.source and "[rodizio] local 2" in sent.gcode and "G0 X35 Y-0.5 F30000" in sent.gcode
    assert not sent.path.exists()  # o upstream apaga a cópia depois do envio
    with zipfile.ZipFile(case.source) as original:  # o arquivo guardado não muda
        assert "[rodizio]" not in original.read("Metadata/plate_1.gcode").decode()
    record = store.get(case.ids.printer)["used"]["2"]
    assert (record["confirmed"], record["rotated"]) == (False, True)
    assert store.get(case.ids.printer)["pending"]["queue_item_id"] == case.ids.item


async def test_agendador_com_rodizio_desligado_manda_o_arquivo_original(case):
    result = await _dispatch(case)
    assert [sent.path for sent in result.sent] == [case.source]
    assert "[rodizio]" not in result.sent[0].gcode and store.used_numbers(case.ids.printer) == set()


async def test_agendador_barra_sem_local_livre_e_nao_manda_nada(case):
    store.configure(case.ids.printer, enabled=True)
    for number in range(1, 19):
        store.set_used(case.ids.printer, number, True)
    result = await _dispatch(case)
    assert result.sent == []
    assert result.item.status == "failed" and planner.CLEAN_HINT in result.item.error_message
    assert result.notify.await_args.kwargs["reason"] == result.item.error_message
    assert case.pushes and case.pushes[0][2]["urgent"] is True
