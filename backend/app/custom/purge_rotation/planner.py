"""Escolhe o local da linha de purga para um G-code e decide se a impressão pode sair.

Regras, com a distância medida do centro do bico até a área de cada local (``Slot.rect``):
  - todo trecho baixo da peça (Z < 1,5 mm) fica a ``MARGIN`` ou mais dos locais usados; se não ficar, a impressão
    é barrada até o dono limpar as linhas (uma linha antiga tem 0,3 mm ou mais de altura e a 1ª camada passa a 0,2);
  - a peça também não pode cobrir o local de dentro da área útil que vai receber a linha desta impressão:
    tenta-se o próximo livre. Os dois locais da margem da frente nunca contam como cobertos: ficam no mesmo Y
    da linha de fábrica, que o fatiador já respeita;
  - dentro do próprio local (toques, linhas, limpeza) o bico pode passar a ``RITUAL_MARGIN`` dos vizinhos;
  - o resto do início e a ida até a peça respeitam ``MARGIN``;
  - a área que o início manda nivelar (a caixa da 1ª camada) fica a ``LEVELLING_MARGIN`` dos locais usados: se a
    impressora tocar a mesa dentro da caixa, não toca em cima de uma linha. Os pontos fixos da malha ficam
    livres pelo desenho da grade (``layout.PROBE_GRID``).
Os blocos condicionais do firmware (``M622``) são simulados pulados e executados; os dois casos têm que passar.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from . import gcode
from .layout import Rect, Slot, build_slots

log = logging.getLogger("custom.purge_rotation")

MARGIN = 5.0
RITUAL_MARGIN = 2.0
LEVELLING_MARGIN = 2.0
EXPECTED_CHANGED_LINES = 35
CLEAN_HINT = "Limpe as linhas da frente da placa e toque em “Limpei as linhas”."
PREFIX = "Rodízio da linha de purga: "


@dataclass
class Plan:
    slot: Slot | None  # local que recebe a linha desta impressão
    gcode: str | None  # G-code novo; None = o arquivo segue como está
    block: str | None = None  # motivo para não imprimir
    recognized: bool = True
    body_clearance: float | None = None  # menor distância entre o percurso baixo da peça e um local usado


def _roi(slots: list[Slot], extra: float) -> Rect:
    rects = [slot.rect() for slot in slots]
    return (
        min(r[0] for r in rects) - extra,
        max(r[1] for r in rects) + extra,
        min(r[2] for r in rects) - extra,
        max(r[3] for r in rects) + extra,
    )


def _body_distances(text: str, slots: list[Slot]) -> dict[int, float]:
    """Menor distância entre os trechos baixos da peça e cada local (``inf`` quando passam longe)."""
    rects = {slot.number: slot.rect() for slot in slots}
    best = dict.fromkeys(rects, float("inf"))

    def on_low(event: gcode.LowEvent) -> None:
        if event.phase != "body":
            return
        for number, rect in rects.items():
            found = gcode.distance(event.points, rect)
            if found < best[number]:
                best[number] = found

    for run_conditionals in (False, True):
        gcode.scan(text, run_conditionals=run_conditionals, on_low=on_low, roi=_roi(slots, MARGIN))
    return best


def _start_problem(text: str, slot: Slot | None, occupied: dict[int, Rect], roi: Rect) -> str | None:
    """O início e a ida até a peça encostam em algum local usado? Devolve a descrição do 1º problema."""
    box = slot.ritual_box() if slot else None
    for run_conditionals in (False, True):
        result = gcode.scan(text, run_conditionals=run_conditionals, stop_at_first_print=True, roi=roi)
        for event in result.events:
            in_ritual = box is not None and event.phase == "start" and gcode.inside(event.points, box)
            needed = RITUAL_MARGIN if in_ritual else MARGIN
            for number, rect in occupied.items():
                found = gcode.distance(event.points, rect)
                if found < needed - 1e-9:
                    return f"linha {event.line} ({event.text}) passa a {found:.1f} mm do local {number}"
    return None


def _same_start(original: str, rotated: str, slot: Slot) -> str | None:
    """O G-code novo extruda o mesmo e chega à 1ª extrusão da peça na mesma altura?"""
    changed, problems = gcode.changed_lines(original, rotated)
    if problems:
        return problems[0]
    expected = 0 if slot.is_factory else EXPECTED_CHANGED_LINES
    if changed != expected:
        return f"{changed} linhas mudaram; esperava {expected}"
    for run_conditionals in (False, True):
        before = gcode.scan(original, run_conditionals=run_conditionals, stop_at_first_print=True, roi=(0, 0, 0, 0))
        after = gcode.scan(rotated, run_conditionals=run_conditionals, stop_at_first_print=True, roi=(0, 0, 0, 0))
        if abs(before.start_extrusion - after.start_extrusion) > 1e-6:
            return f"a extrusão do início mudou ({before.start_extrusion} -> {after.start_extrusion})"
        if before.first_print_z is None or before.first_print_z != after.first_print_z:
            return f"a 1ª extrusão da peça sairia a Z={after.first_print_z} (era {before.first_print_z})"
        old, new = before.end_state or {}, after.end_state or {}
        if (old.get("absolute"), old.get("rel_e")) != (new.get("absolute"), new.get("rel_e")):
            return "os modos de posição/extrusão no fim do início mudaram"
        if new.get("z") != gcode.EXIT_Z:
            return f"o início terminaria a Z={new.get('z')} (esperava {gcode.EXIT_Z})"
    return None


def _names(numbers: list[int]) -> str:
    return ("local " if len(numbers) == 1 else "locais ") + ", ".join(str(n) for n in sorted(numbers))


def plan(text: str, used: set[int], slots: list[Slot]) -> Plan:
    """Decide o local e, se preciso, o G-code novo. Nunca levanta por causa do conteúdo do arquivo.

    ``slots`` são os locais que podem receber a linha; um local usado fora dessa lista (fileira desativada
    depois de usada) continua contando como linha na placa.
    """
    by_number = {slot.number: slot for slot in build_slots()}
    by_number.update({slot.number: slot for slot in slots})
    everything = list(by_number.values())
    occupied = {number: by_number[number].rect() for number in sorted(used) if number in by_number}
    roi = _roi(everything, MARGIN)
    recognized = gcode.recognizes(text)

    body = _body_distances(text, everything) if (occupied or recognized) else {}
    near = {number: body[number] for number in occupied if body.get(number, float("inf")) < MARGIN - 1e-9}
    clearance = min((body[number] for number in occupied), default=None)
    if near:
        worst = min(near.values())
        return Plan(
            None,
            None,
            f"{PREFIX}a peça passa a {worst:.1f} mm de linhas antigas ({_names(list(near))}); "
            f"o mínimo é {MARGIN:g} mm. {CLEAN_HINT}",
            recognized,
            clearance,
        )

    boxes = gcode.levelling_boxes(text)
    probed = [n for n, rect in occupied.items() if any(gcode.rect_gap(box, rect) < LEVELLING_MARGIN for box in boxes)]
    if probed:
        return Plan(
            None,
            None,
            f"{PREFIX}a área de nivelamento desta peça pega linhas antigas ({_names(probed)}). {CLEAN_HINT}",
            recognized,
            clearance,
        )

    factory = slots[0]
    if not recognized:
        # Não dá para mudar o local: a linha vai onde o arquivo mandar (no início de fábrica, o local 1).
        problem = _start_problem(text, None, occupied, roi) if occupied else None
        if problem:
            return Plan(
                None,
                None,
                f"{PREFIX}o início deste arquivo não é o de fábrica conferido e o percurso encosta em linhas "
                f"antigas ({problem}). {CLEAN_HINT}",
                False,
                clearance,
            )
        return Plan(factory, None, None, False, clearance)

    free = [slot for slot in slots if slot.number not in used]
    if not free:
        return Plan(None, None, f"{PREFIX}os {len(slots)} locais estão usados. {CLEAN_HINT}", True, clearance)

    rejected: list[str] = []
    # Onde a peça cobriria a linha nova. Só vale para dentro da área útil: na margem da frente a linha fica onde
    # a impressora a desenharia sem o rodízio.
    covered = {slot.number for slot in free if slot.row > 0 and body.get(slot.number, float("inf")) < MARGIN - 1e-9}
    candidates = [slot for slot in free if slot.number not in covered]
    for slot in candidates:
        if slot.is_factory and not occupied:
            return Plan(slot, None, None, True, clearance)  # nada na placa: o arquivo segue intacto
        try:
            rotated = gcode.rotate(text, slot)
        except gcode.UnknownStart as exc:  # não deveria acontecer depois de ``recognizes``
            rejected.append(f"local {slot.number}: {exc}")
            continue
        problem = _same_start(text, rotated, slot) or _start_problem(rotated, slot, occupied, roi)
        if problem:
            rejected.append(f"local {slot.number}: {problem}")
            continue
        return Plan(slot, rotated, None, True, clearance)

    if rejected:
        log.warning("rodízio: nenhum local livre passou na conferência: %s", "; ".join(rejected[:6]))
        reason = "nenhum local livre passou na conferência do percurso"
    else:
        reason = "a peça ocupa todos os locais livres"
    return Plan(None, None, f"{PREFIX}{reason}. {CLEAN_HINT}", True, clearance)
