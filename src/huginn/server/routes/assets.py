"""Clipboard image upload + safe serving from .tasks.assets/."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from huginn.server.routes.common import get_state
from huginn.storage.assets import safe_asset_path, save_asset

router = APIRouter(tags=["assets"])


@router.post("/api/assets", status_code=201)
async def upload_asset(request: Request, file: UploadFile = File(...)) -> dict:
    state = get_state(request)
    content = await file.read()
    ext = Path(file.filename or "image.png").suffix.lstrip(".") or "png"
    saved = save_asset(state.paths.assets_dir, content, ext)
    return {
        "filename": saved.name,
        "url": f"/api/assets/{saved.name}",
        "markdown": f"![{saved.stem}](.tasks.assets/{saved.name})",
    }


@router.get("/api/assets/{filename}")
def get_asset(filename: str, request: Request):
    state = get_state(request)
    try:
        target = safe_asset_path(state.paths.assets_dir, filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not target.is_file():
        raise HTTPException(status_code=404, detail="asset not found")
    return FileResponse(target)
