"""Shared route helpers: manifest load/persist with HTTP error mapping."""

from __future__ import annotations

from fastapi import HTTPException, Request

from huginn.core.conflicts import ManifestConflictError
from huginn.core.manifest import Manifest, ManifestValidationError
from huginn.server.state import HuginnState
from huginn.storage.scanner import refresh_tasks_only


def get_state(request: Request) -> HuginnState:
    return request.app.state.huginn  # type: ignore[return-value]


def load_manifest(state: HuginnState) -> Manifest:
    if not state.paths.manifest_path.is_file():
        raise HTTPException(status_code=404, detail="not initialized - POST /api/init first")
    try:
        return Manifest.load(state.paths.manifest_path)
    except ManifestConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ManifestValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def persist(state: HuginnState, manifest: Manifest) -> None:
    try:
        path = manifest.save()
    except ManifestValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    state.record_write(path.read_bytes())
    data = manifest.to_data()
    profile, alias = state.resolve_profile()
    resolved = state.matched_alias(data, profile)
    try:
        refresh_tasks_only(
            state.paths, data, profile=profile,
            matched_alias=resolved, devices=data.devices,
        )
    except Exception:
        pass  # cache refresh must never fail the mutation itself


def validation_error(exc: ManifestValidationError) -> HTTPException:
    return HTTPException(status_code=422, detail=str(exc))
