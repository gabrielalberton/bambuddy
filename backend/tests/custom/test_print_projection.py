import gzip
from types import SimpleNamespace

import numpy as np

from backend.app.custom.twin import pack
from backend.app.custom.twin.gcode import K_EXTRUDE, K_TRAVEL, Program
from backend.app.custom.twin.print_projection import PrintedGeometry, compare


def test_replay_and_live_projection_share_extrusion_geometry():
    program = Program()
    program.x.extend([30.0, 40.0, 40.0, 200.0, 205.0])
    program.y.extend([30.0, 30.0, 40.0, 200.0, 200.0])
    program.z.extend([0.2, 0.2, 0.2, 0.4, 0.4])
    program.t.extend([1.0, 2.0, 3.0, 4.0, 5.0])
    program.line.extend(range(1, 6))
    program.kind.extend([K_TRAVEL, K_EXTRUDE, K_EXTRUDE, K_TRAVEL, K_EXTRUDE])
    program.attr.extend([0, 0, 0, 1, 1])
    program.attrs = [(0, 0.4, 0.2, 0, 1), (0, 0.4, 0.2, 0, 2)]

    blob, _ = pack.pack(program, [], {})
    replay = PrintedGeometry.from_program(program)
    live = PrintedGeometry.from_twin(gzip.compress(blob))
    assert [n for n, _ in live.outlines] == [1, 2]
    for (_, observed), (_, expected) in zip(live.outlines, replay.outlines, strict=True):
        np.testing.assert_allclose(observed, expected)

    view = SimpleNamespace(
        size=(256, 256),
        front=3.0,
        pixels=lambda xyz: xyz[..., :2],
        outline=lambda: np.array([[0, 0], [255, 0], [255, 255], [0, 255]]),
    )
    clean = np.full((256, 256), 60, dtype=np.uint8)
    frame = np.full((256, 256, 3), 60, dtype=np.uint8)
    frame[31:35, 36:40] = 190  # expected on layer one
    frame[80:86, 70:76] = 190  # loose material
    result, _ = compare(frame, view, clean, live, 1)
    assert result["expected_pixels"] > 0
    assert len(result["candidates"]) == 1
    x, y = result["candidates"][0]["xy_mm"]
    assert abs(x - 73) < 3
    assert abs(y - 83) < 3
