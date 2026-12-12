"""Task CRUD: GET/POST /api/tasks, PATCH/DELETE /api/tasks/{id}."""

from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException, Request

from huginn.core.manifest import ManifestValidationError
from huginn.server.routes.common import get_state, load_manifest, persist, validation_error

router = APIRouter(tags=["tasks"])

_PATCHABLE = ("title", "status", "device", "tags", "file", "assignee", "priority", "due")


def _payloads(state, data, scope: str, tag: str | None) -> list[dict]:
    profile, _ = state.resolve_profile()
    alias = state.matched_alias(data, profile)
    runnable = state.runnable_map(data, alias)
    out = []
    for t in data.tasks:
        if scope == "this_device" and not runnable.get(t.id, False):
            continue
        if tag and tag not in t.tags:
            continue
        out.append(state.task_payload(t, runnable.get(t.id, False)))
    return out


@router.get("/api/tasks")
def list_tasks(
    request: Request, scope: str = "all", tag: str | None = None
) -> dict:
    state = get_state(request)
    data = load_manifest(state).to_data()
    return {"tasks": _payloads(state, data, scope, tag)}


@router.post("/api/tasks", status_code=201)
def create_task(request: Request, body: dict = Body(...)) -> dict:
    state = get_state(request)
    manifest = load_manifest(state)
    try:
        task = manifest.add_task(
            str(body.get("title", "")),
            device=str(body.get("device") or "@any"),
            tags=[str(t) for t in body.get("tags") or []],
            file=body.get("file"),
        )
    except ManifestValidationError as exc:
        raise validation_error(exc) from exc
    persist(state, manifest)
    data = manifest.to_data()
    runnable = state.runnable_map(data, state.matched_alias(data, state.resolve_profile()[0]))
    return state.task_payload(task, runnable.get(task.id, False))


@router.patch("/api/tasks/{task_id}")
def update_task(task_id: str, request: Request, body: dict = Body(...)) -> dict:
    state = get_state(request)
    manifest = load_manifest(state)
    changes = {k: body[k] for k in _PATCHABLE if k in body}
    # Core update_task only knows Phase-1 fields until Milestone 2.5 lands;
    # forward assignee/priority/due once supported, ignore otherwise.
    changes = {
        k: v for k, v in changes.items()
        if k in ("title", "status", "device", "tags", "file")
    }
    try:
        task = manifest.update_task(task_id, **changes)
    except ManifestValidationError as exc:
        msg = str(exc)
        status = 404 if msg.startswith("no such task") else 422
        raise HTTPException(status_code=status, detail=msg) from exc
    persist(state, manifest)
    data = manifest.to_data()
    runnable = state.runnable_map(data, state.matched_alias(data, state.resolve_profile()[0]))
    return state.task_payload(task, runnable.get(task.id, False))


@router.delete("/api/tasks/{task_id}")
def delete_task(task_id: str, request: Request) -> dict:
    state = get_state(request)
    manifest = load_manifest(state)
    try:
        task = manifest.delete_task(task_id)
    except ManifestValidationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    persist(state, manifest)
    return {"deleted": task.id}
