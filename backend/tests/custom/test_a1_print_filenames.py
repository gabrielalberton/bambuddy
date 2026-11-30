import io
import re
import zipfile
from unittest.mock import AsyncMock, patch

import pytest

from backend.app.custom.a1_print_filenames import (
    cleanup_filename,
    dispatch_filename,
    dispatch_name_forms,
    normalize_filename,
)
from backend.tests.unit.test_library_dispatch_reuses_archive import (
    _start,
    case as dispatch_case,  # noqa: F401
)

LONG_STEM = "Cute chibi figurine, " + "smooth matte resin finish, " * 5
LONG_NAME = LONG_STEM + "A1 0.4mm 0.20mm PLA 1h26m.gcode.3mf"


@pytest.fixture(autouse=True)
def enable_a1_filenames(monkeypatch):
    monkeypatch.setenv("BAMBUDDY_CUSTOM_A1_PRINT_FILENAMES", "1")


@pytest.mark.parametrize("filename", [LONG_NAME, "Peça #1?.3mf", "打印模型.gcode", LONG_STEM + ".GCODE.3MF"])
def test_names_are_stable_and_short_on_the_wire(filename):
    normalized = normalize_filename(filename)
    remote = dispatch_filename(filename)

    assert normalized == normalize_filename(normalized)
    assert remote == dispatch_filename(normalized)
    assert len(remote.encode("ascii")) <= 55
    assert re.fullmatch(r"[A-Za-z0-9_.-]+\.3mf", remote)


def test_similar_long_names_get_different_suffixes():
    assert dispatch_filename(LONG_NAME) != dispatch_filename(LONG_NAME.replace("1h26m", "1h28m"))
    assert normalize_filename("Peça complexa.stl") == "Peça complexa.stl"
    assert dispatch_filename("FarmLoop raspador sem TPU - A1 0.4 PETG 240C 0.20mm.gcode.3mf") == (
        "FarmLoop_raspador_sem_TPU_-_A1_0.4_PETG_240C_0.20mm.3mf"
    )


def test_feature_can_be_disabled(monkeypatch):
    monkeypatch.setenv("BAMBUDDY_CUSTOM_A1_PRINT_FILENAMES", "0")
    assert normalize_filename(LONG_NAME) == LONG_NAME
    assert dispatch_filename(LONG_NAME).startswith("Cute_chibi_figurine,")
    assert dispatch_name_forms(LONG_NAME) == ()


def _sliced_3mf():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Metadata/plate_1.gcode", "G90\nG1 X10 Y20 Z0.2\n")
    return buffer.getvalue()


async def test_upload_stores_the_short_name_immediately(async_client, db_session):
    from backend.app.api.routes.library import to_absolute_path
    from backend.app.models.library import LibraryFile

    content = _sliced_3mf()
    response = await async_client.post("/api/v1/library/files", files={"file": (LONG_NAME, content)})

    assert response.status_code == 200, response.text
    row = await db_session.get(LibraryFile, response.json()["id"])
    assert response.json()["filename"] == row.filename == normalize_filename(LONG_NAME)
    assert row.file_type == "gcode.3mf"
    assert to_absolute_path(row.file_path).read_bytes() == content


async def test_archives_upload_uses_the_short_filename(async_client):
    response = await async_client.post("/api/v1/archives/upload", files={"file": (LONG_NAME, _sliced_3mf())})

    assert response.status_code == 200, response.text
    assert response.json()["filename"] == normalize_filename(LONG_NAME)


async def test_library_slicing_stores_the_short_name(db_session, monkeypatch):
    from backend.app.api.routes import library
    from backend.app.schemas.slicer import SliceRequest
    from backend.app.services.slicer_api import SliceResult

    content = _sliced_3mf()
    slicer = AsyncMock(return_value=(SliceResult(content, 3600, 12.5, 4200.0), False))
    monkeypatch.setattr(library, "_run_slicer_with_fallback", slicer)
    monkeypatch.setattr(library, "inject_plate_thumbnails_if_missing", lambda data: data)

    source = LONG_NAME.removesuffix(".gcode.3mf") + ".3mf"
    result = await library.slice_and_persist(
        db_session,
        model_bytes=b"source",
        model_filename=source,
        folder_id=None,
        extra_metadata=None,
        request=SliceRequest(printer_preset_id=1, process_preset_id=2, filament_preset_id=3),
        current_user_id=None,
    )

    row = await db_session.get(library.LibraryFile, result.library_file_id)
    assert result.name == row.filename == normalize_filename(LONG_NAME)
    assert library.to_absolute_path(row.file_path).read_bytes() == content


async def test_dispatch_registers_the_short_name_for_an_existing_archive(dispatch_case):
    archive_id = await dispatch_case.archive(filename=LONG_NAME)
    item_id = await dispatch_case.item()
    with patch("backend.app.main.register_expected_print") as register:
        item, archive = await _start(dispatch_case, item_id, AsyncMock())

    assert item.status == "printing" and archive.id == archive_id
    assert archive.filename == LONG_NAME
    assert register.call_args.args[:3] == (dispatch_case.printer_id, dispatch_filename(LONG_NAME), archive_id)


async def test_reused_archive_recognizes_the_sent_name(db_session, archive_factory, printer_factory):
    from backend.app.main import _archive_name_forms, _completion_belongs_to_queue_item, _dispatched_by_bambuddy
    from backend.app.models.print_queue import PrintQueueItem
    from backend.app.utils.filename import derive_remote_filename

    printer = await printer_factory(model="A1")
    archive = await archive_factory(printer.id, filename=LONG_NAME, status="printing")
    item = PrintQueueItem(printer_id=printer.id, archive_id=archive.id, status="printing")
    db_session.add(item)
    await db_session.flush()

    remote = dispatch_filename("renamed.gcode.3mf", archive.filename)
    echo = remote.removesuffix(".3mf")
    assert len(remote) <= 55 and remote == dispatch_filename(LONG_NAME)
    assert echo.casefold() in _archive_name_forms(archive)
    assert await _completion_belongs_to_queue_item(db_session, item, {"subtask_name": echo})
    assert not await _completion_belongs_to_queue_item(db_session, item, {"subtask_name": "other-print"})
    assert await _dispatched_by_bambuddy(db_session, printer.id, "Metadata/plate_1.gcode", echo)
    assert cleanup_filename(archive.filename, echo) == remote
    assert cleanup_filename(archive.filename, f"{echo}.gcode.3mf") == remote
    legacy = derive_remote_filename(LONG_NAME)
    assert cleanup_filename(archive.filename, legacy.removesuffix(".3mf")) == legacy
