"""GET /api/state and POST /api/init (onboarding wizard backend)."""

from __future__ import annotations

from fastapi import APIRouter, Body, Request

from huginn.core.config import WorkspacePaths
from huginn.core.manifest import Manifest, ManifestValidationError
from huginn.git.repo import current_branch, dirty_files
from huginn.hardware.matcher import default_capabilities, match_device, slugify_hostname
from huginn.hardware.probe import probe_hardware
from huginn.server.routes.common import get_state, load_manifest, validation_error
from huginn.storage import db as storage_db
from huginn.storage.exclude import ensure_excluded
from huginn.storage.scanner import collect_entries, refresh_index

router = APIRouter(tags=["state"])


def build_state(state) -> dict:
    paths = state.paths
    if not paths.manifest_path.is_file():
        profile, _ = state.resolve_profile()
        return {
            "initialized": False,
            "project": None,
            "storage_mode": paths.storage_mode,
            "branch": current_branch(paths.repo_root),
            "profile": _profile_dict(profile, None),
            "handoff": None,
            "devices": {},
            "tasks": [],
            "files": [],
            "scratchpads": {},
            "doc": "",
        }
    manifest = load_manifest(state)
    data = manifest.to_data()
    profile, _cached = state.resolve_profile()
    alias = state.matched_alias(data, profile)
    runnable = state.runnable_map(data, alias)
    dirty = set(dirty_files(paths.repo_root))
    return {
        "initialized": True,
        "project": {
            "name": data.project.name,
            "version": data.project.version,
            "storage_mode": data.project.storage_mode,
        },
        "storage_mode": paths.storage_mode,
        "branch": current_branch(paths.repo_root),
        "profile": _profile_dict(profile, alias),
        "handoff": _handoff_dict(data.handoff),
        "devices": {
            name: {
                "hostname": d.hostname, "os": d.os,
                "capabilities": list(d.capabilities),
            }
            for name, d in data.devices.items()
        },
        "tasks": [state.task_payload(t, runnable.get(t.id, False)) for t in data.tasks],
        "files": _file_rows(state, dirty, data),
        "scratchpads": dict(data.scratchpads),
        "doc": data.doc,
    }


def _profile_dict(profile, alias) -> dict:
    return {
        "hostname": profile.hostname, "os": profile.os, "arch": profile.arch,
        "ram_gb": profile.ram_gb, "gpu_vendor": profile.gpu_vendor,
        "gpu_model": profile.gpu_model, "vram_gb": profile.vram_gb,
        "is_headless": profile.is_headless, "is_ssh": profile.is_ssh,
        "matched_alias": alias,
        "summary": profile.summary(),
    }


def _handoff_dict(handoff) -> dict | None:
    if handoff is None:
        return None
    return {
        "source_device": handoff.source_device,
        "target_device": handoff.target_device,
        "branch": handoff.branch,
        "summary": handoff.summary,
        "dirty_files": list(handoff.dirty_files),
    }


def _file_rows(state, dirty: set[str], data) -> list[dict]:
    counts: dict[str, int] = {}
    for t in data.tasks:
        if t.file:
            counts[t.file] = counts.get(t.file, 0) + 1
    rows = []
    for path, (_size, _mtime, is_dir) in sorted(collect_entries(state.paths.repo_root).items()):
        rows.append({
            "path": path,
            "is_dir": is_dir,
            "git_status": "dirty" if path in dirty else "clean",
            "has_note": path in data.file_notes,
            "task_count": counts.get(path, 0),
        })
    return rows


@router.get("/api/state")
def get_workspace_state(request: Request) -> dict:
    return build_state(get_state(request))


@router.post("/api/init")
def post_init(request: Request, body: dict = Body(default_factory=dict)) -> dict:
    state = get_state(request)
    paths = state.paths
    paths.ensure_dirs()
    profile = probe_hardware()
    state._profile_cache = (profile, None)

    mode = str(body.get("storage_mode") or paths.storage_mode)
    if mode != paths.storage_mode:
        target = WorkspacePaths.for_root(paths.repo_root, mode)
        if target.manifest_path.is_file() or not paths.manifest_path.is_file():
            # Rebind this session to the requested storage mode (existing
            # manifest there, or fresh init with nothing at either path).
            state.paths = target
            paths = target
            paths.ensure_dirs()

    if paths.manifest_path.is_file():
        manifest = load_manifest(state)
        data = manifest.to_data()
        alias = body.get("device") or match_device(profile, data.devices) \
            or slugify_hostname(profile.hostname)
        if body.get("name"):
            try:
                manifest.set_project_name(str(body["name"]))
            except ManifestValidationError as exc:
                raise validation_error(exc) from exc
        if alias not in data.devices:
            manifest.upsert_device(
                str(alias), hostname=profile.hostname, os_name=profile.os,
                capabilities=list(body.get("capabilities") or default_capabilities(profile)),
            )
    else:
        alias = str(body.get("device") or slugify_hostname(profile.hostname))
        manifest = Manifest.create(
            paths.manifest_path,
            name=str(body.get("name") or paths.repo_root.name),
            storage_mode=paths.storage_mode,
            device_alias=alias,
            hostname=profile.hostname,
            os_name=profile.os,
            capabilities=list(body.get("capabilities") or default_capabilities(profile)),
        )

    manifest.save()
    state.record_write(paths.manifest_path.read_bytes())
    ensure_excluded(paths.repo_root)
    data = manifest.to_data()
    refresh_index(paths, data, profile=profile, matched_alias=str(alias), devices=data.devices)
    conn = storage_db.connect(paths.db_path)
    try:
        storage_db.init_schema(conn)
        storage_db.save_device_cache(conn, profile, str(alias))
    finally:
        conn.close()
    state._profile_cache = (profile, str(alias))
    return build_state(state)
