"""G29 e esperas medidos na A1 real (micro 2026-11-26, vídeo em tela cheia)."""

import numpy as np

from backend.app.custom.twin.gcode import interpret


def test_g29_probes_7x7_grid_16mm_inside_the_area():
    prog = interpret(["G90", "G29 A1 X3.99999 Y4 I248 J248", "M400"])
    x, y, z = (np.frombuffer(a, dtype="f4") for a in (prog.x, prog.y, prog.z))
    touch = z == 0.0
    cols = sorted({round(float(v), 1) for v in x[touch]})
    rows = sorted({round(float(v), 1) for v in y[touch]})
    assert len(cols) == 7 and len(rows) == 7
    assert cols[0] == 20.0 and cols[-1] == 236.0  # 4 + 16 e 4 + 248 - 16
    assert 35.5 < cols[1] - cols[0] < 36.5  # passo ~36 mm medido


def test_g29_serpentine_alternates_direction():
    prog = interpret(["G90", "G29 A1 X4 Y4 I248 J248"])
    x, y, z = (np.frombuffer(a, dtype="f4") for a in (prog.x, prog.y, prog.z))
    points = [(float(a), float(b)) for a, b, c in zip(x, y, z, strict=True) if c == 0.0]
    points = [p for i, p in enumerate(points) if i == 0 or p != points[i - 1]]  # a espera repete o registro
    first_row, second_row = [p[0] for p in points[:7]], [p[0] for p in points[7:14]]
    assert first_row == sorted(first_row) and second_row == sorted(second_row, reverse=True)


def test_a1_leveling_records_central_reference_before_grid():
    prog = interpret(["G1 X0 Y0 Z5", "M1002 gcode_claim_action : 1", "G29 A1 X4 Y4 I248 J248"])
    (leveling,) = [event for event in prog.events if event.kind == "leveling"]
    assert leveling.line == 3
    assert leveling.t < leveling.a < prog.total_time
    ref = prog.t.index(leveling.a)
    assert (prog.x[ref], prog.y[ref], prog.z[ref]) == (128, 128, 0)
    # Durante a grade, o recuo entre toques é de 2 mm.
    assert max(z for t, z in zip(prog.t, prog.z, strict=True) if t >= leveling.a + 2.6) == 2


def test_homing_events_mark_stage_and_axis_completion():
    program = interpret(["M1002 gcode_claim_action : 13", "G28 X", "G1 X128 F6000", "G28 Z P0 T140", "G28"])
    homes = [event for event in program.events if event.kind == "home"]
    assert [(event.line, event.a, event.c) for event in homes] == [(2, 1, 13), (4, 4, 13), (5, 7, 13)]
    assert 0 <= homes[0].t < homes[0].b < homes[1].t < homes[1].b <= homes[2].t < homes[2].b


def test_opening_lift_starts_at_observed_height_and_respects_top():
    lines = ["G91", "G380 S2 Z40 F1200", "G380 S3 Z-15 F1200"]
    from_middle = interpret(lines, {"initial_xyz": {"x": -20.0, "z": 130.0}})
    from_top = interpret(lines, {"initial_xyz": {"z": 232.0}})
    assert max(from_middle.z) == 170 and from_middle.z[-1] == 155 and from_middle.x[-1] == -20
    assert max(from_top.z) == 251
