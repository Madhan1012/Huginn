"""GET /api/events - SSE stream of live-sync events."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from huginn.server.routes.common import get_state
from huginn.server.sse import format_sse

router = APIRouter(tags=["events"])


@router.get("/api/events")
async def events(request: Request) -> StreamingResponse:
    state = get_state(request)
    broadcaster = state.broadcaster
    assert broadcaster is not None

    async def stream():
        queue = broadcaster.subscribe()
        try:
            yield format_sse("connected", {"storage_mode": state.paths.storage_mode})
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event, data = await asyncio.wait_for(queue.get(), timeout=15.0)
                except TimeoutError:
                    yield ": heartbeat\n\n"
                    continue
                yield format_sse(event, data)
        finally:
            broadcaster.unsubscribe(queue)

    return StreamingResponse(stream(), media_type="text/event-stream")
