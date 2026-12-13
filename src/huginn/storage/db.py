"""SQLite index cache (__tasks__/index.db) - schema, WAL, device cache.

Pragmas per PLAN §4.2: journal_mode=WAL, synchronous=NORMAL, foreign_keys=ON.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from collections.abc import Iterable, Mapping
from pathlib import Path

from huginn.core.models import Task
from huginn.hardware.probe import HardwareProfile

SCHEMA_VERSION = "1"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    size INTEGER,
    mtime_ns INTEGER,
    is_dir INTEGER,
    git_status TEXT,
    has_note INTEGER,
    task_count INTEGER
);
CREATE INDEX IF NOT EXISTS idx_files_badges ON files(has_note, task_count);
CREATE TABLE IF NOT EXISTS tasks_index (
    id TEXT PRIMARY KEY,
    title TEXT,
    status TEXT,
    device TEXT,
    file_path TEXT,
    tags_json TEXT,
    runnable_here INTEGER,
    updated_at TEXT,
    assignee TEXT,
    priority TEXT,
    due TEXT
);
CREATE TABLE IF NOT EXISTS device_cache (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    hostname TEXT,
    os TEXT,
    arch TEXT,
    ram_gb REAL,
    gpu_vendor TEXT,
    gpu_model TEXT,
    vram_gb REAL,
    gpu_count INTEGER DEFAULT 0,
    is_headless INTEGER,
    matched_alias TEXT,
    probed_at REAL
);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    # Migration: Phase-1 databases lack tasks_index.updated_at (Milestone 4.1
    # elapsed-time hints read it on the status fast path).
    columns = {
        row[1] for row in conn.execute("PRAGMA table_info(tasks_index)").fetchall()
    }
    if columns:
        for col in ("updated_at", "assignee", "priority", "due"):
            if col not in columns:
                conn.execute(f"ALTER TABLE tasks_index ADD COLUMN {col} TEXT")
    dev_cols = {
        row[1] for row in conn.execute("PRAGMA table_info(device_cache)").fetchall()
    }
    if dev_cols and "gpu_count" not in dev_cols:
        conn.execute("ALTER TABLE device_cache ADD COLUMN gpu_count INTEGER DEFAULT 0")
    conn.execute(
        "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (SCHEMA_VERSION,),
    )
    conn.commit()


def integrity_ok(conn: sqlite3.Connection) -> bool:
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
    except sqlite3.Error:
        return False
    return row is not None and row[0] == "ok"


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def manifest_fingerprint(manifest_path: Path) -> tuple[float, str]:
    """(mtime, sha256 hex) of the manifest, or (0.0, "") when absent."""
    try:
        data = Path(manifest_path).read_bytes()
        return Path(manifest_path).stat().st_mtime, hashlib.sha256(data).hexdigest()
    except OSError:
        return 0.0, ""


# -- device cache -----------------------------------------------------------
def save_device_cache(
    conn: sqlite3.Connection, profile: HardwareProfile, matched_alias: str | None
) -> None:
    conn.execute(
        "INSERT INTO device_cache(id, hostname, os, arch, ram_gb, gpu_vendor, "
        "gpu_model, vram_gb, gpu_count, is_headless, matched_alias, probed_at) "
        "VALUES(1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET hostname=excluded.hostname, os=excluded.os, "
        "arch=excluded.arch, ram_gb=excluded.ram_gb, gpu_vendor=excluded.gpu_vendor, "
        "gpu_model=excluded.gpu_model, vram_gb=excluded.vram_gb, "
        "gpu_count=excluded.gpu_count, is_headless=excluded.is_headless, "
        "matched_alias=excluded.matched_alias, probed_at=excluded.probed_at",
        (
            profile.hostname, profile.os, profile.arch, profile.ram_gb,
            profile.gpu_vendor, profile.gpu_model, profile.vram_gb,
            profile.gpu_count, 1 if profile.is_headless else 0, matched_alias, time.time(),
        ),
    )
    conn.commit()


def load_device_cache(
    conn: sqlite3.Connection,
) -> tuple[HardwareProfile, str | None, float] | None:
    import os

    from huginn.hardware.probe import detect_ssh

    row = conn.execute("SELECT * FROM device_cache WHERE id = 1").fetchone()
    if row is None:
        return None
    keys = row.keys()
    gpu_count = int(row["gpu_count"] or 0) if "gpu_count" in keys else 0
    profile = HardwareProfile(
        hostname=row["hostname"] or "",
        os=row["os"] or "",
        arch=row["arch"] or "",
        ram_gb=float(row["ram_gb"] or 0.0),
        gpu_vendor=row["gpu_vendor"],
        gpu_model=row["gpu_model"] or "",
        vram_gb=float(row["vram_gb"] or 0.0),
        gpu_count=gpu_count,
        is_headless=bool(row["is_headless"]),
        is_ssh=detect_ssh(os.environ),
    )
    return profile, row["matched_alias"], float(row["probed_at"] or 0.0)


# -- tasks mirror -------------------------------------------------------------
def rebuild_tasks_index(
    conn: sqlite3.Connection,
    tasks: Iterable[Task],
    runnable: Mapping[str, bool] | None = None,
) -> None:
    runnable = runnable or {}
    rows = [
        (
            t.id, t.title, t.status, t.device, t.file,
            json.dumps(list(t.tags)), 1 if runnable.get(t.id, False) else 0,
            t.updated_at.isoformat() if t.updated_at else None,
            t.assignee, t.priority, t.due.isoformat() if t.due else None,
        )
        for t in tasks
    ]
    with conn:
        conn.execute("DELETE FROM tasks_index")
        conn.executemany(
            "INSERT INTO tasks_index(id, title, status, device, file_path, "
            "tags_json, runnable_here, updated_at, assignee, priority, due) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
