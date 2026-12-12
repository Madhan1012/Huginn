"""GET/PUT /api/doc - master Markdown document."""

from __future__ import annotations

from fastapi import APIRouter, Body, Request

from huginn.server.routes.common import get_state, load_manifest, persist

router = APIRouter(tags=["doc"])


@router.get("/api/doc")
def get_doc(request: Request) -> dict:
    return {"content": load_manifest(get_state(request)).doc_content}


@router.put("/api/doc")
def put_doc(request: Request, body: dict = Body(...)) -> dict:
    state = get_state(request)
    manifest = load_manifest(state)
    manifest.set_doc(str(body.get("content", "")))
    persist(state, manifest)
    return {"content": manifest.doc_content}
