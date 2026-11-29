"""custom(purge-rotation): API do rodízio da linha de purga.

- ``GET  /custom/purge-rotation/{id}``: os locais, quais estão usados e o próximo livre.
- ``POST /custom/purge-rotation/{id}/reset``: "Limpei as linhas" (todos os locais voltam a livres).
- ``PUT  /custom/purge-rotation/{id}``: liga/desliga o rodízio na impressora e limita as fileiras de dentro.
  Ao ligar com a memória vazia, o local de fábrica entra como usado.
- ``PUT  /custom/purge-rotation/{id}/slots/{n}``: marca ou libera um local à mão.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.core.auth import RequirePrinterPermissionIfAuthEnabled
from backend.app.core.permissions import Permission

from . import hooks, store
from .layout import MAX_INNER_ROWS, band_depth, build_slots

log = logging.getLogger("custom.purge_rotation")

router = APIRouter(prefix="/custom/purge-rotation", tags=["custom"])


class Config(BaseModel):
    enabled: bool | None = None
    inner_rows: int | None = Field(default=None, ge=0, le=MAX_INNER_ROWS)


class SlotMark(BaseModel):
    used: bool


def _model(printer_id: int) -> str | None:
    from backend.app.services.printer_manager import printer_manager

    return printer_manager.get_model(printer_id)


def _state(printer_id: int) -> dict[str, Any]:
    try:
        entry = store.get(printer_id)
    except store.StoreError as exc:
        raise HTTPException(500, f"Memória do rodízio ilegível: {exc}") from exc
    slots = build_slots(entry["inner_rows"])
    known = {slot.number for slot in slots}
    used = entry["used"]
    items = []
    for slot in slots:
        record = used.get(str(slot.number))
        items.append(
            {
                **slot.as_dict(),
                "used": record is not None,
                "at": (record or {}).get("at"),
                "source": (record or {}).get("source"),
                "name": (record or {}).get("name"),
                "confirmed": (record or {}).get("confirmed"),
                "overlap": bool((record or {}).get("overlap")),
            }
        )
    free = [item["number"] for item in items if not item["used"]]
    model = _model(printer_id)
    return {
        "available": hooks.enabled(),
        "supported": hooks.supports(model),
        "model": model,
        "enabled": bool(entry["enabled"]),
        "inner_rows": entry["inner_rows"],
        "max_inner_rows": MAX_INNER_ROWS,
        "band_depth": band_depth(entry["inner_rows"]),
        "slots": items,
        "total": len(items),
        "used_count": len(items) - len(free),
        "free_count": len(free),
        "next": free[0] if free else None,
        # Usados que ficaram de fora ao reduzir as fileiras: continuam valendo como linhas na placa.
        "hidden_used": sorted(int(number) for number in used if int(number) not in known),
        "cleaned_at": entry["cleaned_at"],
    }


@router.get("/{printer_id}")
async def get_state(printer_id: int, _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_READ)):
    return _state(printer_id)


@router.post("/{printer_id}/reset")
async def reset(printer_id: int, _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL)):
    """ "Limpei as linhas": a placa está sem linha de purga nenhuma."""
    try:
        cleared = store.reset(printer_id)
    except store.StoreError as exc:
        raise HTTPException(500, f"Memória do rodízio ilegível: {exc}") from exc
    log.info("rodízio: impressora %s: linhas limpas (%s locais liberados)", printer_id, cleared)
    return {**_state(printer_id), "cleared": cleared}


@router.put("/{printer_id}")
async def configure(
    printer_id: int, body: Config, _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL)
):
    if body.enabled and not hooks.supports(_model(printer_id)):
        raise HTTPException(400, "O rodízio da linha de purga só existe para a A1")
    try:
        before = store.get(printer_id)
        store.configure(printer_id, enabled=body.enabled, inner_rows=body.inner_rows)
        if body.enabled and not before["enabled"] and not before["used"]:
            # Com o rodízio desligado a linha saía no local de fábrica: até o dono dizer que limpou, ela está lá.
            store.set_used(printer_id, 1, True, source="enable")
    except store.StoreError as exc:
        raise HTTPException(500, f"Memória do rodízio ilegível: {exc}") from exc
    return _state(printer_id)


@router.put("/{printer_id}/slots/{number}")
async def mark_slot(
    printer_id: int,
    number: int,
    body: SlotMark,
    _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_CONTROL),
):
    if number not in {slot.number for slot in build_slots(MAX_INNER_ROWS)}:
        raise HTTPException(404, "Local inexistente")
    try:
        store.set_used(printer_id, number, body.used)
    except store.StoreError as exc:
        raise HTTPException(500, f"Memória do rodízio ilegível: {exc}") from exc
    return _state(printer_id)
