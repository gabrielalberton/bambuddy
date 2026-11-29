"""Cliente do serviço `a1-calib` (host) que recalibra a pose da câmera. Fala por socket Unix, uma linha JSON por pedido.

O serviço mora no host (ele move a A1, lê a câmera e reinicia o a1-vision); o Bambuddy só liga o botão: confere a impressora, pede a
confirmação de placa limpa e repassa o estado/progresso. Só a impressora 1 tem câmera com visão (como o socket do a1-vision).
"""
from __future__ import annotations

import asyncio
import json
import os

from fastapi import HTTPException

START_STATES = {"IDLE", "FINISH"}  # o a1_move do host também exige isto
VISION_PRINTER_ID = 1


def socket_path() -> str | None:
    explicit = os.environ.get("BAMBUDDY_CUSTOM_TWIN_CALIB_SOCKET")
    if explicit:
        return explicit
    vision = os.environ.get("BAMBUDDY_CUSTOM_TWIN_VISION_SOCKET")
    return os.path.join(os.path.dirname(vision), "calib.sock") if vision else None


async def ask(request: dict, timeout: float = 5.0) -> dict:
    path = socket_path()
    if not path:
        raise HTTPException(503, "Camera pose calibration is not configured")

    async def go():
        reader, writer = await asyncio.open_unix_connection(path, limit=1 << 20)
        try:
            writer.write(json.dumps(request).encode() + b"\n")
            await writer.drain()
            return json.loads(await reader.readline())
        finally:
            writer.close()
            await writer.wait_closed()

    try:
        out = await asyncio.wait_for(go(), timeout)
    except (OSError, ValueError, TimeoutError) as error:
        raise HTTPException(503, "Calibration service is not running") from error
    if not isinstance(out, dict):
        raise HTTPException(502, "Bad answer from the calibration service")
    return out


async def read_motion() -> dict | None:
    """A versão anterior do serviço não publica movimentos."""
    try:
        out = await ask({"cmd": "motion"}, timeout=0.3)
    except HTTPException:
        return None
    return out if out.get("run") else None


def check_can_start(manager, printer_id: int) -> None:
    if printer_id != VISION_PRINTER_ID:
        raise HTTPException(400, "Camera pose calibration is only available for the printer with the vision camera")
    client = manager.get_client(printer_id)
    if client is None or not client.state.connected:
        raise HTTPException(409, "Printer is not connected")
    if client.state.state not in START_STATES:
        raise HTTPException(409, "Printer must be idle")
