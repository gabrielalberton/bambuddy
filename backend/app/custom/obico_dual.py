"""Corroborate Obico detections from the Thingino and the A1's chamber camera."""

import asyncio
import hashlib
import json
import logging
import math
import os
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import cv2
import httpx
import numpy as np

from backend.app.custom.native_plate_detection import capture_native_plate
from backend.app.custom.obico_camera import capture_from_frigate
from backend.app.custom.plotter.vision import PlateTracker
from backend.app.custom.twin.bed_projection import BedProjection
from backend.app.custom.twin.jobs import norm_name
from backend.app.custom.twin.print_projection import ProjectionSampler
from backend.app.services.obico_smoothing import thresholds

log = logging.getLogger(__name__)
_MAX_CAMERA_SKEW = 7.0
_CAPTURE_TIMEOUT = 7.0
_MAX_FRAME_AGE = 15.0
_SAVE_INTERVAL = 60.0
_SAVED_PAIRS = 120
_ROI_PROFILE = "BAMBUDDY_CUSTOM_OBICO_PLATE_PROFILE"

# Chamber view in native orientation. Include the build surface and the
# visible area above it, excluding the purge bin behind the plate.
_NATIVE_AREA = np.array(
    [[0.09, 0.98], [0.32, 0.43], [0.41, 0.17], [0.77, 0.17], [0.84, 0.40], [0.99, 0.81], [0.96, 0.99]],
    dtype=np.float32,
)
_NATIVE_PURGE_BIN = np.array([[0.49, 0.29], [0.70, 0.29], [0.72, 0.42], [0.50, 0.42]], dtype=np.float32)
_EXTERNAL_PURGE_BIN = np.array([[0.35, 0.07], [0.48, 0.11], [0.50, 0.31], [0.39, 0.28]], dtype=np.float32)


def enabled(printer_id: int) -> bool:
    return os.environ.get("BAMBUDDY_CUSTOM_OBICO_DUAL_CAMERA_PRINTER_ID") == str(printer_id)


@dataclass(frozen=True)
class Observation:
    at: float
    frame_id: bytes
    score: float
    located: bool = True
    bed: BedProjection | None = None


@dataclass
class PairedEvidence:
    """Only distinct, consecutive frames from both views may request a pause."""

    last_seen: list[bytes | None] = field(default_factory=lambda: [None, None])
    streaks: list[int] = field(default_factory=lambda: [0, 0])
    paired: int = 0
    last_at: float = -math.inf
    notified: bool = False
    available: int = 0

    def observe(
        self, at: float, readings: tuple[Observation | None, Observation | None], threshold: float, max_gap: float
    ) -> tuple[bool, bool]:
        if at - self.last_at > max_gap:
            self.streaks[:] = [0, 0]
            self.paired = 0
        self.last_at = at
        self.available = 0
        votes: list[Observation] = []
        for index, reading in enumerate(readings):
            active = False
            if reading and 0 <= at - reading.at <= _MAX_FRAME_AGE and reading.frame_id != self.last_seen[index]:
                self.last_seen[index] = reading.frame_id
                self.available += 1
                active = reading.score >= threshold
                if active and reading.located:
                    votes.append(reading)
            self.streaks[index] = self.streaks[index] + 1 if active else 0
        together = (
            len(votes) == 2
            and votes[0].frame_id != votes[1].frame_id
            and abs(votes[0].at - votes[1].at) <= _MAX_CAMERA_SKEW
        )
        self.paired = self.paired + 1 if together else 0
        return self.paired >= 2, max(self.streaks) >= 2


def _inside(contour: np.ndarray, x: float, y: float, margin: float = 0) -> bool:
    return cv2.pointPolygonTest(contour, (x, y), True) >= -margin


def work_score(detections: list, size: tuple[int, int], *, native: bool, area: np.ndarray | None) -> float:
    """Keep detections centered in the work area, in the input JPEG's coordinates."""
    w, h = size
    total = 0.0
    for box in detections:
        try:
            x, y = map(float, box[2][:2])
            strength = float(box[1])
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        if not (0 <= x < w and 0 <= y < h and 0 < strength <= 1):
            continue
        u, v = x / w, y / h
        if native:
            relevant = _inside(_NATIVE_AREA, u, v) and not _inside(_NATIVE_PURGE_BIN, u, v)
        else:
            relevant = not _inside(_EXTERNAL_PURGE_BIN, u, v) and (area is None or _inside(area, x, y, 0.012 * w))
        if relevant:
            total += strength
    return total


def _decode(jpeg: bytes, *, native: bool) -> np.ndarray | None:
    image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        return None
    if native and float(image[image.shape[0] // 2 :, ::8].mean()) < 12:
        return None
    return image


async def _native_frame(printer_id: int, session_factory) -> bytes | None:
    from backend.app.models.printer import Printer

    async with session_factory() as db:
        printer = await db.get(Printer, printer_id)
    if printer and printer.external_camera_enabled:
        return await capture_native_plate(
            printer_id, printer.ip_address, printer.access_code, printer.model, True, light=False
        )
    return None


async def _capture(camera, read) -> tuple[bytes, float] | None:
    try:
        async with asyncio.timeout(_CAPTURE_TIMEOUT):
            frame = await read
        return (frame, time.time()) if frame else None
    except Exception as exc:
        log.info("Obico A1: %s camera unavailable (%s)", camera, type(exc).__name__)
        return None


async def _infer(client, settings, frame):
    from backend.app.services.obico_detection import auth_headers, stash_frame

    nonce = await stash_frame(frame)
    response = await client.get(
        f"{settings['ml_url']}/p/",
        params={"img": f"{settings['snapshot_base_url']}/api/v1/obico/cached-frame/{nonce}"},
        headers=auth_headers(settings.get("ml_token")),
    )
    response.raise_for_status()
    detections = response.json()["detections"]
    if not isinstance(detections, list):
        raise ValueError("Invalid Obico detections")
    return detections


def _active_job(status) -> tuple[str, str] | None:
    if (
        status is None
        or not status.connected
        or status.state != "RUNNING"
        or status.layer_num < 1
        or status.stg_cur != 0
    ):
        return None
    identity = str(status.subtask_id or ""), str(status.subtask_name or status.current_print or "")
    return identity if identity[0] not in ("", "0") or identity[1] else None


def _save_pair(directory: Path, external, native, summary: dict, at: float, projection: bytes | None = None) -> None:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory, prefix=".pair-") as pending:
        folder = Path(pending)
        frames = {}
        for name, capture in (("external", external), ("native", native)):
            if capture is not None:
                frame, received = capture
                (folder / f"{name}.jpg").write_bytes(frame)
                frames[name] = received
        if projection is not None:
            (folder / "projection.jpg").write_bytes(projection)
        (folder / "metadata.json").write_text(json.dumps({"at": at, "frames": frames, **summary}) + "\n")
        folder.rename(directory / f"{at:.3f}")
    for old in sorted(directory.glob("[0-9]*"))[:-_SAVED_PAIRS]:
        if old.is_dir():
            shutil.rmtree(old)


class DualCameraCheck:
    def __init__(self):
        self.print_state = None
        self.evidence = PairedEvidence()
        self.profile_key = None
        self.tracker = None
        self.projection = ProjectionSampler()
        self.saved_at = -math.inf

    def _locate(self, image: np.ndarray) -> BedProjection | None:
        profile = os.environ.get(_ROI_PROFILE)
        if not profile:
            return None
        try:
            path = Path(profile)
            key = (path, path.stat().st_mtime_ns)
            if key != self.profile_key:
                self.tracker = PlateTracker(path)
                self.profile_key = key
                self.projection.reference_key = None
            return BedProjection.locate(self.tracker, image)
        except (OSError, ValueError, KeyError, cv2.error) as exc:
            log.warning("Obico A1: plate projection unavailable (%s)", type(exc).__name__)
            return None

    async def _observe_camera(self, client, settings, captured, *, native: bool, height: float) -> Observation | None:
        if captured is None:
            return None
        frame, at = captured
        try:
            image = await asyncio.to_thread(_decode, frame, native=native)
            if image is None:
                return None
            bed = None if native else await asyncio.to_thread(self._locate, image)
            detections = await _infer(client, settings, frame)
            area = bed.work_area(height) if bed is not None else None
            score = work_score(detections, (image.shape[1], image.shape[0]), native=native, area=area)
            return Observation(at, hashlib.sha256(frame).digest(), score, native or bed is not None, bed)
        except (httpx.HTTPError, KeyError, ValueError, cv2.error) as exc:
            log.warning(
                "Obico A1: %s inference unavailable (%s)", "native" if native else "external", type(exc).__name__
            )
            return None

    def _sample_projection(self, external, reading, job, printer_id, layer):
        from backend.app.custom.twin.hub import data_dir

        if reading is None or reading.bed is None:
            return {"status": "no_plate"}, None
        if job is None or job.status != "ready":
            return {"status": "no_twin_program"}, None
        image = _decode(external[0], native=False)
        samples = data_dir().parent / "plate-clear-dataset" / str(printer_id)
        try:
            return self.projection.sample(image, reading.bed, job, layer, samples)
        except (cv2.error, OSError, EOFError, ValueError, IndexError, KeyError) as exc:
            log.warning("Obico A1: projection comparison unavailable (%s)", type(exc).__name__)
            return {"status": "unavailable"}, None

    async def check(self, service, printer_id, status, settings, task_name, session_factory) -> None:
        from backend.app.custom.twin.hub import get_hub
        from backend.app.custom.twin.vision import public_pose
        from backend.app.services.obico_actions import _notify
        from backend.app.services.printer_manager import printer_manager

        job = _active_job(status)
        if job is None:
            self.evidence = PairedEvidence()
            return
        state = service._states[printer_id]
        if state is not self.print_state:
            self.print_state = state
            self.evidence = PairedEvidence()
            self.saved_at = -math.inf
        if not settings.get("snapshot_base_url"):
            service._no_verdict(printer_id, "Obico: Bambuddy has no internal snapshot URL")
            return

        hub = get_hub(printer_id)
        first_layer = status.layer_num
        external, native = await asyncio.gather(
            _capture("external", capture_from_frigate(printer_id)),
            _capture("native", _native_frame(printer_id, session_factory)),
        )
        # Z from the marker gives the top of the work volume. Y comes from
        # the plate observed on this exact frame, in the camera's coordinates.
        pose = public_pose(hub._vision_pose, time.time()) or {}
        height = min(280.0, max(20.0, pose.get("z", 0.0) + 18.0))
        async with httpx.AsyncClient(timeout=8) as client:
            first, second = await asyncio.gather(
                self._observe_camera(client, settings, external, native=False, height=height),
                self._observe_camera(client, settings, native, native=True, height=height),
            )

        current = printer_manager.get_status(printer_id)
        if service._states.get(printer_id) is not state or _active_job(current) != job:
            self.evidence = PairedEvidence()
            return
        now = time.time()
        readings = first, second
        stop, warn = self.evidence.observe(
            now, readings, thresholds(settings["sensitivity"])[0], max(5, settings.get("poll_interval", 10)) + 17
        )
        scores = [round(r.score, 3) if r is not None else None for r in readings]
        score = max((s for s in scores if s is not None), default=0.0)
        verdict = "failure" if stop else "warning" if warn else "safe" if self.evidence.available == 2 else "unknown"
        if self.evidence.available == 0:
            service._no_verdict(printer_id, "Obico: no new usable frame from either camera")
        else:
            state.update(score)
            service._errors.pop(printer_id, None)
            service._last_error = None
            service._last_class[printer_id] = verdict
        action = None
        if stop and settings["action"] == "pause" and not service._action_fired.get(printer_id):
            latest = await service._load_settings()
            mqtt = printer_manager.get_client(printer_id)
            if (
                latest["enabled"]
                and latest["action"] == "pause"
                and latest["sensitivity"] == settings["sensitivity"]
                and (latest["enabled_printers"] is None or printer_id in latest["enabled_printers"])
                and service._states.get(printer_id) is state
                and mqtt is not None
                and _active_job(mqtt.state) == job
                and mqtt.pause_print()
            ):
                service._action_fired[printer_id] = True
                self.evidence.notified = True
                action = "pause"
        if action is None and warn and not self.evidence.notified:
            self.evidence.notified = True
            action = "notify"
        summary = {
            "job": job[0],
            "layer": current.layer_num,
            "external": scores[0],
            "native": scores[1],
            "layers_during_poll": [first_layer, current.layer_num],
            "plate_located": bool(first and first.located),
            "head_pose": pose or None,
            "plate_front_mm": first.bed.front if first and first.bed else None,
            "received": [capture[1] if capture else None for capture in (external, native)],
            "paired_samples": self.evidence.paired,
            "verdict": verdict,
            "action": action,
        }
        twin_job = hub.jobs.current if hub.rec is not None and _active_job(current) == job else None
        if twin_job is not None and norm_name(twin_job.name) not in {
            norm_name(current.subtask_name),
            norm_name(current.gcode_file),
            norm_name(current.current_print),
        }:
            twin_job = None
        if warn or action:
            service._history.appendleft(
                {
                    "printer_id": printer_id,
                    "task_name": task_name,
                    "timestamp": datetime.now(UTC).isoformat(),
                    "current_p": score,
                    "score": score,
                    "class": verdict,
                    "detections": sum(s is not None and s > 0 for s in scores),
                }
            )
        if action:
            log.warning("Obico A1: %s", summary)
            printer = printer_manager.get_printer(printer_id)
            frame = external if (scores[0] or 0) >= (scores[1] or 0) else native
            await _notify(
                printer_id, printer.name if printer else "A1", task_name, score, action, frame[0] if frame else None
            )
        if hub.rec is not None:
            hub.rec.write("obico", summary, now)
            if action or (now - self.saved_at >= _SAVE_INTERVAL and (external or native)):
                from backend.app.custom.twin.hub import data_dir

                self.saved_at = now
                # A layer change during the poll can only widen the expected envelope.
                diagnostic, jpeg = await asyncio.to_thread(
                    self._sample_projection, external, first, twin_job, printer_id, max(summary["layers_during_poll"])
                )
                try:
                    await asyncio.to_thread(
                        _save_pair,
                        data_dir() / "obico-frames",
                        external,
                        native,
                        {**summary, "projection": diagnostic},
                        now,
                        jpeg,
                    )
                except OSError as exc:
                    log.warning("Obico A1: could not save evidence (%s)", type(exc).__name__)
