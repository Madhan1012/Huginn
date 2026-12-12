"""POST /api/handoff - full handoff via the shared git service (3.1).

Push defaults to False from the web UI (explicit body flag to push),
since a stray click must not publish; the CLI defaults to pushing.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException, Request

from huginn.git.handoff import HandoffError, perform_handoff
from huginn.server.routes.common import get_state

router = APIRouter(tags=["handoff"])


@router.post("/api/handoff", status_code=201)
def trigger_handoff(request: Request, body: dict = Body(...)) -> dict:
    state = get_state(request)
    target = str(body.get("to", "")).strip()
    if not target:
        raise HTTPException(status_code=422, detail="`to` device is required")
    try:
        result = perform_handoff(
            state.paths,
            target=target,
            summary=str(body.get("summary", "")),
            include_dirty=bool(body.get("include_dirty")),
            push=bool(body.get("push", False)),
        )
    except HandoffError as exc:
        msg = str(exc)
        status = 404 if msg.startswith("unknown device") else 502
        raise HTTPException(status_code=status, detail=msg) from exc
    return result
