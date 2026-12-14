"""Filament slots a plate uses, read from the 3MF itself (no slicing).

With the A1 lock on, the preview slice is skipped for projects made for other
printers (it would slice with the source machine's embedded profile). Without
it the SliceModal enabled every project slot. This reads the same facts the
slicer would use: object/part extruder assignments, painted triangles
(``paint_color``) and per-layer colour changes of the chosen plate.
"""

from __future__ import annotations

import re
import zipfile
from io import BytesIO

from lxml import etree

_MODEL_ROOT = "3D/3dmodel.model"
_PAINT = re.compile(r"[0-9a-fA-F]+")
_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
MAX_MODEL_BYTES = 384 * 1024**2
_OBJECT_ID = re.compile(rb'\bid="([^"]+)"')
_PAINT_ATTR = re.compile(rb' paint_color="([0-9A-Fa-f]+)"')
_COMPONENT = re.compile(rb"<component\b[^>]*>")
_COMP_PATH = re.compile(rb'\b(?:[A-Za-z]+:)?path="([^"]+)"')
_COMP_ID = re.compile(rb'\bobjectid="([^"]+)"')


def paint_slots(code: str) -> set[int]:
    """Every extruder a Bambu triangle selector paints (0 = unpainted)."""
    if not code or not _PAINT.fullmatch(code):
        return set()
    digits = iter(int(c, 16) for c in reversed(code))
    found: set[int] = set()
    pending = 1
    try:
        while pending:
            pending -= 1
            value = next(digits)
            children = value & 3
            if children:
                pending += children + 1
                continue
            slot = value >> 2
            if slot == 3:
                extra = next(digits)
                slot = next(digits) + 18 if extra == 15 else extra + 3
            found.add(slot)
    except StopIteration:
        pass
    return found


def _slot(element) -> int | None:
    value = element.find("metadata[@key='extruder']")
    raw = value.get("value", "") if value is not None else ""
    return int(raw) if raw.isdigit() and int(raw) > 0 else None


def _model_objects(zf: zipfile.ZipFile, path: str) -> dict[str, tuple[set[int], list[tuple[str, str]]]]:
    """object id -> (painted slots incl. 0 for unpainted faces, components)."""
    # Byte scan instead of an XML walk: painted meshes have millions of
    # triangles and per-element parsing took over a minute per plate.
    objects: dict[str, tuple[set[int], list[tuple[str, str]]]] = {}
    data = zf.read(path)
    for segment in data.split(b"<object ")[1:]:
        head = _OBJECT_ID.search(segment[:512])
        if head is None:
            continue
        segment = segment.split(b"</object>", 1)[0]
        painted: set[int] = set()
        codes = set(_PAINT_ATTR.findall(segment))
        for code in codes:
            painted |= paint_slots(code.decode())
        if segment.count(b"<triangle") > segment.count(b' paint_color="'):
            painted.add(0)
        components = []
        for comp in _COMPONENT.findall(segment):
            ref = _COMP_PATH.search(comp)
            oid = _COMP_ID.search(comp)
            if oid is not None:
                components.append(((ref.group(1).decode().lstrip("/") if ref else path), oid.group(1).decode()))
        objects[head.group(1).decode()] = (painted, components)
    return objects


def plate_used_slots(file_bytes: bytes, plate_id: int) -> list[dict] | None:
    """Preview-shaped ``[{"slot_id": n}]`` for ``plate_id``; None when unknown."""
    try:
        with zipfile.ZipFile(BytesIO(file_bytes)) as zf:
            names = set(zf.namelist())
            if "Metadata/model_settings.config" not in names or _MODEL_ROOT not in names:
                return None
            models = [n for n in names if n.lower().endswith(".model")]
            if sum(zf.getinfo(n).file_size for n in models) > MAX_MODEL_BYTES:
                return None
            root = etree.fromstring(zf.read("Metadata/model_settings.config"), _PARSER)

            object_slot: dict[str, int] = {}
            part_slot: dict[tuple[str, str], int] = {}
            for obj in root.findall("object"):
                oid = obj.get("id", "")
                object_slot[oid] = _slot(obj) or 1
                for part in obj.findall("part"):
                    if (slot := _slot(part)) is not None:
                        part_slot[(oid, part.get("id", ""))] = slot

            plate_objects: list[str] | None = None
            for plate in root.findall("plate"):
                pid = plate.find("metadata[@key='plater_id']")
                if pid is not None and pid.get("value") == str(plate_id):
                    plate_objects = [
                        m.get("value", "")
                        for inst in plate.findall("model_instance")
                        for m in inst.findall("metadata[@key='object_id']")
                    ]
                    break
            if not plate_objects:
                return None

            cache: dict[str, dict] = {_MODEL_ROOT: _model_objects(zf, _MODEL_ROOT)}
            used: set[int] = set()

            def visit(path: str, oid: str, default: int, root_id: str, depth: int) -> None:
                if depth > 16 or path not in names:
                    return
                if path not in cache:
                    cache[path] = _model_objects(zf, path)
                record = cache[path].get(oid)
                if record is None:
                    return
                painted, children = record
                slot = part_slot.get((root_id, oid), default)
                used.update(slot if s == 0 else s for s in painted)
                for ref, child in children:
                    visit(ref, child, slot, root_id, depth + 1)

            for oid in set(plate_objects):
                visit(_MODEL_ROOT, oid, object_slot.get(oid, 1), oid, 0)

            layers = "Metadata/custom_gcode_per_layer.xml"
            if layers in names:
                for plate in etree.fromstring(zf.read(layers), _PARSER).findall("plate"):
                    info = plate.find("plate_info")
                    if info is not None and info.get("id") == str(plate_id):
                        for layer in plate.findall("layer"):
                            raw = layer.get("extruder", "")
                            # type 0 = colour change, 2 = tool change; pauses (1) reuse the current slot
                            if layer.get("type") in ("0", "2") and raw.isdigit() and int(raw) > 0:
                                used.add(int(raw))
    except (zipfile.BadZipFile, KeyError, ValueError, OSError, etree.XMLSyntaxError):
        return None
    return [{"slot_id": s} for s in sorted(used)] if used else None
