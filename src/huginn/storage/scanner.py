"""pathspec .gitignore-aware incremental repository scanner (NFR-1).

Loads .gitignore once, prunes .git/ and __tasks__/ before descending, then
diffs (size, mtime_ns) against the SQLite files table in one transaction.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pathspec

ALWAYS_SKIP = {".git", "__tasks__"}


@dataclass(frozen=True)
class ScanStats:
    total: int = 0
    added: int = 0
    updated: int = 0
    deleted: int = 0
    unchanged: int = 0


def load_ignore_spec(root: Path) -> pathspec.PathSpec | None:
    gitignore = Path(root) / ".gitignore"
    if not gitignore.is_file():
        return None
    lines = gitignore.read_text(encoding="utf-8", errors="replace").splitlines()
    import pathspec  # lazy: keeps CLI cold-start light (NFR-1)

    try:
        return pathspec.PathSpec.from_lines("gitignore", lines)
    except (ValueError, KeyError):  # older pathspec without gitignore factory
        return pathspec.PathSpec.from_lines("gitwildmatch", lines)


def _is_ignored(spec: pathspec.PathSpec | None, rel_posix: str, is_dir: bool) -> bool:
    if spec is None:
        return False
    return spec.match_file(rel_posix + ("/" if is_dir else "")) or spec.match_file(rel_posix)


def _is_ignored_multi(
    specs: list[tuple[str, pathspec.PathSpec]], rel_posix: str, is_dir: bool
) -> bool:
    for base_prefix, spec in specs:
        sub_rel = rel_posix[len(base_prefix):] if base_prefix else rel_posix
        if _is_ignored(spec, sub_rel, is_dir):
            return True
    return False


def collect_entries(
    root: Path, spec: pathspec.PathSpec | None = None
) -> dict[str, tuple[int, int, bool]]:
    """Map rel-posix-path -> (size, mtime_ns, is_dir), pruning ignored dirs.

    Supports nested .gitignore files by stacking per-directory specs as we descend.
    """
    root = Path(root)
    root_spec = spec if spec is not None else load_ignore_spec(root)
    initial_specs: list[tuple[str, pathspec.PathSpec]] = (
        [("", root_spec)] if root_spec is not None else []
    )
    entries: dict[str, tuple[int, int, bool]] = {}
    stack: list[tuple[Path, str, list[tuple[str, pathspec.PathSpec]]]] = [
        (root, "", initial_specs)
    ]
    while stack:
        dir_path, prefix, active_specs = stack.pop()
        if prefix:
            nested = load_ignore_spec(dir_path)
            if nested is not None:
                active_specs = [*active_specs, (prefix, nested)]
        try:
            scandir = os.scandir(dir_path)
        except OSError:
            continue
        with scandir:
            for entry in scandir:
                rel = f"{prefix}{entry.name}"
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                    stat = entry.stat(follow_symlinks=False)
                except OSError:
                    # Transient Windows file locks (AV/indexer scanning a
                    # just-created file) can fail a stat mid-enumeration;
                    # one short retry rescues almost all of these.
                    try:
                        time.sleep(0.01)
                        is_dir = entry.is_dir(follow_symlinks=False)
                        stat = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                if entry.name in ALWAYS_SKIP and not prefix:
                    continue
                if _is_ignored_multi(active_specs, rel, is_dir):
                    continue
                if is_dir:
                    # Directory size/mtime are volatile (they settle
                    # asynchronously on Windows, change whenever children
                    # change everywhere) and carry no change signal beyond
                    # the entries themselves - normalize to a constant so
                    # incremental scans stay stable.
                    entries[rel] = (0, 0, True)
                else:
                    entries[rel] = (stat.st_size, stat.st_mtime_ns, is_dir)
                if is_dir:
                    stack.append((Path(entry.path), f"{rel}/", active_specs))
    return entries


def scan_repo(
    root: Path,
    conn: sqlite3.Connection,
    *,
    notes: set[str] | frozenset[str] | None = None,
    task_counts: dict[str, int] | None = None,
) -> ScanStats:
    """Incrementally sync the files table with the working tree."""
    root = Path(root)
    current = collect_entries(root)
    existing = {
        row[0]: row
        for row in conn.execute(
            "SELECT path, size, mtime_ns, is_dir, has_note, task_count FROM files"
        )
    }
    upserts: list[tuple] = []
    added = updated = unchanged = 0
    for rel, (size, mtime_ns, is_dir) in current.items():
        old = existing.get(rel)
        if notes is None:
            has_note = int(old[4]) if old else 0
        else:
            has_note = 1 if rel in notes else 0
        if task_counts is None:
            task_count = int(old[5]) if old else 0
        else:
            task_count = int(task_counts.get(rel, 0))
        is_dir_int = 1 if is_dir else 0
        if old is None:
            added += 1
        elif old[1] == size and old[2] == mtime_ns and old[3] == is_dir_int \
                and old[4] == has_note and old[5] == task_count:
            unchanged += 1
            continue
        else:
            updated += 1
        upserts.append((rel, size, mtime_ns, is_dir_int, None, has_note, task_count))
    stale = [p for p in existing if p not in current]
    with conn:
        conn.executemany(
            "INSERT INTO files(path, size, mtime_ns, is_dir, git_status, has_note, "
            "task_count) VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(path) DO UPDATE SET size=excluded.size, "
            "mtime_ns=excluded.mtime_ns, is_dir=excluded.is_dir, "
            "has_note=excluded.has_note, task_count=excluded.task_count",
            upserts,
        )
        if stale:
            conn.executemany("DELETE FROM files WHERE path = ?", [(p,) for p in stale])
    return ScanStats(
        total=len(current), added=added, updated=updated,
        deleted=len(stale), unchanged=unchanged,
    )


def refresh_index(paths, manifest_data, *, profile=None, matched_alias=None,
                  devices=None) -> ScanStats:
    """Rebuild tasks mirror + incremental file scan + meta in one pass.

    `paths` is a WorkspacePaths. Used by CLI mutations (init/add/...).
    """
    from huginn.core.predicates import runnable_here
    from huginn.storage import db

    conn = db.connect(paths.db_path)
    try:
        db.init_schema(conn)
        runnable: dict[str, bool] = {}
        if profile is not None:
            for task in manifest_data.tasks:
                runnable[task.id] = runnable_here(
                    task.device, profile, matched_alias=matched_alias, devices=devices
                )
        db.rebuild_tasks_index(conn, manifest_data.tasks, runnable)
        counts: dict[str, int] = {}
        for task in manifest_data.tasks:
            if task.file:
                counts[task.file] = counts.get(task.file, 0) + 1
        stats = scan_repo(
            paths.repo_root, conn,
            notes=set(manifest_data.file_notes), task_counts=counts,
        )
        mtime, digest = db.manifest_fingerprint(paths.manifest_path)
        with conn:
            db.set_meta(conn, "last_scan_ts", repr(time.time()))
            db.set_meta(conn, "manifest_mtime", repr(mtime))
            db.set_meta(conn, "manifest_hash", digest)
            db.set_meta(conn, "project_name", manifest_data.project.name)
            db.set_meta(conn, "handoff_json", _handoff_json(manifest_data))
        return stats
    finally:
        conn.close()


def _handoff_json(manifest_data) -> str:
    handoff = manifest_data.handoff
    if handoff is None:
        return ""
    payload: dict[str, object] = {
        "source_device": handoff.source_device,
        "target_device": handoff.target_device,
        "branch": handoff.branch,
        "summary": handoff.summary,
    }
    if handoff.wip_ref:
        payload["wip_ref"] = handoff.wip_ref
    return json.dumps(payload)


def refresh_tasks_only(paths, manifest_data, *, profile=None, matched_alias=None,
                       devices=None) -> None:
    """Fast post-mutation refresh: tasks mirror + badges for touched files.

    Skips the full working-tree scan (init/doctor --fix do that). Falls
    back to refresh_index when no index DB exists yet.
    """
    from huginn.core.predicates import runnable_here
    from huginn.storage import db

    if not paths.db_path.is_file():
        refresh_index(paths, manifest_data, profile=profile,
                      matched_alias=matched_alias, devices=devices)
        return
    conn = db.connect(paths.db_path)
    try:
        db.init_schema(conn)
        runnable: dict[str, bool] = {}
        if profile is not None:
            for task in manifest_data.tasks:
                runnable[task.id] = runnable_here(
                    task.device, profile, matched_alias=matched_alias, devices=devices
                )
        db.rebuild_tasks_index(conn, manifest_data.tasks, runnable)
        counts: dict[str, int] = {}
        for task in manifest_data.tasks:
            if task.file:
                counts[task.file] = counts.get(task.file, 0) + 1
        touched = set(manifest_data.file_notes) | set(counts)
        with conn:
            # Reset every badge first: a cleared note / moved task makes its
            # path disappear from `touched`, and updating only touched paths
            # would leave has_note/task_count stale until the next full scan.
            conn.execute("UPDATE files SET has_note = 0, task_count = 0")
            conn.executemany(
                "UPDATE files SET has_note = ?, task_count = ? WHERE path = ?",
                [
                    (1 if p in manifest_data.file_notes else 0, counts.get(p, 0), p)
                    for p in touched
                ],
            )
            mtime, digest = db.manifest_fingerprint(paths.manifest_path)
            db.set_meta(conn, "manifest_mtime", repr(mtime))
            db.set_meta(conn, "manifest_hash", digest)
            db.set_meta(conn, "project_name", manifest_data.project.name)
            db.set_meta(conn, "handoff_json", _handoff_json(manifest_data))
    finally:
        conn.close()
