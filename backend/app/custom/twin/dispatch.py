"""Preserva o G-code que o scheduler alterou antes de enviar à A1."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import zipfile
from pathlib import Path
from uuid import UUID

log = logging.getLogger("custom.twin.dispatch")
MAX_BYTES = 200 * 1024 * 1024
MANIFEST = "Metadata/twin-dispatch.json"
SETTINGS = "Metadata/project_settings.config"


def _path(directory: Path, run_id: str) -> Path:
    return directory / f"{UUID(run_id)}.3mf"


def _save(directory: Path, source: Path, run_id: str, remote_name: str, plate: int) -> None:
    from backend.app.utils.threemf_tools import select_plate_gcode_name

    target = _path(directory, run_id)
    directory.mkdir(parents=True, exist_ok=True)
    pending = target.with_suffix(".tmp")
    try:
        with (
            zipfile.ZipFile(source) as uploaded,
            zipfile.ZipFile(pending, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as copy,
        ):
            names = uploaded.namelist()
            gcode = select_plate_gcode_name(names, plate)
            if gcode is None:
                raise ValueError(f"Placa {plate} ausente no 3MF enviado")
            with (
                uploaded.open(gcode) as original,
                copy.open(f"Metadata/plate_{plate}.gcode", "w", force_zip64=True) as extracted,
            ):
                shutil.copyfileobj(original, extracted)
            if SETTINGS in names:
                with uploaded.open(SETTINGS) as original, copy.open(SETTINGS, "w") as extracted:
                    shutil.copyfileobj(original, extracted)
            copy.writestr(MANIFEST, json.dumps({"name": remote_name, "plate": plate}))
        size = pending.stat().st_size
        if size > MAX_BYTES:
            raise ValueError("G-code enviado excede o espaço do gravador")
        pending.replace(target)
        files = [(p, p.stat()) for p in directory.glob("*.3mf") if p != target]
        total = size + sum(s.st_size for _, s in files)
        for path, stat in sorted(files, key=lambda entry: entry[1].st_mtime):
            if total <= MAX_BYTES:
                break
            path.unlink(missing_ok=True)
            total -= stat.st_size
    finally:
        pending.unlink(missing_ok=True)


async def capture_uploaded_gcode(printer_id: int, source: Path, run_id: str, remote_name: str, plate: int) -> None:
    from .calib import VISION_PRINTER_ID
    from .hub import data_dir

    if printer_id != VISION_PRINTER_ID or os.environ.get("BAMBUDDY_CUSTOM_TWIN_RECORD") != "1":
        return
    if os.environ.get("BAMBUDDY_CUSTOM_TWIN") == "0":
        return
    try:
        await asyncio.to_thread(_save, data_dir() / "dispatch", source, run_id, remote_name, plate)
    except Exception:  # noqa: BLE001 (falha de gravação não interfere no envio à A1)
        log.exception("Não foi possível gravar o G-code enviado (%s)", run_id)


def find_uploaded_gcode(directory: Path, run_id: str, reported_name: str) -> tuple[Path, int] | None:
    from backend.app.main import _dispatched_name_matches_echo, _subtask_name_from_filename

    try:
        path = _path(directory, run_id)
        with zipfile.ZipFile(path) as saved:
            dispatch = json.loads(saved.read(MANIFEST))
        name = _subtask_name_from_filename(dispatch["name"])
        if _dispatched_name_matches_echo(name, reported_name):
            return path, int(dispatch["plate"])
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile):
        return None
    return None
