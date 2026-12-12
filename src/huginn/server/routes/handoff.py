"""POST /api/handoff - capture a handoff into the manifest (Milestone 3 commits/pushes)."""

from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException, Request

from huginn.core.models import Handoff
from huginn.git.repo import current_branch, dirty_files
from huginn.server.routes.common import get_state, load_manifest, persist
from huginn.server.routes.state import _handoff_dict

router = APIRouter(tags=["handoff"])


@router.post("/api/handoff", status_code=201)
def trigger_handoff(request: Request, body: dict = Body(...)) -> dict:
    state = get_state(request)
    target = str(body.get("to", "")).strip()
    if not target:
        raise HTTPException(status_code=422, detail="`to` device is required")
    manifest = load_manifest(state)
    data = manifest.to_data()
    if data.devices and target not in data.devices:
        raise HTTPException(status_code=404, detail=f"unknown device: {target}")
    profile, _ = state.resolve_profile()
    alias = state.matched_alias(data, profile)
    dirty = dirty_files(state.paths.repo_root) if body.get("include_dirty") else []
    handoff = Handoff(
        source_device=alias or profile.hostname,
        target_device=target,
        branch=current_branch(state.paths.repo_root) or "",
        summary=str(body.get("summary", "")),
        dirty_files=dirty,
    )
    manifest.set_handoff(handoff)
    persist(state, manifest)
    return {"handoff": _handoff_dict(manifest.to_data().handoff)}
