"""Use Frigate's decoded frame for the configured Obico printer."""

import os

from fastapi import HTTPException

from backend.app.custom.camera_preview import fetch_preview


async def capture_from_frigate(printer_id: int) -> bytes | None:
    if os.environ.get("BAMBUDDY_CUSTOM_OBICO_FRIGATE_PRINTER_ID") != str(printer_id):
        return None
    try:
        return await fetch_preview(printer_id, live_only=True)
    except HTTPException:
        # The standard capture can still get a frame from the main stream.
        return None
