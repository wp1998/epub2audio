from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import Request

from ..pipeline.job_service import JobService


TERMINAL = {"COMPLETED", "FAILED", "CANCELLED"}


async def status_stream(
    request: Request,
    service: JobService,
    job_id: str,
    heartbeat_seconds: int = 15,
) -> AsyncIterator[str]:
    last = ""
    heartbeat = 0
    while True:
        if await request.is_disconnected():
            break
        try:
            status = service.status(job_id)
        except Exception as exc:
            payload = json.dumps({"job_id": job_id, "error": str(exc)}, ensure_ascii=False)
            yield f"event: error\ndata: {payload}\n\n"
            break
        serialized = json.dumps(status, ensure_ascii=False)
        if serialized != last:
            yield f"event: status\ndata: {serialized}\n\n"
            last = serialized
            heartbeat = 0
        else:
            heartbeat += 1
            if heartbeat >= heartbeat_seconds:
                yield ": ping\n\n"
                heartbeat = 0
        if status.get("status") in TERMINAL:
            break
        await asyncio.sleep(1)

