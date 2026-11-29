"""Mantém o estimador de pose do twin rodando no servidor, mesmo sem SSE aberto."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from pathlib import Path

log = logging.getLogger("custom.twin.motion")


class MotionRecorder:
    def __init__(self, record) -> None:
        self.record = record
        self.last_sample: float | None = None
        self.pending: asyncio.Queue[bytes] = asyncio.Queue(maxsize=1)

    def offer(self, snapshot: dict, program: Path | None) -> None:
        if self.pending.full():
            self.pending.get_nowait()
        message = {"snapshot": snapshot, "program": str(program) if program else None}
        self.pending.put_nowait((json.dumps(message, separators=(",", ":")) + "\n").encode())

    async def run(self) -> None:
        while True:
            try:
                await self._run_worker()
                log.warning("Processo de gravação da pose do twin encerrou")
            except (OSError, ValueError):
                log.exception("Falha no processo de gravação da pose do twin")
            self.last_sample = None
            await asyncio.sleep(2)

    async def _run_worker(self) -> None:
        process = await asyncio.create_subprocess_exec(
            "node",
            "--max-old-space-size=128",
            str(Path(__file__).with_name("motion_worker.mjs")),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        assert process.stdin and process.stdout

        async def send() -> None:
            while True:
                process.stdin.write(await self.pending.get())
                await process.stdin.drain()

        sender = asyncio.create_task(send())
        try:
            async for line in process.stdout:
                sample = json.loads(line)
                self.record(sample)
                self.last_sample = sample["at"]
        finally:
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)
            process.stdin.close()
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.terminate()
            await process.wait()
