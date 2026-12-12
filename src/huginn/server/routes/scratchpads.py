"""Scratchpad tabs: GET list, PUT/DELETE /api/scratchpads/{tab}."""

from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException, Request

from huginn.server.routes.common import get_state, load_manifest, persist

router = APIRouter(tags=["scratchpads"])


@router.get("/api/scratchpads")
def list_scratchpads(request: Request) -> dict:
    data = load_manifest(get_state(request)).to_data()
    return {"scratchpads": dict(data.scratchpads)}


@router.put("/api/scratchpads/{tab}")
def put_scratchpad(tab: str, request: Request, body: dict = Body(...)) -> dict:
    state = get_state(request)
    manifest = load_manifest(state)
    manifest.set_scratchpad(tab, str(body.get("content", "")))
    persist(state, manifest)
    return {"tab": tab, "content": manifest.get_scratchpad(tab)}


@router.delete("/api/scratchpads/{tab}")
def delete_scratchpad(tab: str, request: Request) -> dict:
    if tab == "shared":
        raise HTTPException(status_code=400, detail="the shared scratchpad cannot be deleted")
    state = get_state(request)
    manifest = load_manifest(state)
    manifest.set_scratchpad(tab, "")
    # Remove key entirely via tomlkit doc manipulation through save path:
    # set_scratchpad("")+empty semantics are replaced by direct doc edit.
    doc = manifest._doc  # noqa: SLF001 - server shares core internals
    if "scratchpads" in doc and tab in doc["scratchpads"]:
        del doc["scratchpads"][tab]
    persist(state, manifest)
    return {"deleted": tab}
