"""custom(purge-rotation): rodízio do local da linha de purga na A1.

O início usado aqui é o de fábrica (perfil 20260513), recortado de um arquivo fatiado de verdade (só os espaços
no fim das linhas foram removidos).
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.app.custom.purge_rotation import gcode, hooks, planner, router as api, store
from backend.app.custom.purge_rotation.layout import (
    FACTORY_X,
    FACTORY_Y,
    MAX_INNER_ROWS,
    PROBE_CLEARANCE,
    PROBE_GRID,
    band_depth,
    build_slots,
)

START = (pathlib.Path(__file__).parent / "fixtures" / "a1_factory_start_20260513.gcode").read_text()
SLOTS = build_slots()
URL = "/api/v1/custom/purge-rotation/1"


def part(x0: float, y0: float, x1: float, y1: float, *, start: str = START) -> str:
    """Início + uma peça retangular de duas camadas, com a ida do fatiador a 0,2 mm (sem salto)."""
    body = [
        "; filament start gcode",
        "G90",
        "G21",
        "M83",
        "G1 E-.8 F1800",
        f"G1 X{x0} Y{y0} F42000",
        "G1 Z.4",
        "G1 Z.2",
        "G1 E.8 F1800",
        "G1 F3000",
        f"G1 X{x1} Y{y0} E1",
        f"G1 X{x1} Y{y1} E1",
        f"G1 X{x0} Y{y1} E1",
        f"G1 X{x0} Y{y0} E1",
        "G1 Z.4 F1200",
        f"G1 X{x1} Y{y0} E1",
        f"G1 X{x1} Y{y1} E1",
        "G1 Z10 F900",
        "G1 X0 Y128 F18000",
        "; EXECUTABLE_BLOCK_END",
        "",
    ]
    return start + "\n".join(body)


CENTER = part(100, 110, 150, 150)


@pytest.fixture(autouse=True)
def _memory(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "_path", lambda: tmp_path / "purge_rotation.json")
    monkeypatch.delenv("BAMBUDDY_CUSTOM_PURGE_ROTATION", raising=False)


# ----- grade -----


def test_grade_tem_18_locais_e_o_primeiro_e_o_de_fabrica():
    assert [slot.number for slot in SLOTS] == list(range(1, 19))
    assert (SLOTS[0].x, SLOTS[0].y, SLOTS[0].is_factory) == (FACTORY_X, FACTORY_Y, True)
    assert [slot.row for slot in SLOTS] == [0, 0] + [row for row in range(1, 5) for _ in range(4)]
    assert not any(slot.is_factory for slot in SLOTS[1:])
    assert len(build_slots(0)) == 2 and len(build_slots(2)) == 10 and len(build_slots(99)) == 18
    assert band_depth(0) == pytest.approx(3.0) and band_depth(MAX_INNER_ROWS) == pytest.approx(35.0)


def test_locais_nao_se_sobrepoem_e_cabem_na_mesa():
    for a in SLOTS:
        x0, x1, y0, y1 = a.ritual_box()
        assert x0 >= 0 and x1 <= 256 and y0 >= -1.0, a
        for b in SLOTS:
            if a.number < b.number:
                assert gcode.rect_gap(a.rect(), b.rect()) > 0, (a, b)


def test_nenhum_local_fica_sob_um_ponto_da_malha_de_nivelamento():
    for slot in SLOTS:
        for px in PROBE_GRID:
            for py in PROBE_GRID:
                assert gcode.distance(((px, py),), slot.rect()) >= PROBE_CLEARANCE, (slot, px, py)


# ----- G-code -----


def test_reconhece_o_inicio_de_fabrica_e_recusa_o_que_difere():
    assert gcode.recognizes(CENTER)
    assert not gcode.recognizes(CENTER.replace("G1 X148 F10000", "G1 X149 F10000"))
    assert not gcode.recognizes(CENTER.replace("G2814 Z0.32", "G2814 Z0.40"))
    assert not gcode.recognizes(CENTER.replace("G1 Z0.2\n", "G1 Z0.3\n"))
    assert not gcode.recognizes(CENTER.replace("\n", "\r\n"))
    assert not gcode.recognizes("G28\nG1 X10 Y10 E1\n")


def test_rotate_desloca_so_x_e_y_do_ritual_da_frente():
    slot = SLOTS[1]  # margem da frente, à esquerda
    rotated = gcode.rotate(CENTER, slot)
    changed, problems = gcode.changed_lines(CENTER, rotated)
    assert (changed, problems) == (planner.EXPECTED_CHANGED_LINES, [])
    lines = rotated.split("\n")
    assert "G0 X35 Y-0.5 F30000" in lines and "G1 X75 F10000" in lines
    assert "G1 X35.000 Y-0.500 F30000" in lines and "    G1 X35.000 Y1.000 F30000" in lines
    assert sum(1 for line in lines if line.strip().startswith("G0 X80 E")) == 2
    assert not any(line.strip() == "G1 Z0.2" for line in lines)
    position = lines.index("G1 X35.000 Y-0.500 F30000")
    assert lines[position - 1] == gcode.LIFT and lines[position - 2].startswith(gcode.TAG)
    leave = next(i for i, line in enumerate(lines) if line.startswith(gcode.TAG + "sai a 2 mm"))
    assert lines[leave + 1] == gcode.EXIT and lines.count(gcode.EXIT) == CENTER.split("\n").count(gcode.EXIT) + 1


def test_rotate_para_dentro_da_area_util_desloca_tambem_o_y():
    slot = next(s for s in SLOTS if s.row == 1 and s.x == 76.0)
    lines = gcode.rotate(CENTER, slot).split("\n")
    assert "G0 X76 Y5.5 F30000" in lines
    assert "G1 X76.000 Y5.500 F30000" in lines and "    G1 X76.000 Y7.000 F30000" in lines
    assert "G1 X116 F10000" in lines  # último dos 21 toques


def test_o_inicio_novo_extruda_o_mesmo_e_sai_a_2_mm():
    rotated = gcode.rotate(CENTER, SLOTS[5])
    for run_conditionals in (False, True):
        before = gcode.scan(CENTER, run_conditionals=run_conditionals, stop_at_first_print=True)
        after = gcode.scan(rotated, run_conditionals=run_conditionals, stop_at_first_print=True)
        assert after.start_extrusion == pytest.approx(before.start_extrusion)
        assert before.first_print_z == after.first_print_z == pytest.approx(0.2)
        assert before.end_state["z"] == pytest.approx(0.2) and after.end_state["z"] == gcode.EXIT_Z


def test_scan_entrega_os_trechos_baixos_da_peca():
    seen = []
    gcode.scan(CENTER, run_conditionals=False, on_low=seen.append)
    body = [event for event in seen if event.phase == "body"]
    assert body and all(100 <= x <= 150 and 110 <= y <= 150 for event in body for x, y in event.points)
    # a 2ª camada (0,4 mm) ainda é "baixa"; a saída a 10 mm não
    assert not any(event.text.startswith("G1 X0 Y128") for event in seen)


def test_caixa_de_nivelamento_e_distancias():
    assert gcode.levelling_boxes(CENTER) == [pytest.approx((97.4151, 158.5848, 104.771, 151.038))]
    assert gcode.levelling_boxes("G29\n" + CENTER.replace("G29 A1", ";G29 A1")) == []
    rect = (0.0, 10.0, 0.0, 10.0)
    assert gcode.distance(((13.0, 14.0),), rect) == pytest.approx(5.0)
    assert gcode.distance(((-5.0, 5.0), (15.0, 5.0)), rect) == 0.0
    assert gcode.distance(((12.0, -5.0), (12.0, 20.0)), rect) == pytest.approx(2.0)
    assert gcode.rect_gap(rect, (13.0, 20.0, 14.0, 20.0)) == pytest.approx(5.0)
    assert gcode.rect_gap(rect, (5.0, 20.0, 5.0, 20.0)) == 0.0


# ----- planejador -----


def test_placa_limpa_usa_o_local_de_fabrica_sem_mexer_no_arquivo():
    plan = planner.plan(CENTER, set(), SLOTS)
    assert (plan.slot.number, plan.gcode, plan.block, plan.recognized) == (1, None, None, True)


def test_cada_impressao_vai_para_o_proximo_local_livre():
    for used, expected in (({1}, 2), ({1, 2}, 3), (set(range(1, 18)), 18), ({2, 3}, 1)):
        plan = planner.plan(CENTER, used, SLOTS)
        assert plan.block is None and plan.slot.number == expected, used
        assert plan.gcode is not None and gcode.EXIT in plan.gcode.split("\n")


def test_sem_local_livre_a_impressao_e_barrada():
    plan = planner.plan(CENTER, set(range(1, 19)), SLOTS)
    assert plan.slot is None and plan.gcode is None
    assert "18 locais" in plan.block and planner.CLEAN_HINT in plan.block
    limited = planner.plan(CENTER, {1, 2}, build_slots(0))
    assert limited.slot is None and "2 locais" in limited.block


def test_peca_perto_de_linha_antiga_e_barrada():
    near = part(30, 12, 70, 40)  # a 3 mm do local 3 (X22-72, Y5,5)
    assert planner.plan(near, {1, 2}, SLOTS).block is None  # local 3 livre: a linha vai para outro lugar
    plan = planner.plan(near, {1, 2, 3}, SLOTS)
    assert plan.slot is None and "local 3" in plan.block and planner.CLEAN_HINT in plan.block
    # o mesmo vale para um local usado numa fileira que foi desativada depois
    hidden = planner.plan(near, {3}, build_slots(0))
    assert hidden.slot is None and "local 3" in hidden.block


def test_peca_em_cima_do_local_livre_manda_a_linha_para_o_seguinte():
    plan = planner.plan(part(30, 12, 70, 40), {1, 2}, SLOTS)
    assert plan.block is None and plan.slot.number == 4


def test_peca_colada_na_frente_nao_tira_a_linha_da_margem():
    front = part(120, 3, 200, 30)  # começa a 3 mm da borda, como uma peça que ocupa a mesa toda
    clean = planner.plan(front, set(), SLOTS)
    assert (clean.slot.number, clean.gcode, clean.block) == (1, None, None)
    other = planner.plan(front, {2}, SLOTS)  # o local 2 (X35-85) fica longe da peça
    assert other.block is None and other.slot.number == 1 and other.gcode is not None
    again = planner.plan(front, {1}, SLOTS)  # agora a peça passaria colada na linha antiga
    assert again.slot is None and "local 1" in again.block


def test_ida_ate_a_peca_passa_por_cima_das_linhas_antigas():
    # Peça atrás da faixa, linhas usadas no caminho entre o local novo e a peça.
    used = set(range(1, 12))
    plan = planner.plan(CENTER, used, SLOTS)
    assert plan.block is None and plan.slot.number == 12
    result = gcode.scan(plan.gcode, run_conditionals=True, stop_at_first_print=True)
    occupied = [slot.rect() for slot in SLOTS if slot.number in used]
    lead = [event for event in result.events if event.phase == "lead"]
    assert lead and all(gcode.distance(e.points, rect) >= planner.MARGIN for e in lead for rect in occupied)


def test_inicio_desconhecido_segue_intacto_ou_e_barrado():
    odd = CENTER.replace("G2814 Z0.32", "G2814 Z0.40")
    plan = planner.plan(odd, set(), SLOTS)
    assert (plan.slot.number, plan.gcode, plan.block, plan.recognized) == (1, None, None, False)
    blocked = planner.plan(odd, {1}, SLOTS)
    assert blocked.slot is None and "não é o de fábrica" in blocked.block
    # linhas longe do caminho do arquivo: segue, no local de fábrica
    free = planner.plan(odd, {18}, SLOTS)
    assert (free.slot.number, free.gcode, free.block) == (1, None, None)


def test_nivelamento_em_cima_de_linha_antiga_e_barrado():
    # Duas peças afastadas: o percurso não chega perto do local 3, mas a caixa nivelada o cobre.
    wide = CENTER.replace("G29 A1 X97.4151 Y104.771 I61.1697 J46.267", "G29 A1 X10 Y8 I200 J150")
    assert planner.plan(wide, {1, 2}, SLOTS).block is None
    plan = planner.plan(wide, {1, 2, 3}, SLOTS)
    assert plan.slot is None and "nivelamento" in plan.block and "local 3" in plan.block


# ----- memória -----


def test_memoria_reserva_confirma_e_zera():
    assert store.get(1)["enabled"] is False and store.used_numbers(1) == set()
    store.configure(1, enabled=True)
    store.reserve(1, 2, queue_item_id=7, name="a.gcode.3mf", rotated=True)
    assert store.used_numbers(1) == {2} and store.get(1)["used"]["2"]["confirmed"] is False
    assert store.print_started(1, "a") == {"kind": "dispatch", "slot": 2, "overlap": False}
    assert store.get(1)["used"]["2"]["confirmed"] is True and store.get(1)["pending"] is None
    assert store.print_started(1, "a") is None  # aviso repetido do mesmo trabalho
    assert store.reset(1) == 1
    state = store.get(1)
    assert state["used"] == {} and state["cleaned_at"] and state["enabled"] is True


def test_impressao_de_fora_marca_o_local_de_fabrica():
    store.configure(1, enabled=True)
    assert store.print_started(1, "studio") == {"kind": "external", "slot": 1, "overlap": False}
    assert store.print_started(1, "outro") == {"kind": "external", "slot": 1, "overlap": True}
    assert store.get(1)["used"]["1"]["source"] == "external"
    store.configure(1, enabled=False)
    assert store.print_started(1, "desligado") is None


def test_reenvio_do_mesmo_item_devolve_o_local_reservado():
    store.configure(1, enabled=True)
    store.reserve(1, 3, queue_item_id=7, name="a", rotated=True)
    assert store.release_redispatch(1, 8) is None and store.used_numbers(1) == {3}
    assert store.release_redispatch(1, 7) == 3 and store.used_numbers(1) == set()
    store.reserve(1, 3, queue_item_id=7, name="a", rotated=True)
    store.print_started(1, "a")
    store.reserve(1, 4, queue_item_id=9, name="b", rotated=True)
    store.print_started(1, "b")
    assert store.release_redispatch(1, 9) is None and store.used_numbers(1) == {3, 4}


def test_reserva_vencida_nao_confirma(monkeypatch):
    store.configure(1, enabled=True)
    store.reserve(1, 2, queue_item_id=7, name="a", rotated=True)
    moment = store.time.time()
    monkeypatch.setattr(store.time, "time", lambda: moment + store.PENDING_SECONDS + 1)
    assert store.print_started(1, "x")["kind"] == "external"
    assert store.used_numbers(1) == {1, 2}  # a reserva continua valendo como linha na placa


def test_marcar_a_mao_e_limitar_fileiras():
    store.set_used(1, 5, True)
    assert store.get(1)["used"]["5"]["source"] == "manual"
    store.set_used(1, 5, False)
    assert store.used_numbers(1) == set()
    assert store.configure(1, inner_rows=9)["inner_rows"] == MAX_INNER_ROWS
    assert store.configure(1, inner_rows=1)["inner_rows"] == 1


def test_memoria_corrompida_nao_vira_placa_limpa():
    store._path().write_text("{ isto não é json")
    with pytest.raises(store.StoreError):
        store.get(1)
    with pytest.raises(store.StoreError):
        store.reset(1)


# ----- ganchos -----


def make_3mf(path: pathlib.Path, text: str, plate: int = 1) -> pathlib.Path:
    payload = text.encode()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr(f"Metadata/plate_{plate}.gcode", payload)
        archive.writestr(
            f"Metadata/plate_{plate}.gcode.md5", hashlib.md5(payload, usedforsecurity=False).hexdigest().upper()
        )
        archive.writestr("Metadata/plate_1.png", b"\x89PNG fake")
    return path


class FakeScheduler:
    def __init__(self, accept: bool = True):
        self.accept = accept
        self.failed: list[str] = []
        self.power_off = 0

    async def _fail_dispatch(self, db, item, message):
        self.failed.append(message)
        return self.accept

    async def _power_off_if_needed(self, db, item):
        self.power_off += 1


@pytest.fixture
def dispatch(tmp_path, monkeypatch):
    from backend.app.core import websocket
    from backend.app.services import notification_service as upstream

    pushes: list[tuple] = []
    monkeypatch.setattr(hooks, "_push", lambda title, body, **kw: pushes.append((title, body, kw)))
    queue_failed = AsyncMock()
    monkeypatch.setattr(upstream.notification_service, "on_queue_job_failed", queue_failed)
    toast = AsyncMock()
    monkeypatch.setattr(websocket.ws_manager, "send_queue_item_failed", toast)
    source = make_3mf(tmp_path / "peca.gcode.3mf", CENTER)
    scheduler = FakeScheduler()
    printer = SimpleNamespace(id=1, name="A1", model="A1")
    item = SimpleNamespace(id=7, printer_id=1, created_by_id=None)

    async def run(*, file_path=source, injected=None, plate_id=1, printer=printer, item=item, name="peca.gcode.3mf"):
        return await hooks.rotate_before_upload(scheduler, None, item, printer, name, file_path, plate_id, injected)

    return SimpleNamespace(
        run=run, source=source, scheduler=scheduler, pushes=pushes, queue_failed=queue_failed, toast=toast
    )


async def test_rodizio_desligado_nao_toca_em_nada(dispatch, monkeypatch):
    assert await dispatch.run() == (dispatch.source, None)
    assert not store._path().exists()
    store.configure(1, enabled=True)
    assert await dispatch.run(printer=SimpleNamespace(id=1, name="P", model="P1S")) == (dispatch.source, None)
    assert await dispatch.run(name="penplot_desenho.gcode.3mf") == (dispatch.source, None)
    monkeypatch.setenv("BAMBUDDY_CUSTOM_PURGE_ROTATION", "0")
    assert await dispatch.run() == (dispatch.source, None)
    assert store.used_numbers(1) == set() and dispatch.scheduler.failed == []


async def test_placa_limpa_manda_o_arquivo_original_e_reserva_o_local_1(dispatch):
    store.configure(1, enabled=True)
    assert await dispatch.run() == (dispatch.source, None)
    record = store.get(1)["used"]["1"]
    assert (record["confirmed"], record["rotated"], record["name"]) == (False, False, "peca.gcode.3mf")
    assert store.get(1)["pending"]["queue_item_id"] == 7


async def test_com_linha_na_placa_manda_copia_com_o_gcode_ajustado(dispatch, tmp_path):
    store.configure(1, enabled=True)
    store.set_used(1, 1, True)
    injected = tmp_path / "injetado.3mf"
    injected.write_bytes(dispatch.source.read_bytes())
    path, cleanup = await dispatch.run(file_path=injected, injected=injected)
    try:
        assert path == cleanup and path not in (dispatch.source, injected) and path.suffix == ".3mf"
        assert not injected.exists()  # a cópia anterior do upstream foi substituída
        with zipfile.ZipFile(dispatch.source) as old, zipfile.ZipFile(path) as new:
            assert new.namelist() == old.namelist()
            text = new.read("Metadata/plate_1.gcode")
            assert b"G0 X35 Y-0.5 F30000" in text and b"[rodizio] local 2" in text
            assert new.read("Metadata/plate_1.gcode.md5").decode() == (
                hashlib.md5(text, usedforsecurity=False).hexdigest().upper()
            )
            assert new.read("Metadata/plate_1.png") == old.read("Metadata/plate_1.png")
        assert store.get(1)["used"]["2"]["rotated"] is True and dispatch.scheduler.failed == []
    finally:
        path.unlink(missing_ok=True)


async def test_usa_o_gcode_da_placa_pedida(dispatch, tmp_path):
    store.configure(1, enabled=True)
    store.set_used(1, 1, True)
    source = tmp_path / "duas.gcode.3mf"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("Metadata/plate_1.gcode", "G28\nG1 X10 Y100 E1\n")
        archive.writestr("Metadata/plate_4.gcode", CENTER)
    path, _ = await dispatch.run(file_path=source, plate_id=4)
    try:
        with zipfile.ZipFile(path) as new:
            assert b"[rodizio] local 2" in new.read("Metadata/plate_4.gcode")
            assert new.read("Metadata/plate_1.gcode") == b"G28\nG1 X10 Y100 E1\n"
    finally:
        path.unlink(missing_ok=True)


async def test_sem_local_livre_o_item_falha_e_o_celular_e_avisado(dispatch):
    store.configure(1, enabled=True)
    for number in range(1, 19):
        store.set_used(1, number, True)
    assert await dispatch.run() is None
    assert len(dispatch.scheduler.failed) == 1 and planner.CLEAN_HINT in dispatch.scheduler.failed[0]
    assert dispatch.scheduler.power_off == 1
    dispatch.queue_failed.assert_awaited_once()
    assert dispatch.toast.await_args.kwargs["reason"] == "purge_rotation"
    title, body, options = dispatch.pushes[0]
    assert "barrada" in title and planner.CLEAN_HINT in body and options["urgent"] is True
    assert store.get(1)["pending"] is None  # nada foi reservado


async def test_item_cancelado_no_meio_nao_gera_aviso(dispatch):
    store.configure(1, enabled=True)
    for number in range(1, 19):
        store.set_used(1, number, True)
    dispatch.scheduler.accept = False
    assert await dispatch.run() is None
    assert dispatch.pushes == [] and dispatch.scheduler.power_off == 0
    dispatch.queue_failed.assert_not_awaited()


async def test_arquivo_ilegivel_so_segue_com_a_placa_limpa(dispatch, tmp_path):
    store.configure(1, enabled=True)
    broken = tmp_path / "quebrado.3mf"
    broken.write_bytes(b"isto nao e um zip")
    assert await dispatch.run(file_path=broken) == (broken, None)
    assert store.used_numbers(1) == {1}
    assert await dispatch.run(file_path=broken, item=SimpleNamespace(id=8, printer_id=1, created_by_id=None)) is None
    assert "não consegui conferir" in dispatch.scheduler.failed[0]


async def test_memoria_corrompida_barra_a_impressao(dispatch):
    store._path().write_text("{")
    assert await dispatch.run() is None
    assert "memória" in dispatch.scheduler.failed[0]


async def test_avisa_quando_os_locais_estao_acabando(dispatch):
    store.configure(1, enabled=True)
    for number in range(1, 16):
        store.set_used(1, number, True)
    path, _ = await dispatch.run()
    path.unlink(missing_ok=True)
    assert [title for title, _, _ in dispatch.pushes] == ["Linha de purga: locais acabando"]
    assert "restam 2 locais" in dispatch.pushes[0][1]


async def test_reenvio_do_mesmo_item_nao_gasta_outro_local(dispatch):
    store.configure(1, enabled=True)
    store.set_used(1, 1, True)
    for _ in range(2):
        path, _ = await dispatch.run()
        path.unlink(missing_ok=True)
    assert store.used_numbers(1) == {1, 2}


def test_inicio_confirma_a_reserva_e_ignora_o_plotter(monkeypatch):
    pushes: list[tuple] = []
    monkeypatch.setattr(hooks, "_push", lambda title, body, **kw: pushes.append((title, body, kw)))
    store.configure(1, enabled=True)
    store.reserve(1, 2, queue_item_id=7, name="peca.gcode.3mf", rotated=True)
    hooks.on_print_start(1, {"filename": "/data/penplot_x.gcode.3mf", "subtask_name": "penplot_x"})
    assert store.get(1)["used"]["2"]["confirmed"] is False
    hooks.on_print_start(1, {"filename": "peca.gcode.3mf", "subtask_name": "peca"})
    assert store.get(1)["used"]["2"]["confirmed"] is True and pushes == []
    hooks.on_print_start(1, {"filename": "studio.3mf", "subtask_name": "studio"})
    assert store.used_numbers(1) == {1, 2} and len(pushes) == 1 and "fora do rodízio" in pushes[0][0]
    assert pushes[0][2]["urgent"] is False  # só linhas na margem da frente
    store.set_used(1, 3, True)
    hooks.on_print_start(1, {"filename": "outro.3mf", "subtask_name": "outro"})
    assert pushes[1][2]["urgent"] is True and "pause e limpe" in pushes[1][1]  # linha dentro da área útil
    hooks.on_print_start(1, None)  # nunca levanta
    store._path().write_text("{")
    hooks.on_print_start(1, {"filename": "x.3mf"})


def test_md5_segue_o_formato_do_arquivo_de_origem():
    digest = hashlib.md5(b"abc", usedforsecurity=False).hexdigest()
    assert hooks._md5_like(None, b"abc") == digest.upper().encode()
    assert hooks._md5_like(b"0A1B\n", b"abc") == (digest.upper() + "\n").encode()
    assert hooks._md5_like(b"0a1b", b"abc") == digest.encode()


# ----- API -----


async def test_api_estado_ligar_marcar_e_limpar(async_client, monkeypatch):
    monkeypatch.setattr(api, "_model", lambda printer_id: "A1")
    state = (await async_client.get(URL)).json()
    assert (state["enabled"], state["supported"], state["total"], state["next"]) == (False, True, 18, 1)
    assert state["slots"][2] == {
        "number": 3,
        "x": 22.0,
        "y": 5.5,
        "row": 1,
        "length": 50.0,
        "used": False,
        "at": None,
        "source": None,
        "name": None,
        "confirmed": None,
        "overlap": False,
    }

    on = (await async_client.put(URL, json={"enabled": True})).json()
    # ligar com a memória vazia: a linha de sempre está no local de fábrica
    assert (on["enabled"], on["used_count"], on["next"], on["slots"][0]["source"]) == (True, 1, 2, "enable")
    marked = (await async_client.put(f"{URL}/slots/1", json={"used": True})).json()
    assert (marked["used_count"], marked["free_count"], marked["next"]) == (1, 17, 2)
    assert marked["slots"][0]["source"] == "manual"
    assert (await async_client.put(f"{URL}/slots/19", json={"used": True})).status_code == 404

    limited = (await async_client.put(URL, json={"inner_rows": 0})).json()
    assert limited["total"] == 2 and limited["band_depth"] == pytest.approx(3.0)
    await async_client.put(f"{URL}/slots/7", json={"used": True})
    assert (await async_client.get(URL)).json()["hidden_used"] == [7]
    assert (await async_client.put(URL, json={"inner_rows": 5})).status_code == 422

    cleaned = (await async_client.post(f"{URL}/reset")).json()
    assert (cleaned["cleared"], cleaned["used_count"], cleaned["hidden_used"]) == (2, 0, [])
    assert cleaned["cleaned_at"] and cleaned["enabled"] is True
    assert json.loads(store._path().read_text())["1"]["used"] == {}


async def test_api_so_liga_na_a1_e_denuncia_memoria_corrompida(async_client, monkeypatch):
    monkeypatch.setattr(api, "_model", lambda printer_id: "P1S")
    assert (await async_client.put(URL, json={"enabled": True})).status_code == 400
    assert (await async_client.get(URL)).json()["supported"] is False
    store._path().write_text("{")
    assert (await async_client.get(URL)).status_code == 500
    assert (await async_client.post(f"{URL}/reset")).status_code == 500
