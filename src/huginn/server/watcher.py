"""watchfiles monitor with 150ms debounce + self-write suppression (FR-7).

External edits to the manifest or working tree re-index and broadcast
SSE events. Writes performed by the API itself are suppressed when the
file content hash matches the recorded self-write within 500ms, which
is the loop guard tested in tests/server/test_watcher.py.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from pathlib import Path

from huginn.core.config import WorkspacePaths
from huginn.server.sse import SSEBroadcaster
from huginn.server.state import HuginnState

DEBOUNCE_S = 0.15


def classify_changes(changed: set[Path], paths: WorkspacePaths) -> list[str]:
    """Map changed paths to SSE event names (order-stable, de-duplicated)."""
    kinds: set[str] = set()
    manifest = paths.manifest_path.resolve()
    for path in changed:
        resolved = Path(path).resolve()
        if resolved == manifest:
            kinds.add("manifest_updated")
        elif resolved.name == "HEAD" and resolved.parent.name == ".git":
            kinds.add("git_updated")
        else:
            kinds.add("files_updated")
    order = ("manifest_updated", "git_updated", "files_updated")
    return [e for e in order if e in kinds]


def should_suppress(state: HuginnState, content: bytes, *, now: float | None = None) -> bool:
    ts = time.time() if now is None else now
    if not state.last_write_hash or ts - state.last_write_ts > 0.5:
        return False
    return hashlib.sha256(content).hexdigest() == state.last_write_hash


def _watch_filter(paths: WorkspacePaths):
    manifest = paths.manifest_path.resolve()
    repo = paths.repo_root.resolve()

    def _filter(change, path: str) -> bool:
        resolved = Path(path).resolve()
        try:
            rel = resolved.relative_to(repo)
        except ValueError:
            return change.name != "deleted"
        parts = rel.parts
        if parts and parts[0] == ".git":
            return rel.as_posix() == ".git/HEAD"
        if parts and parts[0] == "__tasks__":
            return resolved == manifest  # shadow manifest only
        return True

    return _filter


def refresh_after_external_change(state: HuginnState) -> str | None:
    """Re-index after an external edit. Returns an error string or None."""
    from huginn.core.manifest import Manifest
    from huginn.storage.scanner import refresh_index

    paths = state.paths
    if not paths.manifest_path.is_file():
        return "manifest missing"
    try:
        data = Manifest.load(paths.manifest_path).to_data()
    except Exception as exc:  # conflict markers / invalid TOML: surface, don't crash
        return str(exc)
    profile, _ = state.resolve_profile()
    alias = state.matched_alias(data, profile)
    state._profile_cache = None  # devices may have changed in the manifest
    refresh_index(paths, data, profile=profile, matched_alias=alias, devices=data.devices)
    return None


async def run_watcher(state: HuginnState, broadcaster: SSEBroadcaster) -> None:
    from watchfiles import awatch

    paths = state.paths
    watch_filter = _watch_filter(paths)
    async for changes in awatch(
        str(paths.repo_root),
        watch_filter=watch_filter,
        recursive=True,
        debounce=int(DEBOUNCE_S * 1000),
    ):
        changed = {Path(p) for _kind, p in changes}
        manifest_path = paths.manifest_path
        events = classify_changes(changed, paths)
        if "manifest_updated" in events and manifest_path.is_file():
            content = manifest_path.read_bytes()
            if should_suppress(state, content):
                continue
            error = await asyncio.to_thread(refresh_after_external_change, state)
            payload: dict = {"error": error} if error else {}
            broadcaster.publish("manifest_updated", payload)
            events = [e for e in events if e != "manifest_updated"]
        for event in events:
            broadcaster.publish(event, {})
