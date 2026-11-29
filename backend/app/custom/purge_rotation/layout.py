"""Locais da linha de purga na placa da A1 (256 x 256 mm, Textured PEI).

Medidas do início de fábrica (perfil 20260513 do Bambu Studio): 21 toques de limpeza do bico em X108-148,
linha de purga em X108-153 e limpeza até X158, tudo em Y=-0,5; com calibração de fluxo, uma 2ª linha em Y=1,0.
Cada local repete esse ritual inteiro, deslocado.

Ordem de uso, de fora para dentro:
  1      o local de fábrica (margem da frente, fora da área útil);
  2      a margem da frente à esquerda (a faixa das inscrições só existe de X~29 a X~175);
  3..18  quatro fileiras dentro da área útil (Y = 5,5 / 11,5 / 25,5 / 31,5), quatro locais em cada uma.

O passo de 6 mm entre fileiras deixa a 2ª linha (Y + 1,5) caber sem encostar na fileira seguinte. O vão entre a
2ª e a 3ª fileira é de propósito: a malha de nivelamento da A1 tem 7 x 7 pontos de toque, de 36 em 36 mm, e a
fileira mais à frente fica em Y=20 (medido com ``G29 A1 X4 Y4 I248 J248``). Nenhum local chega a menos de
``PROBE_CLEARANCE`` desses pontos, para o bico nunca tocar a mesa em cima de uma linha antiga.
"""

from __future__ import annotations

from dataclasses import dataclass

FACTORY_X = 108.0
FACTORY_Y = -0.5
SLOT_LENGTH = 50.0  # do 1º toque (X) ao fim da limpeza (X + 50)
SECOND_LINE_DY = 1.5

MARGIN_ROW_X = (108.0, 35.0)
INNER_ROW_Y = (5.5, 11.5, 25.5, 31.5)
INNER_ROW_X = (22.0, 76.0, 130.0, 184.0)
MAX_INNER_ROWS = len(INNER_ROW_Y)

# Pontos fixos da malha de nivelamento (toque do bico): 20, 56, ... 236 nos dois eixos.
PROBE_GRID = tuple(20.0 + 36.0 * k for k in range(7))
PROBE_CLEARANCE = 3.0

# x0, x1, y0, y1
Rect = tuple[float, float, float, float]


@dataclass(frozen=True)
class Slot:
    number: int  # ordem de uso, a partir de 1
    x: float  # X do começo do ritual
    y: float  # Y da linha
    row: int  # 0 = margem da frente; 1.. = fileiras de dentro

    @property
    def dx(self) -> float:
        return self.x - FACTORY_X

    @property
    def dy(self) -> float:
        return self.y - FACTORY_Y

    @property
    def is_factory(self) -> bool:
        return self.dx == 0 and self.dy == 0

    def rect(self) -> Rect:
        """Área que as linhas deste local ocupam na placa (1ª e 2ª linha, com a largura da parte grossa)."""
        return (self.x - 1.0, self.x + SLOT_LENGTH + 1.0, self.y - 2.0, self.y + SECOND_LINE_DY + 2.0)

    def ritual_box(self) -> Rect:
        """Onde o centro do bico anda baixo durante o ritual deste local (toques, linhas e limpeza)."""
        return (self.x - 0.5, self.x + SLOT_LENGTH + 0.5, self.y - 0.5, self.y + SECOND_LINE_DY + 0.5)

    def as_dict(self) -> dict:
        return {"number": self.number, "x": self.x, "y": self.y, "row": self.row, "length": SLOT_LENGTH}


def build_slots(inner_rows: int = MAX_INNER_ROWS) -> list[Slot]:
    """Os locais na ordem de uso. ``inner_rows`` limita quantas fileiras entram na área útil (0 a 4)."""
    rows = max(0, min(MAX_INNER_ROWS, int(inner_rows)))
    slots = [Slot(i + 1, x, FACTORY_Y, 0) for i, x in enumerate(MARGIN_ROW_X)]
    for row, y in enumerate(INNER_ROW_Y[:rows], start=1):
        for x in INNER_ROW_X:
            slots.append(Slot(len(slots) + 1, x, y, row))
    return slots


def band_depth(inner_rows: int = MAX_INNER_ROWS) -> float:
    """Até que Y a faixa dos locais avança na área útil (0 quando só a margem é usada)."""
    slots = build_slots(inner_rows)
    return max(0.0, max(slot.rect()[3] for slot in slots))
