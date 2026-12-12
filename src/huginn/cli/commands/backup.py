"""huginn backup / restore (Milestone 4.2 local snapshots)."""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import typer

from huginn.cli.commands.common import (
    current_profile,
    emit,
    fail,
    load_manifest,
    resolve_paths,
    state_from_ctx,
)
from huginn.storage.scanner import refresh_index


def _backups_dir(paths: Path) -> Path:
    return paths / "backups"


def _snapshot_copy(paths, dest: Path) -> dict:
    dest.mkdir(parents=True, exist_ok=True)
    manifest = paths.manifest_path
    digest = ""
    if manifest.is_file():
        data = manifest.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        (dest / ".tasks").write_bytes(data)
    if paths.assets_dir.is_dir():
        target = dest / ".tasks.assets"
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(paths.assets_dir, target)
    meta = {
        "created_at": datetime.now(UTC).isoformat(),
        "manifest_sha256": digest,
        "storage_mode": paths.storage_mode,
    }
    (dest / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def backup_command(ctx: typer.Context) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    load_manifest(paths)  # clean error when uninitialized
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    dest = _backups_dir(paths.cache_dir) / stamp
    suffix = 1
    while dest.exists():
        suffix += 1
        dest = _backups_dir(paths.cache_dir) / f"{stamp}-{suffix}"
    meta = _snapshot_copy(paths, dest)
    emit(
        state,
        {"snapshot": dest.name, "path": str(dest), **meta},
        f"backup created: {dest}",
    )


def restore_command(
    ctx: typer.Context,
    snapshot: str = typer.Argument("latest", help="Snapshot name or 'latest'."),
) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    backups = _backups_dir(paths.cache_dir)
    if snapshot == "latest":
        candidates = sorted(p for p in backups.glob("*") if p.is_dir()) if backups.is_dir() else []
        if not candidates:
            fail("no backups found - run `huginn backup` first")
        dest = candidates[-1]
    else:
        dest = backups / snapshot
        if not dest.is_dir():
            fail(f"no such backup: {snapshot}")
    saved_manifest = dest / ".tasks"
    if not saved_manifest.is_file():
        fail(f"backup {dest.name} has no .tasks snapshot")
    saved_assets = dest / ".tasks.assets"
    paths.assets_dir.mkdir(parents=True, exist_ok=True)
    if saved_assets.is_dir():
        shutil.rmtree(paths.assets_dir)
        shutil.copytree(saved_assets, paths.assets_dir)
    paths.manifest_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(saved_manifest, paths.manifest_path)
    manifest = load_manifest(paths)
    data = manifest.to_data()
    profile, alias = current_profile(paths, state, data)
    refresh_index(paths, data, profile=profile, matched_alias=alias, devices=data.devices)
    emit(
        state,
        {"restored": dest.name, "tasks": len(data.tasks)},
        f"restored {dest.name} ({len(data.tasks)} task(s))",
    )
