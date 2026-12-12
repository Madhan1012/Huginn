"""Shared CLI plumbing: state, paths, manifest load/save, profile cache."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

import typer

from huginn.core.config import WorkspacePaths
from huginn.core.conflicts import ManifestConflictError
from huginn.core.models import ManifestData, Task
from huginn.hardware.matcher import match_device
from huginn.hardware.probe import HardwareProfile, probe_hardware
from huginn.storage import db as storage_db
from huginn.storage.scanner import refresh_index, refresh_tasks_only

if TYPE_CHECKING:
    from huginn.core.manifest import Manifest


@dataclass
class CliState:
    repo: Path | None = None
    device: str | None = None
    json: bool = False


def state_from_ctx(ctx: typer.Context) -> CliState:
    obj = ctx.find_obj(type(CliState)) if hasattr(ctx, "find_obj") else None
    if obj is None and isinstance(ctx.obj, CliState):
        obj = ctx.obj
    return obj or CliState()


def resolve_paths(state: CliState, storage_mode: str | None = None) -> WorkspacePaths:
    return WorkspacePaths.discover(explicit=state.repo, storage_mode=storage_mode)


def fail(message: str) -> None:
    typer.echo(f"error: {message}", err=True)
    raise typer.Exit(code=1)


def load_manifest(paths: WorkspacePaths):
    from huginn.core.manifest import Manifest, ManifestValidationError

    if not paths.manifest_path.is_file():
        fail(
            f"no .tasks manifest at {paths.manifest_path} - run `huginn init` first"
        )
    try:
        return Manifest.load(paths.manifest_path)
    except ManifestConflictError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except ManifestValidationError as exc:
        fail(str(exc))
        raise  # unreachable; fail() raises


def cached_profile(
    paths: WorkspacePaths,
) -> tuple[HardwareProfile | None, str | None]:
    """(profile, matched_alias) from device_cache, else (None, None). No probing."""
    if not paths.db_path.is_file():
        return None, None
    conn = storage_db.connect(paths.db_path)
    try:
        # Read-only fast path: never run schema DDL/writes on hot commands.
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


def current_profile(
    paths: WorkspacePaths, state: CliState, data: ManifestData
) -> tuple[HardwareProfile, str | None]:
    profile, cached_alias = cached_profile(paths)
    if profile is None:
        profile = probe_hardware()
        cached_alias = None
    alias = state.device or match_device(profile, data.devices) or cached_alias
    return profile, alias


def _write_undo_journal(paths: WorkspacePaths, manifest: Manifest) -> None:
    """Snapshot the pre-mutation manifest text for `huginn undo`."""
    try:
        if not manifest.path.is_file():
            return
        previous = manifest.path.read_text(encoding="utf-8")
        if previous == manifest.render():
            return
        paths.cache_dir.mkdir(parents=True, exist_ok=True)
        (paths.cache_dir / "undo.json").write_text(
            json.dumps({"previous": previous}), encoding="utf-8"
        )
    except Exception:
        pass  # journaling must never block the mutation itself


def undo_journal_path(paths: WorkspacePaths) -> Path:
    return paths.cache_dir / "undo.json"


def apply_undo(paths: WorkspacePaths) -> bool:
    """Restore the journaled manifest text atomically. False if none."""
    journal = undo_journal_path(paths)
    if not journal.is_file():
        return False
    previous = str(json.loads(journal.read_text(encoding="utf-8"))["previous"])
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
    journal.unlink(missing_ok=True)
    return True


def sort_tasks(tasks: list[Task]) -> list[Task]:
    """Priority (high first), then due (earliest first), then numeric ID."""
    rank = {"high": 0, "normal": 1, "low": 2, None: 3}

    def key(t: Task):
        from huginn.core.ids import numeric_suffix

        return (
            rank.get(t.priority, 3),
            t.due is None,
            t.due or date.max,
            numeric_suffix(t.id) or 0,
        )

    return sorted(tasks, key=key)


def filter_tasks(
    tasks: list[Task],
    *,
    alias: str | None = None,
    mine: bool = False,
    unassigned: bool = False,
    overdue: bool = False,
) -> list[Task]:
    today = date.today()
    out = []
    for t in tasks:
        if mine and not (alias and t.assignee == alias):
            continue
        if unassigned and t.assignee:
            continue
        if overdue and not (t.due and t.due < today and t.status != "done"):
            continue
        out.append(t)
    return out


def persist(
    paths: WorkspacePaths,
    manifest: Manifest,
    state: CliState,
    *,
    profile: HardwareProfile | None = None,
    matched_alias: str | None = None,
) -> ManifestData:
    _write_undo_journal(paths, manifest)
    manifest.save()
    data = manifest.to_data()
    if profile is None:
        profile, matched_alias = cached_profile(paths)
    devices = data.devices
    if matched_alias is None and profile is not None:
        matched_alias = match_device(profile, devices) or state.device
    try:
        if paths.db_path.is_file():
            refresh_tasks_only(
                paths, data, profile=profile,
                matched_alias=matched_alias, devices=devices,
            )
        else:
            refresh_index(
                paths, data, profile=profile,
                matched_alias=matched_alias, devices=devices,
            )
    except Exception:
        pass  # index is a cache; manifest write already succeeded
    return data


@dataclass
class FastView:
    project_name: str
    profile: HardwareProfile
    alias: str | None
    tasks: list[Task]
    runnable: dict[str, bool]
    handoff: dict | None


def load_fast_view(paths: WorkspacePaths, state: CliState) -> FastView | None:
    """Warm-cache status view from SQLite (§4.2) without reparsing TOML.

    Returns None when the cache is missing, stale (manifest fingerprint
    mismatch), or a --device override invalidates stored runnable flags.
    """
    if not paths.db_path.is_file() or not paths.manifest_path.is_file():
        return None
    _mtime, digest = storage_db.manifest_fingerprint(paths.manifest_path)
    if not digest:
        return None
    conn = storage_db.connect(paths.db_path)
    try:
        has_meta = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='meta'"
        ).fetchone()
        if not has_meta:
            return None
        if storage_db.get_meta(conn, "manifest_hash") != digest:
            return None
        loaded = storage_db.load_device_cache(conn)
        if loaded is None:
            return None
        profile, alias, _probed_at = loaded
        if state.device and state.device != alias:
            # Stored runnable_here flags were computed for the cached alias
            # (possibly None); an explicit override must re-evaluate.
            return None
        rows = conn.execute(
            "SELECT id, title, status, device, file_path, tags_json, runnable_here, "
            "updated_at FROM tasks_index ORDER BY CAST(substr(id, 5) AS INTEGER), id"
        ).fetchall()
        project_name = storage_db.get_meta(conn, "project_name") or paths.repo_root.name
        handoff_raw = storage_db.get_meta(conn, "handoff_json") or ""
    except Exception:
        return None
    finally:
        conn.close()
    tasks: list[Task] = []
    runnable: dict[str, bool] = {}
    for row in rows:
        tags = json.loads(row["tags_json"] or "[]")
        updated_at = None
        if row["updated_at"]:
            from datetime import datetime

            try:
                updated_at = datetime.fromisoformat(row["updated_at"])
            except ValueError:
                updated_at = None
        tasks.append(Task(
            id=row["id"], title=row["title"], status=row["status"],
            device=row["device"], tags=[str(t) for t in tags], file=row["file_path"],
            updated_at=updated_at,
        ))
        runnable[row["id"]] = bool(row["runnable_here"])
    handoff = json.loads(handoff_raw) if handoff_raw else None
    return FastView(
        project_name=project_name, profile=profile, alias=alias,
        tasks=tasks, runnable=runnable, handoff=handoff,
    )


def emit(state: CliState, payload: dict, text: str) -> None:
    if state.json:
        typer.echo(json.dumps(payload, indent=2, default=str))
    else:
        typer.echo(text)
