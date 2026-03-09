from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import StreamingResponse

from ..deps import require_device_scopes
from ..event_bus import event_bus, format_sse

router = APIRouter(prefix="/events", tags=["events"])


@router.get("")
async def stream_events(
    request: Request,
    last_id: str | None = None,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    _: None = Depends(require_device_scopes("events:read")),
):
    async def event_generator():
        current = last_event_id or last_id or "0-0"
        backlog = await asyncio.to_thread(event_bus.since, current)
        emitted = False
        for event in backlog:
            emitted = True
            current = event.id
            yield format_sse(event)
        if last_event_id:
            return
        if emitted or await request.is_disconnected():
            return
        events = await asyncio.to_thread(event_bus.read_blocking, current, 250, 20)
        for event in events:
            yield format_sse(event)

    return StreamingResponse(event_generator(), media_type="text/event-stream")
