"""Warm-cache status view + task sorting/filtering (no Typer imports).

Moved out of cli/commands/common.py so the Phase 5.2 fast entry point
(huginn/cli/fastmain.py) can serve `status` without importing Typer.
cli/commands/common re-exports these names for existing callers.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime

from huginn.core.config import WorkspacePaths
from huginn.core.models import Task
from huginn.hardware.probe import HardwareProfile
from huginn.storage import db as storage_db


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


@dataclass
class FastView:
    project_name: str
    profile: HardwareProfile
    alias: str | None
    tasks: list[Task]
    runnable: dict[str, bool]
    handoff: dict | None


def load_fast_view(
    paths: WorkspacePaths, device_override: str | None = None
) -> FastView | None:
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
        if device_override and device_override != alias:
            # Stored runnable_here flags were computed for the cached alias
            # (possibly None); an explicit override must re-evaluate.
            return None
        rows = conn.execute(
            "SELECT id, title, status, device, file_path, tags_json, runnable_here, "
            "updated_at, assignee, priority, due "
            "FROM tasks_index ORDER BY CAST(substr(id, 5) AS INTEGER), id"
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
            try:
                updated_at = datetime.fromisoformat(row["updated_at"])
            except ValueError:
                updated_at = None
        tasks.append(Task(
            id=row["id"], title=row["title"], status=row["status"],
            device=row["device"], tags=[str(t) for t in tags], file=row["file_path"],
            assignee=row["assignee"], priority=row["priority"], due=row["due"],
            updated_at=updated_at,
        ))
        runnable[row["id"]] = bool(row["runnable_here"])
    handoff = json.loads(handoff_raw) if handoff_raw else None
    return FastView(
        project_name=project_name, profile=profile, alias=alias,
        tasks=tasks, runnable=runnable, handoff=handoff,
    )
