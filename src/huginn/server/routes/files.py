"""GET /api/files and PUT /api/files/note."""

from __future__ import annotations

from fastapi import APIRouter, Body, Request

from huginn.core.manifest import ManifestValidationError
from huginn.git.repo import dirty_files
from huginn.server.routes.common import get_state, load_manifest, persist, validation_error
from huginn.server.routes.state import _file_rows

router = APIRouter(tags=["files"])


@router.get("/api/files")
def list_files(request: Request) -> dict:
    state = get_state(request)
    data = load_manifest(state).to_data()
    dirty = set(dirty_files(state.paths.repo_root))
    return {"files": _file_rows(state, dirty, data)}


@router.get("/api/files/note")
def get_note(request: Request, path: str) -> dict:
    state = get_state(request)
    manifest = load_manifest(state)
    try:
        return {"path": path, "note": manifest.get_note(path)}
    except ManifestValidationError as exc:
        raise validation_error(exc) from exc


@router.put("/api/files/note")
def put_note(request: Request, body: dict = Body(...)) -> dict:
    state = get_state(request)
    manifest = load_manifest(state)
    path = str(body.get("path", ""))
    note = body.get("note")
    try:
        manifest.set_note(path, str(note) if note else None)
    except ManifestValidationError as exc:
        raise validation_error(exc) from exc
    persist(state, manifest)
    return {"path": path, "note": manifest.get_note(path)}
