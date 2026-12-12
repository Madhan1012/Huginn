"""Shared server state: workspace paths, write-loop guard, profile cache."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field

from huginn.core.config import WorkspacePaths
from huginn.core.predicates import runnable_here
from huginn.hardware.matcher import match_device
from huginn.hardware.probe import HardwareProfile, probe_hardware
from huginn.storage import db as storage_db


@dataclass
class HuginnState:
    paths: WorkspacePaths
    last_write_hash: str = ""
    last_write_ts: float = 0.0
    broadcaster: object = None  # set by watcher/SSE wiring (Milestone 2.2)
    _profile_cache: tuple[HardwareProfile, str | None] | None = field(
        default=None, repr=False
    )

    def record_write(self, content: bytes) -> None:
        self.last_write_hash = hashlib.sha256(content).hexdigest()
        self.last_write_ts = time.time()

    def is_self_write(self, content: bytes) -> bool:
        """True when content matches our last write within the 500ms window."""
        if not self.last_write_hash:
            return False
        if time.time() - self.last_write_ts > 0.5:
            return False
        return hashlib.sha256(content).hexdigest() == self.last_write_hash

    def resolve_profile(self) -> tuple[HardwareProfile, str | None]:
        if self._profile_cache is not None:
            return self._profile_cache
        profile: HardwareProfile | None = None
        alias: str | None = None
        if self.paths.db_path.is_file():
            conn = storage_db.connect(self.paths.db_path)
            try:
                has = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name='device_cache'"
                ).fetchone()
                if has:
                    loaded = storage_db.load_device_cache(conn)
                    if loaded:
                        profile, alias, _ = loaded
            except Exception:
                profile = None
            finally:
                conn.close()
        if profile is None:
            profile = probe_hardware()
        self._profile_cache = (profile, alias)
        return self._profile_cache

    def runnable_map(self, data, alias: str | None) -> dict[str, bool]:
        profile, _ = self.resolve_profile()
        resolved = alias if alias is not None else self.matched_alias(data, profile)
        return {
            t.id: runnable_here(
                t.device, profile, matched_alias=resolved, devices=data.devices
            )
            for t in data.tasks
        }

    def matched_alias(self, data, profile: HardwareProfile) -> str | None:
        _p, cached = self.resolve_profile()
        return match_device(profile, data.devices) or cached

    def task_payload(self, task, runnable: bool) -> dict:
        return {
            "id": task.id,
            "title": task.title,
            "status": task.status,
            "device": task.device,
            "tags": list(task.tags),
            "file": task.file,
            "assignee": getattr(task, "assignee", None),
            "priority": getattr(task, "priority", None),
            "due": str(task.due) if getattr(task, "due", None) else None,
            "runnable_here": runnable,
        }
