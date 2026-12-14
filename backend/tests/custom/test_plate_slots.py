import io
import json
import zipfile
from unittest.mock import AsyncMock

import pytest

from backend.app.custom.plate_slots import paint_slots, plate_used_slots
from backend.app.services.slice_preview import get_preview_filaments
from backend.app.services.slicer_api import SlicerApiService

_NS = 'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06"'


def _mesh(*paints: str) -> str:
    tris = "".join(f'<triangle v1="0" v2="1" v3="2"{f" paint_color=\"{p}\"" if p else ""}/>' for p in paints)
    return f'<mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/><vertex x="0" y="1" z="0"/></vertices><triangles>{tris}</triangles></mesh>'


def _project() -> bytes:
    # Plate 1: object 10 (default slot 2) with a part painted 1 and 5 plus unpainted faces.
    # Plate 2: object 20 on slot 3, plus a colour change to slot 6 on that plate.
    sub = f'<model {_NS}><resources><object id="1" type="model">{_mesh("4", "2C", "")}</object>' \
          f'<object id="2" type="model">{_mesh("")}</object></resources></model>'
    root = (
        f'<model {_NS}><resources>'
        '<object id="10" type="model"><components><component p:path="/3D/Objects/a.model" objectid="1"/></components></object>'
        '<object id="20" type="model"><components><component p:path="/3D/Objects/a.model" objectid="2"/></components></object>'
        '</resources><build><item objectid="10"/><item objectid="20"/></build></model>'
    )
    settings = (
        "<config>"
        '<object id="10"><metadata key="extruder" value="2"/><part id="1"><metadata key="extruder" value="2"/></part></object>'
        '<object id="20"><metadata key="extruder" value="3"/></object>'
        '<plate><metadata key="plater_id" value="1"/><model_instance><metadata key="object_id" value="10"/></model_instance></plate>'
        '<plate><metadata key="plater_id" value="2"/><model_instance><metadata key="object_id" value="20"/></model_instance></plate>'
        "</config>"
    )
    layers = (
        '<custom_gcodes_per_layer><plate><plate_info id="2"/>'
        '<layer top_z="1" type="0" extruder="6"/><layer top_z="2" type="1" extruder="4"/></plate></custom_gcodes_per_layer>'
    )
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("Metadata/project_settings.config", json.dumps({"printer_model": "Bambu Lab P2S"}))
        archive.writestr("3D/3dmodel.model", root)
        archive.writestr("3D/Objects/a.model", sub)
        archive.writestr("Metadata/model_settings.config", settings)
        archive.writestr("Metadata/custom_gcode_per_layer.xml", layers)
    return data.getvalue()


def test_paint_codes():
    assert paint_slots("4") == {1}
    assert paint_slots("8") == {2}
    assert paint_slots("2C") == {5}
    assert paint_slots("00843") == {0, 1, 2}
    assert paint_slots("zz") == set()


def test_plate_slots_from_metadata():
    data = _project()
    assert [f["slot_id"] for f in plate_used_slots(data, 1)] == [1, 2, 5]
    # pause (type 1) keeps the current filament; colour change (type 0) adds slot 6
    assert [f["slot_id"] for f in plate_used_slots(data, 2)] == [3, 6]
    assert plate_used_slots(data, 9) is None
    assert plate_used_slots(b"not a zip", 1) is None


@pytest.mark.asyncio
async def test_locked_preview_reads_metadata_without_slicing(monkeypatch):
    monkeypatch.setenv("BAMBUDDY_CUSTOM_A1_SLICING", "1")
    slicer = AsyncMock()
    monkeypatch.setattr(SlicerApiService, "slice_without_profiles", slicer)
    result = await get_preview_filaments(
        kind="library_file", source_id=7, plate_id=1, file_bytes=_project(), file_name="p.3mf", api_url="http://unused"
    )
    assert [f["slot_id"] for f in result] == [1, 2, 5]
    slicer.assert_not_awaited()
