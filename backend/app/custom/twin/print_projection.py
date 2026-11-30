"""Compare the visible part of the A1 bed with the G-code at the reported layer."""

from __future__ import annotations

import gzip
import io
import json
import struct
from pathlib import Path

import cv2
import numpy as np

from backend.app.custom.plotter.vision import PlateTracker

from . import pack
from .bed_projection import BedProjection
from .gcode import K_EXTRUDE, Program

_MAX_PROGRAM_BYTES = 64 * 1024 * 1024
_AXIS = np.arange(256, dtype=np.float32) + 0.5
_X, _Y = np.meshgrid(_AXIS, _AXIS[::-1])
_SURFACE = np.stack((_X, _Y, np.zeros_like(_X)), axis=-1)


class PrintedGeometry:
    def __init__(self, xyz: np.ndarray, kind: np.ndarray, attr: np.ndarray, attrs: list):
        self.outlines: list[tuple[int, np.ndarray]] = []
        if not attrs:
            return
        layers = np.array([a[4] for a in attrs])[attr]
        extruded = np.flatnonzero((kind == K_EXTRUDE) & (layers > 0))
        for indices in np.split(extruded, np.flatnonzero(np.diff(layers[extruded])) + 1):
            if not len(indices):
                continue
            ends = xyz[indices]
            starts = xyz[np.maximum(0, indices - 1)]
            points = np.concatenate((starts[:, :2], ends[:, :2])).astype(np.float32)
            hull = cv2.convexHull(points).reshape(-1, 2)
            outline = np.column_stack((hull, np.full(len(hull), np.median(ends[:, 2]))))
            self.outlines.append((int(layers[indices[0]]), outline))
        self.outlines.sort(key=lambda item: item[0])

    @classmethod
    def from_program(cls, program: Program) -> PrintedGeometry:
        return cls(
            np.column_stack((program.x, program.y, program.z)),
            np.asarray(program.kind),
            np.asarray(program.attr),
            program.attrs,
        )

    @classmethod
    def from_twin(cls, compressed: bytes) -> PrintedGeometry:
        """Read the geometry already parsed for this twin session."""
        with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
            blob = stream.read(_MAX_PROGRAM_BYTES + 1)
        if not 12 <= len(blob) <= _MAX_PROGRAM_BYTES:
            raise ValueError("Invalid twin program size for camera projection")
        magic, version, header_size = struct.unpack_from("<4sII", blob)
        if magic != pack.MAGIC or version != pack.VERSION:
            raise ValueError("Unknown twin program format")
        header = json.loads(blob[12 : 12 + header_size])
        offset = 12 + (header_size + 3) // 4 * 4
        n = header["n"]
        xyz = np.frombuffer(blob, "<i2", 3 * n, offset).reshape(-1, 3).astype(np.float32) / 100
        offset += (6 * n + 3) // 4 * 4 + 8 * n  # XYZ, durations, G-code lines
        kind = np.frombuffer(blob, np.uint8, n, offset)
        attr = np.frombuffer(blob, "<u2", n, offset + (n + 3) // 4 * 4)
        return cls(xyz, kind, attr, header["attrs"])

    def mask(self, view: BedProjection, layer: int) -> np.ndarray:
        width, height = view.size
        mask = np.zeros((height, width), np.uint8)
        for n, points in self.outlines:
            if n > layer:
                break
            outline = np.rint(view.pixels(points)).astype(np.int32)
            cv2.fillPoly(mask, [outline], 255)
        # Allow for registration error, filament width and uncertainty in the layer report.
        radius = max(2, round(5 * width / 640))
        return cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1,) * 2))


def surface_map(view: BedProjection) -> tuple[np.ndarray, np.ndarray]:
    uv = view.pixels(_SURFACE).astype(np.float32)
    return uv[:, :, 0], uv[:, :, 1]


def clean_surface(view: BedProjection, frame: np.ndarray) -> np.ndarray:
    return cv2.remap(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), *surface_map(view), cv2.INTER_LINEAR)


def compare(
    frame: np.ndarray, view: BedProjection, clean: np.ndarray, geometry: PrintedGeometry, layer: int
) -> tuple[dict, np.ndarray]:
    """Find bright material on the visible bed outside the projected toolpath envelope."""
    maps = surface_map(view)
    top = cv2.remap(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), *maps, cv2.INTER_LINEAR)
    mask = geometry.mask(view, layer)
    expected = cv2.remap(mask, *maps, cv2.INTER_NEAREST)
    visible = (clean > 0) & (top > 0)
    # Trim the bevel and the startup purge stripe along the edge.
    visible[:16, :] = visible[-16:, :] = visible[:, :16] = visible[:, -16:] = False
    delta = top.astype(np.int16) - clean
    overlay = frame.copy()
    overlay[mask > 0] = (230, 185, 45)
    annotated = cv2.addWeighted(frame, 0.63, overlay, 0.37, 0)
    cv2.polylines(annotated, [np.rint(view.outline()).astype(np.int32)], True, (70, 205, 120), 1, cv2.LINE_AA)
    summary = {"front_plane_mm": view.front, "expected_pixels": int(np.count_nonzero(mask)), "candidates": []}
    if not visible.any():
        return summary, annotated
    exposed = visible & (expected == 0)
    bright = exposed & (delta > np.median(delta[visible]) + 35) & (top > 105)
    opened = cv2.morphologyEx(bright.astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    _, labels, stats, centroids = cv2.connectedComponentsWithStats(opened)
    for index, (_, _, w, h, area) in enumerate(stats[1:], 1):
        if 16 <= area <= 900 and min(w, h) > 1:
            pixels = np.column_stack(np.nonzero(labels == index))[:, ::-1].astype(np.int32)
            hull = cv2.convexHull(pixels).reshape(-1, 2)
            xy = np.column_stack((hull[:, 0] + 0.5, 255.5 - hull[:, 1], np.zeros(len(hull))))
            cv2.polylines(annotated, [np.rint(view.pixels(xy)).astype(np.int32)], True, (60, 85, 255), 2, cv2.LINE_AA)
            x, y = centroids[index]
            summary["candidates"].append({"area_mm2": int(area), "xy_mm": [round(x + 0.5, 1), round(255.5 - y, 1)]})
    return summary, annotated


class ProjectionSampler:
    """Cache the clean reference and toolpath used for the recorded camera pairs."""

    def __init__(self):
        self.reference_key = None
        self.reference = None
        self.job_id = None
        self.geometry = None

    def sample(self, frame: np.ndarray, view: BedProjection, job, layer: int, samples: Path):
        if job.id != self.job_id:
            self.geometry = None
            self.job_id = job.id
            self.geometry = PrintedGeometry.from_twin(job.blob_gz)
        if not self.geometry or not self.geometry.outlines:
            return {"status": "no_geometry"}, None
        if not samples.is_dir():
            return {"status": "no_clean_reference"}, None
        key = (id(view.camera), samples, samples.stat().st_mtime_ns)
        if key != self.reference_key:
            self.reference_key = key
            self.reference = None
            tracker = PlateTracker.from_profile(view.camera.profile)
            for path in sorted(samples.glob("*/external.jpg"), reverse=True)[:12]:
                clean = cv2.imread(str(path))
                observed = BedProjection.locate(tracker, clean) if clean is not None else None
                if observed is not None:
                    self.reference = clean_surface(observed, clean)
                    break
        if self.reference is None:
            return {"status": "no_clean_reference"}, None
        result, annotated = compare(frame, view, self.reference, self.geometry, layer)
        ok, jpeg = cv2.imencode(".jpg", annotated)
        return {"status": "compared", "twin_job": job.id, "layer": layer, **result}, jpeg.tobytes() if ok else None
