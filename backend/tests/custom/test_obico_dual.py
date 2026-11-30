from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import numpy as np
import pytest

from backend.app.custom import obico_dual as dual
from backend.app.services.obico_detection import ObicoDetectionService


def pair(at=10, suffix=b"1", external=0.6, native=0.6, located=True):
    return (
        dual.Observation(at, b"external" + suffix, external, located),
        dual.Observation(at + 2, b"native" + suffix, native),
    )


@pytest.mark.parametrize("change", ["missing", "weak", "repeat", "same_camera", "old", "unknown_plate", "gap"])
def test_one_confirmation_cannot_pause(change):
    history = dual.PairedEvidence()
    assert history.observe(12, pair(), 0.475, 25) == (False, False)
    first, second = pair(at=22, suffix=b"2")
    at = 24
    match change:
        case "missing":
            second = None
        case "weak":
            second = dual.Observation(24, b"native2", 0.1)
        case "repeat":
            second = pair()[1]
        case "same_camera":
            second = first
        case "old":
            second = dual.Observation(13, b"native2", 0.6)
        case "unknown_plate":
            first, second = pair(at=22, suffix=b"2", located=False)
        case "gap":
            first, second = pair(at=38, suffix=b"2")
            at = 40
    assert not history.observe(at, (first, second), 0.475, 25)[0]


def test_independent_affected_view_warns_then_both_confirm():
    evidence = dual.PairedEvidence()
    assert evidence.observe(12, (pair()[0], None), 0.475, 25) == (False, False)
    assert evidence.observe(24, pair(at=22, suffix=b"2"), 0.475, 25) == (False, True)
    assert evidence.observe(36, pair(at=34, suffix=b"3"), 0.475, 25) == (True, True)


def test_excludes_purge_bin_and_off_plate_detections():
    area = np.array([[200, 100], [340, 100], [350, 330], [200, 330]], dtype=np.float32)
    detections = [
        ["failure", 0.8, [275, 78, 10, 10]],
        ["failure", 0.35, [266, 172, 8, 8]],
        ["failure", 0.9, [440, 250, 20, 15]],
    ]
    assert dual.work_score(detections, (640, 360), native=False, area=area) == 0.35
    assert dual.work_score([["failure", 0.9, [890, 395, 20, 20]]], (1536, 1080), native=True, area=None) == 0


@pytest.mark.parametrize("change", [None, "job", "action"])
async def test_only_pauses_current_job_after_two_pairs(monkeypatch, change):
    from backend.app.custom.twin import hub
    from backend.app.services import obico_actions
    from backend.app.services.printer_manager import printer_manager

    status = SimpleNamespace(
        connected=True,
        state="RUNNING",
        stg_cur=0,
        layer_num=3,
        subtask_id="123",
        subtask_name="figura",
        current_print="figura",
    )
    other = SimpleNamespace(**(vars(status) | {"subtask_id": "124"}))
    mqtt = SimpleNamespace(state=status, pause_print=Mock(return_value=True))
    monkeypatch.setenv("BAMBUDDY_CUSTOM_OBICO_DUAL_CAMERA_PRINTER_ID", "1")
    monkeypatch.setattr(hub, "get_hub", lambda _: SimpleNamespace(rec=None, _vision_pose=None))
    monkeypatch.setattr(printer_manager, "get_status", Mock(side_effect=[status, other if change == "job" else status]))
    monkeypatch.setattr(printer_manager, "get_client", lambda _: mqtt)
    monkeypatch.setattr(printer_manager, "get_printer", lambda _: SimpleNamespace(name="A1"))
    monkeypatch.setattr(dual, "capture_from_frigate", AsyncMock(return_value=b"external-view"))
    monkeypatch.setattr(dual, "_native_frame", AsyncMock(return_value=b"native-view"))
    notify = AsyncMock()
    monkeypatch.setattr(obico_actions, "_notify", notify)
    service = ObicoDetectionService()
    samples = pair() + pair(at=22, suffix=b"2")
    monkeypatch.setattr(service._dual_camera, "_observe_camera", AsyncMock(side_effect=samples))
    settings = {"snapshot_base_url": "http://bambuddy:8000", "sensitivity": "low", "action": "pause"}
    monkeypatch.setattr(
        service,
        "_load_settings",
        AsyncMock(
            return_value={
                **settings,
                "enabled": True,
                "enabled_printers": None,
                "action": "notify" if change == "action" else "pause",
            }
        ),
    )
    monkeypatch.setattr(dual, "time", SimpleNamespace(time=Mock(side_effect=[12] * 4 + [24] * 4)))

    await service._check_printer(1, status, settings)
    mqtt.pause_print.assert_not_called()
    await service._check_printer(1, status, settings)
    if change == "job":
        mqtt.pause_print.assert_not_called()
        notify.assert_not_awaited()
    elif change == "action":
        mqtt.pause_print.assert_not_called()
        assert notify.await_args.args[4] == "notify"
    else:
        mqtt.pause_print.assert_called_once()
        assert notify.await_args.args[4] == "pause"
        assert service._action_fired[1]
