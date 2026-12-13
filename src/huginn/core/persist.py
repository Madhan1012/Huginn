"""Shared mutation persistence (Typer-free core of cli/commands/common).

Used by both the Typer commands and the fastmain fast paths, so the undo
journal, atomic save, and index refresh behave identically either way.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from huginn.core.config import WorkspacePaths
from huginn.core.models import ManifestData, Task
from huginn.hardware.matcher import match_device
from huginn.hardware.probe import HardwareProfile, probe_hardware
from huginn.storage import db as storage_db
from huginn.storage.scanner import refresh_index, refresh_tasks_only

if TYPE_CHECKING:
    from huginn.core.manifest import Manifest

TASK_TEMPLATES: dict[str, dict] = {
    "bug": {"tags": ["bug"], "priority": "high",
            "subtasks": ["reproduce", "fix", "test"]},
    "feature": {"tags": ["feature"], "priority": None,
                "subtasks": ["design", "implement", "test"]},
    "research": {"tags": ["research"], "priority": None,
                 "subtasks": ["gather sources", "summarize"]},
}


def task_dict(task: Task) -> dict:
    return {
        "id": task.id, "title": task.title, "status": task.status,
        "device": task.device, "tags": list(task.tags), "file": task.file,
        "assignee": task.assignee, "priority": task.priority,
        "due": str(task.due) if task.due else None,
        "recurrence": task.recurrence,
        "cmd": task.cmd,
        "subtasks": [{"title": s.title, "done": s.done} for s in task.subtasks],
    }


def cached_profile(paths: WorkspacePaths) -> tuple[HardwareProfile | None, str | None]:
    """(profile, matched_alias) from device_cache, else (None, None)."""
    if not paths.db_path.is_file():
        return None, None
    conn = storage_db.connect(paths.db_path)
    try:
        has_table = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='device_cache'"
        ).fetchone()
        loaded = storage_db.load_device_cache(conn) if has_table else None
    except Exception:
        return None, None
    finally:
        conn.close()
    if loaded is None:
        return None, None
    profile, alias, _probed_at = loaded
    return profile, alias


def resolve_profile_alias(
    paths: WorkspacePaths, data: ManifestData, device_override: str | None = None
) -> tuple[HardwareProfile, str | None]:
    profile, cached_alias = cached_profile(paths)
    if profile is None:
        profile = probe_hardware()
        cached_alias = None
    alias = device_override or match_device(profile, data.devices) or cached_alias
    return profile, alias


MAX_UNDO_DEPTH = 20


def undo_journal_path(paths: WorkspacePaths) -> Path:
    return paths.cache_dir / "undo-stack.json"


def _load_undo_stack(paths: WorkspacePaths) -> list[str]:
    stack_path = undo_journal_path(paths)
    if stack_path.is_file():
        try:
            raw = json.loads(stack_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                return [str(item) for item in raw]
            if isinstance(raw, dict) and "previous" in raw:
                return [str(raw["previous"])]
        except Exception:
            return []
    legacy = paths.cache_dir / "undo.json"
    if legacy.is_file():
        try:
            raw = json.loads(legacy.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and "previous" in raw:
                return [str(raw["previous"])]
        except Exception:
            return []
    return []


def write_undo_journal(paths: WorkspacePaths, manifest: Manifest) -> None:
    """Push the pre-mutation manifest text onto the bounded undo stack."""
    try:
        if not manifest.path.is_file():
            return
        previous = manifest.path.read_text(encoding="utf-8")
        if previous == manifest.render():
            return
        paths.cache_dir.mkdir(parents=True, exist_ok=True)
        stack = _load_undo_stack(paths)
        stack.append(previous)
        if len(stack) > MAX_UNDO_DEPTH:
            stack = stack[-MAX_UNDO_DEPTH:]
        undo_journal_path(paths).write_text(json.dumps(stack), encoding="utf-8")
    except Exception:
        pass  # journaling must never block the mutation itself


def apply_undo(paths: WorkspacePaths) -> bool:
    """Pop the latest journaled manifest snapshot atomically and refresh index."""
    stack = _load_undo_stack(paths)
    if not stack:
        return False
    previous = stack.pop()
    target = paths.manifest_path
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(previous)
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    journal = undo_journal_path(paths)
    if stack:
        journal.write_text(json.dumps(stack), encoding="utf-8")
    else:
        journal.unlink(missing_ok=True)
    (paths.cache_dir / "undo.json").unlink(missing_ok=True)
    try:
        from huginn.core.manifest import Manifest

        data = Manifest.load(paths.manifest_path).to_data()
        profile, matched_alias = cached_profile(paths)
        if matched_alias is None and profile is not None:
            matched_alias = match_device(profile, data.devices)
        if paths.db_path.is_file():
            refresh_tasks_only(
                paths, data, profile=profile,
                matched_alias=matched_alias, devices=data.devices,
            )
    except Exception:
        pass  # index refresh is best-effort; manifest restore already succeeded
    return True


def persist_manifest(
    paths: WorkspacePaths,
    manifest: Manifest,
    *,
    profile: HardwareProfile | None = None,
    matched_alias: str | None = None,
) -> ManifestData:
    """Journal + atomic save + index refresh (best-effort cache update)."""
    write_undo_journal(paths, manifest)
    manifest.save()
    data = manifest.to_data()
    if profile is None:
        profile, matched_alias = cached_profile(paths)
    if matched_alias is None and profile is not None:
        matched_alias = match_device(profile, data.devices)
    try:
        if paths.db_path.is_file():
            refresh_tasks_only(
                paths, data, profile=profile,
                matched_alias=matched_alias, devices=data.devices,
            )
        else:
            refresh_index(
                paths, data, profile=profile,
                matched_alias=matched_alias, devices=data.devices,
            )
    except Exception:
        pass  # index is a cache; manifest write already succeeded
    return data
