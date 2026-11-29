"""Leva o ritual da frente do início de fábrica da A1 para outro local e confere o percurso baixo.

O início de fábrica (perfil 20260513) encosta e risca a placa em quatro trechos, todos no mesmo lugar:
  1. 21 toques de limpeza do bico (``remove waste by touching``), a 170 °C;
  2. o posicionamento antes do ``G2814`` (referência de altura da linha);
  3. a linha de purga (``extrude cali test``);
  4. a 2ª linha, 1,5 mm atrás, só quando o firmware faz a calibração de fluxo.
``rotate`` desloca só as palavras X/Y desses trechos. Extrusão, velocidades, alturas e temperaturas não mudam.
Entram duas linhas: ``G1 Z5`` antes de ir desenhar a linha (depois do homing a altura é desconhecida) e, no
lugar do ``G1 Z0.2`` final, ``G1 Z2``: o 1º deslocamento do fatiador sai da linha a 0,2 mm de altura e
arrastaria as linhas antigas no caminho. O fatiador desce de novo antes da 1ª extrusão (conferido por simulação).

Qualquer diferença em relação ao padrão conhecido levanta ``UnknownStart`` e o arquivo segue intacto.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from .layout import FACTORY_X, FACTORY_Y, Rect, Slot

START_END = "; MACHINE_START_GCODE_END"
TOUCH_BEGIN = ";===== remove waste by touching start ====="
TOUCH_END = ";===== remove waste by touching end ====="
HOME_END = ";===== home after wipe mouth end"
LINE_HEADER = ";===== extrude cali test"
TAG = "; [rodizio] "
LIFT = "G1 Z5 F1200"
SETTLE = "G1 Z0.2"
EXIT = "G1 Z2 F1200"
EXIT_Z = 2.0
TOUCH_X = tuple(108.0 + 2 * k for k in range(21))
LINE_X = (128.0, 133.0, 138.0, 143.0, 148.0, 153.0)
# Abaixo disto o bico pode esbarrar numa linha antiga (a parte grossa tem 0,3 mm nominais).
LOW_Z = 1.5

_MOVE = re.compile(r"G([0-3])(?![\d.])(.*)", re.I)
_WORD = re.compile(r"([A-Za-z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")
_AXIS = {axis: re.compile(rf"(?<![A-Za-z]){axis}([-+]?(?:\d+\.?\d*|\.\d+))") for axis in "XY"}


class UnknownStart(ValueError):
    """O início do G-code não é o de fábrica conferido: não dá para mudar o local com segurança."""


def _active(line: str) -> bool:
    stripped = line.strip()
    return bool(stripped) and not stripped.startswith(";")


def _code(line: str) -> str:
    return line.split(";", 1)[0].strip()


def _one(indexes: list[int], what: str) -> int:
    if len(indexes) != 1:
        raise UnknownStart(f"esperava 1 ocorrência de {what}; achei {len(indexes)}")
    return indexes[0]


def _xy_moves(lines: list[str], begin: int, end: int) -> list[int]:
    found = []
    for i in range(begin, end):
        if not _active(lines[i]):
            continue
        match = _MOVE.match(_code(lines[i]))
        if match and any(letter.upper() in "XY" for letter, _ in _WORD.findall(match.group(2))):
            found.append(i)
    return found


def _shift_axis(line: str, axis: str, delta: float, expected: float) -> str:
    body, sep, comment = line.partition(";")
    matches = list(_AXIS[axis].finditer(body))
    if len(matches) != 1:
        raise UnknownStart(f"esperava 1 palavra {axis} em '{line.strip()}'")
    token = matches[0].group(1)
    if abs(float(token) - expected) > 1e-9:
        raise UnknownStart(f"{axis}={token} em '{line.strip()}', esperava {expected:g}")
    if delta == 0:
        return line
    decimals = len(token.split(".")[1]) if "." in token else 0
    value = float(token) + delta
    if abs(value - round(value, decimals)) > 1e-9:
        raise UnknownStart(f"deslocamento {delta:g} não cabe nas casas de '{line.strip()}'")
    start, end = matches[0].span(1)
    return body[:start] + f"{value:.{decimals}f}" + body[end:] + sep + comment


@dataclass
class _Start:
    end: int
    touch_begin: int
    touch_xy: list[int]  # ida + 20 passos, na ordem
    position: int
    line1: list[int]
    go2: int
    line2: list[int]
    settle: int


def _locate(lines: list[str]) -> _Start:
    end = _one([i for i, t in enumerate(lines) if t.strip() == START_END], "fim do início")

    # 1. toques de limpeza do bico
    t0 = _one([i for i in range(end) if lines[i].strip() == TOUCH_BEGIN], "começo dos toques")
    t1 = _one([i for i in range(t0, end) if lines[i].strip() == TOUCH_END], "fim dos toques")
    go = _one([i for i in range(t0, t1) if re.fullmatch(r"G0 X108 Y-0\.5 F30000", lines[i].strip())], "ida aos toques")
    steps = [i for i in range(t0, t1) if re.fullmatch(r"G1 X\d+ F10000", lines[i].strip())]
    if len(steps) != 20:
        raise UnknownStart(f"esperava 20 passos entre toques; achei {len(steps)}")
    touch_xy = sorted([go, *steps])
    if _xy_moves(lines, t0, t1) != touch_xy:
        raise UnknownStart("há outro movimento em X/Y dentro do bloco dos toques")
    touches = sum(1 for i in range(t0, t1) if _code(lines[i]).startswith("G380 S3 Z-5"))
    if touches != 21:
        raise UnknownStart(f"esperava 21 toques (G380 S3 Z-5); achei {touches}")

    # 2. posicionamento antes do G2814
    home_end = _one([i for i in range(end) if lines[i].startswith(HOME_END)], "fim do 'home after wipe mouth'")
    header = _one([i for i in range(end) if lines[i].startswith(LINE_HEADER)], "cabeçalho da linha de purga")
    position = _one(
        [i for i in range(home_end, header) if lines[i].strip() == "G1 X108.000 Y-0.500 F30000"],
        "posicionamento da linha",
    )
    if _xy_moves(lines, home_end, header) != [position]:
        raise UnknownStart("há outro movimento em X/Y entre o fim do home e a linha de purga")
    after = [_code(lines[i]) for i in range(position + 1, header) if _active(lines[i])][:3]
    if after != ["G1 Z0.300 F1200", "M400", "G2814 Z0.32"]:
        raise UnknownStart(f"depois do posicionamento esperava Z0.300, M400 e G2814; achei {after}")

    # 3. linha de purga
    restore = _one([i for i in range(header, end) if lines[i].strip() == "M900 R"], "'M900 R'")
    line1 = [i for i in range(header, restore) if _active(lines[i]) and re.match(r"G0 X\d+ E", lines[i].strip())]
    if len(line1) != 6:
        raise UnknownStart(f"esperava 6 trechos na linha de purga; achei {len(line1)}")
    rest = [lines[i].strip() for i in _xy_moves(lines, header, restore) if i not in line1]
    if rest != ["G1 X1 Z-0.300", "G1 X4"]:
        raise UnknownStart(f"movimentos inesperados na linha de purga: {rest}")

    # 4. 2ª linha (condicional)
    judge = _one(
        [i for i in range(restore, end) if lines[i].strip() == "M1002 judge_flag extrude_cali_flag"],
        "judge_flag da 2ª linha",
    )
    opener = next((i for i in range(judge + 1, end) if _active(lines[i])), None)
    if opener is None or lines[opener].strip() != "M622 J1":
        raise UnknownStart("depois do judge_flag da 2ª linha esperava 'M622 J1'")
    closer = next((i for i in range(opener + 1, end) if _code(lines[i]).startswith("M623")), None)
    if closer is None:
        raise UnknownStart("não achei o M623 que fecha a 2ª linha")
    go2 = _one([i for i in range(opener, closer) if lines[i].strip() == "G1 X108.000 Y1.000 F30000"], "ida à 2ª linha")
    line2 = [i for i in range(opener, closer) if _active(lines[i]) and re.match(r"G0 X\d+ E", lines[i].strip())]
    if len(line2) != 6:
        raise UnknownStart(f"esperava 6 trechos na 2ª linha; achei {len(line2)}")
    rest = [lines[i].strip() for i in _xy_moves(lines, opener, closer) if i not in line2 and i != go2]
    if rest != ["G1 X1 Z-0.300", "G1 X4"]:
        raise UnknownStart(f"movimentos inesperados na 2ª linha: {rest}")

    # 5. a descida para 0,2 mm que fecha o ritual
    settle = next((i for i in range(closer + 1, end) if _active(lines[i])), None)
    if settle is None or _code(lines[settle]) != SETTLE:
        raise UnknownStart(f"depois da 2ª linha esperava '{SETTLE}'")
    return _Start(end, t0, touch_xy, position, line1, go2, line2, settle)


def recognizes(text: str) -> bool:
    """O início deste G-code é o de fábrica conferido? (estrutura e cada coordenada do ritual da frente)"""
    try:
        rotate(text, Slot(1, FACTORY_X, FACTORY_Y, 0))
    except UnknownStart:
        return False
    return True


def rotate(text: str, slot: Slot) -> str:
    """O G-code com o ritual da frente no local ``slot`` e a saída por cima das linhas antigas."""
    if "\r" in text:
        raise UnknownStart("G-code com CRLF")
    lines = text.split("\n")
    start = _locate(lines)
    dx, dy = slot.dx, slot.dy

    lines[start.touch_xy[0]] = _shift_axis(_shift_axis(lines[start.touch_xy[0]], "X", dx, TOUCH_X[0]), "Y", dy, -0.5)
    for i, x in zip(start.touch_xy[1:], TOUCH_X[1:], strict=True):
        lines[i] = _shift_axis(lines[i], "X", dx, x)
    lines[start.position] = _shift_axis(_shift_axis(lines[start.position], "X", dx, 108.0), "Y", dy, -0.5)
    lines[start.go2] = _shift_axis(_shift_axis(lines[start.go2], "X", dx, 108.0), "Y", dy, 1.0)
    for group in (start.line1, start.line2):
        for i, x in zip(group, LINE_X, strict=True):
            lines[i] = _shift_axis(lines[i], "X", dx, x)

    # De baixo para cima, para os índices de cima continuarem valendo.
    lines[start.settle : start.settle + 1] = [
        TAG + f"sai a {EXIT_Z:g} mm de altura, por cima das linhas antigas (era '{SETTLE}')",
        EXIT,
    ]
    lines[start.position : start.position] = [TAG + "sobe antes de ir ao local da linha", LIFT]
    lines[start.touch_begin : start.touch_begin] = [
        TAG + f"local {slot.number}: toques, G2814 e linhas em X{slot.x:g} Y{slot.y:g} (fabrica: X108 Y-0.5)"
    ]
    return "\n".join(lines)


def levelling_boxes(text: str) -> list[Rect]:
    """As áreas que o início manda nivelar (``G29 ... X Y I J``, a caixa da 1ª camada)."""
    boxes: list[Rect] = []
    for raw in text.split("\n"):
        if raw.strip() == START_END:
            break
        code = _code(raw)
        if not re.match(r"G29(?![\d.])", code, re.I):
            continue
        words = {letter.upper(): float(value) for letter, value in _WORD.findall(code[3:])}
        if all(axis in words for axis in "XYIJ"):
            boxes.append((words["X"], words["X"] + words["I"], words["Y"], words["Y"] + words["J"]))
    return boxes


def rect_gap(a: Rect, b: Rect) -> float:
    """Distância entre dois retângulos (0 se encostam ou se sobrepõem)."""
    return math.hypot(max(a[0] - b[1], 0.0, b[0] - a[1]), max(a[2] - b[3], 0.0, b[2] - a[3]))


# ----- simulação do percurso -----


@dataclass
class LowEvent:
    line: int  # 1 = primeira linha do arquivo
    text: str
    points: tuple[tuple[float, float], ...]  # 1 ponto (toque ou descida) ou 2 (trecho reto)
    phase: str  # "start" (até o fim do início), "lead" (até a 1ª extrusão da peça) ou "body"


@dataclass
class Scan:
    start_extrusion: float = 0.0
    end_state: dict | None = None
    first_print_z: float | None = None
    first_print_line: int | None = None
    unknown_origin: int = 0
    events: list[LowEvent] = field(default_factory=list)


def scan(
    text: str,
    *,
    run_conditionals: bool,
    stop_at_first_print: bool = False,
    on_low: Callable[[LowEvent], None] | None = None,
    roi: Rect | None = None,
) -> Scan:
    """Interpreta modos, posição e extrusão e entrega os trechos baixos (Z < ``LOW_Z``, toque ou Z desconhecido).

    ``run_conditionals`` decide se os blocos ``M622 ... M623`` do firmware são executados ou pulados.
    Com ``on_low`` os trechos vão para a função; sem ela, ficam em ``Scan.events``. ``roi`` descarta cedo o que
    passa longe (retângulo já com a margem).
    """
    result = Scan()
    emit = on_low or result.events.append
    lines = text.split("\n")
    try:
        end = lines.index(START_END)
    except ValueError:
        end = -1
    absolute, rel_e = True, False
    x: float | None = None
    y: float | None = None
    z: float | None = None
    e_abs = 0.0
    depth = 0
    phase = "start" if end >= 0 else "body"

    def low_point(index: int, code: str, px: float | None, py: float | None) -> None:
        if px is None or py is None:
            return
        if roi and not (roi[0] <= px <= roi[1] and roi[2] <= py <= roi[3]):
            return
        emit(LowEvent(index + 1, code, ((px, py),), phase))

    def low_segment(index: int, code: str, ax: float, ay: float, bx: float, by: float) -> None:
        if roi and (max(ax, bx) < roi[0] or min(ax, bx) > roi[1] or max(ay, by) < roi[2] or min(ay, by) > roi[3]):
            return
        emit(LowEvent(index + 1, code, ((ax, ay), (bx, by)), phase))

    for index, raw in enumerate(lines):
        if index == end:
            result.end_state = {"x": x, "y": y, "z": z, "absolute": absolute, "rel_e": rel_e}
            phase = "lead"
        stripped = raw.lstrip()
        if not stripped or stripped[0] == ";":
            continue
        first = stripped[0]
        if first not in "GgMm":
            continue
        code = stripped.split(";", 1)[0].strip()
        if first in "Mm":
            if code.startswith("M62"):
                if re.match(r"M622(?![\d.])", code):
                    depth += 1
                elif re.match(r"M623(?![\d.])", code):
                    depth = max(0, depth - 1)
            elif depth and not run_conditionals:
                continue
            elif re.match(r"M82(?![\d.])", code):
                rel_e = False
            elif re.match(r"M83(?![\d.])", code):
                rel_e = True
            continue
        if depth and not run_conditionals:
            continue
        move = _MOVE.match(code)
        if move is None:
            if re.match(r"G90(?![\d.])", code):
                absolute = True
            elif re.match(r"G91(?![\d.])", code):
                absolute = False
            elif re.match(r"G92(?![\d.])", code):
                for letter, value in _WORD.findall(code[3:]):
                    letter = letter.upper()
                    if letter == "X":
                        x = float(value)
                    elif letter == "Y":
                        y = float(value)
                    elif letter == "Z":
                        z = float(value)
                    elif letter == "E":
                        e_abs = float(value)
            elif re.match(r"G380(?![\d.])", code):
                words = {letter.upper(): float(value) for letter, value in _WORD.findall(code[4:])}
                if words.get("Z", 0.0) < 0 and x is not None and y is not None:
                    z = 0.0  # desce até encostar na placa
                    low_point(index, code, x, y)
                else:
                    z = None
            elif re.match(r"G28(?![\d.])", code):
                axes = {token[0].upper() for token in code.split()[1:] if token[0].upper() in "XYZ"}
                if not axes or axes & {"X", "Y"}:
                    x = y = None
                if not axes or "Z" in axes:
                    z = None
            elif re.match(r"G29(?![\d.])", code):
                x = y = z = None
            continue

        words = {letter.upper(): float(value) for letter, value in _WORD.findall(move.group(2))}
        x0, y0, z0 = x, y, z
        if "X" in words:
            x = words["X"] if absolute else (None if x is None else x + words["X"])
        if "Y" in words:
            y = words["Y"] if absolute else (None if y is None else y + words["Y"])
        if "Z" in words:
            z = words["Z"] if absolute else (None if z is None else z + words["Z"])
        delta_e = 0.0
        if "E" in words:
            if rel_e:
                delta_e = words["E"]
            else:
                delta_e, e_abs = words["E"] - e_abs, words["E"]
        if phase == "start":
            result.start_extrusion = round(result.start_extrusion + delta_e, 6)
        has_xy = "X" in words or "Y" in words
        if phase != "body" and index > end >= 0 and delta_e > 0 and has_xy:
            result.first_print_z = z
            result.first_print_line = index + 1
            if stop_at_first_print:
                return result
            phase = "body"

        low = z is None or z0 is None or min(z, z0) < LOW_Z
        if not low:
            continue
        if not has_xy:
            low_point(index, code, x, y)
            continue
        if x is None or y is None:
            continue
        if x0 is None or y0 is None:
            result.unknown_origin += 1
            low_point(index, code, x, y)
            continue
        kind = move.group(1)
        if kind in "01" or ("I" not in words and "J" not in words):
            low_segment(index, code, x0, y0, x, y)
            continue
        for ax, ay, bx, by in _arc_chords(x0, y0, x, y, words.get("I", 0.0), words.get("J", 0.0), kind == "2"):
            low_segment(index, code, ax, ay, bx, by)
    return result


def _arc_chords(
    x0: float, y0: float, x1: float, y1: float, i: float, j: float, clockwise: bool
) -> Iterable[tuple[float, float, float, float]]:
    cx, cy = x0 + i, y0 + j
    radius = math.hypot(i, j)
    if radius < 1e-9:
        yield (x0, y0, x1, y1)
        return
    a0 = math.atan2(y0 - cy, x0 - cx)
    a1 = math.atan2(y1 - cy, x1 - cx)
    sweep = a1 - a0
    if clockwise:
        if sweep >= -1e-9:
            sweep -= 2 * math.pi
    elif sweep <= 1e-9:
        sweep += 2 * math.pi
    steps = max(2, min(720, math.ceil(abs(sweep) * radius)))
    px, py = x0, y0
    for step in range(1, steps + 1):
        if step == steps:
            qx, qy = x1, y1
        else:
            angle = a0 + sweep * step / steps
            qx, qy = cx + radius * math.cos(angle), cy + radius * math.sin(angle)
        yield (px, py, qx, qy)
        px, py = qx, qy


# ----- distâncias -----


def _point_rect(px: float, py: float, rect: Rect) -> float:
    return math.hypot(max(rect[0] - px, 0.0, px - rect[1]), max(rect[2] - py, 0.0, py - rect[3]))


def _point_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    vx, vy = bx - ax, by - ay
    length2 = vx * vx + vy * vy
    if length2 < 1e-18:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / length2))
    return math.hypot(px - (ax + t * vx), py - (ay + t * vy))


def _crosses(ax: float, ay: float, bx: float, by: float, rect: Rect) -> bool:
    """Liang-Barsky: o trecho tem algum ponto dentro do retângulo?"""
    t0, t1 = 0.0, 1.0
    dx, dy = bx - ax, by - ay
    for p, q in ((-dx, ax - rect[0]), (dx, rect[1] - ax), (-dy, ay - rect[2]), (dy, rect[3] - ay)):
        if abs(p) < 1e-12:
            if q < 0:
                return False
            continue
        r = q / p
        if p < 0:
            if r > t1:
                return False
            t0 = max(t0, r)
        else:
            if r < t0:
                return False
            t1 = min(t1, r)
    return t0 <= t1


def distance(points: tuple[tuple[float, float], ...], rect: Rect) -> float:
    """Menor distância entre um ponto ou trecho reto e um retângulo (0 se encostam)."""
    if len(points) == 1:
        return _point_rect(points[0][0], points[0][1], rect)
    (ax, ay), (bx, by) = points
    if _crosses(ax, ay, bx, by, rect):
        return 0.0
    best = min(_point_rect(ax, ay, rect), _point_rect(bx, by, rect))
    for cx, cy in ((rect[0], rect[2]), (rect[0], rect[3]), (rect[1], rect[2]), (rect[1], rect[3])):
        best = min(best, _point_segment(cx, cy, ax, ay, bx, by))
    return best


def inside(points: tuple[tuple[float, float], ...], rect: Rect) -> bool:
    return all(rect[0] <= px <= rect[1] and rect[2] <= py <= rect[3] for px, py in points)


def changed_lines(original: str, rotated: str) -> tuple[int, list[str]]:
    """Quantas linhas mudaram (fora as inseridas) e o que mudou além de X/Y. Para conferir ``rotate``."""
    before = original.split("\n")
    after = [line for line in rotated.split("\n") if not line.startswith(TAG)]
    problems: list[str] = []
    lifts = [i for i, line in enumerate(after) if line == LIFT and (i >= len(before) or before[i] != LIFT)]
    if len(lifts) != 1:
        return 0, [f"esperava 1 '{LIFT}' inserido; achei {len(lifts)}"]
    del after[lifts[0]]
    if len(before) != len(after):
        return 0, [f"o número de linhas mudou: {len(before)} -> {len(after)}"]
    changed = 0
    for number, (old, new) in enumerate(zip(before, after, strict=True), start=1):
        if old == new:
            continue
        if old.strip() == SETTLE and new == EXIT:
            continue
        changed += 1
        blank_old = _AXIS["Y"].sub("Y#", _AXIS["X"].sub("X#", old))
        blank_new = _AXIS["Y"].sub("Y#", _AXIS["X"].sub("X#", new))
        if blank_old != blank_new:
            problems.append(f"linha {number}: mudou algo além de X/Y: '{old.strip()}' -> '{new.strip()}'")
    return changed, problems
