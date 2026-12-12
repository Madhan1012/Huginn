import asyncio
import time

from fastapi.testclient import TestClient

from huginn.core.config import WorkspacePaths
from huginn.server.app import create_app
from huginn.server.sse import SSEBroadcaster, format_sse
from huginn.server.state import HuginnState
from huginn.server.watcher import classify_changes, should_suppress
from tests.server.test_api import WRITE


def test_classify_changes(tmp_path):
    paths = WorkspacePaths.for_root(tmp_path, "working_tree")
    events = classify_changes(
        {paths.manifest_path, tmp_path / "src" / "a.py", tmp_path / ".git" / "HEAD"},
        paths,
    )
    assert events == ["manifest_updated", "git_updated", "files_updated"]


def test_self_write_suppression_window(tmp_path):
    state = HuginnState(paths=WorkspacePaths.for_root(tmp_path))
    state.record_write(b"hello")
    now = state.last_write_ts
    assert should_suppress(state, b"hello", now=now + 0.3) is True
    assert should_suppress(state, b"hello", now=now + 5.0) is False  # window expired
    assert should_suppress(state, b"different", now=now + 0.3) is False


def test_broadcaster_pub_sub():
    async def scenario():
        broadcaster = SSEBroadcaster()
        queue = broadcaster.subscribe()
        broadcaster.publish("manifest_updated", {"x": 1})
        event, data = await asyncio.wait_for(queue.get(), timeout=1)
        assert (event, data) == ("manifest_updated", {"x": 1})
        broadcaster.unsubscribe(queue)
        assert broadcaster.subscriber_count == 0

    asyncio.run(scenario())


def test_sse_format_and_connected_event(tmp_path):
    assert format_sse("manifest_updated", {"a": 1}).startswith("event: manifest_updated\n")
    paths = WorkspacePaths.for_root(tmp_path, "working_tree")
    paths.ensure_dirs()
    client = TestClient(create_app(paths, start_watcher=False), raise_server_exceptions=False)
    with client.stream("GET", "/api/events") as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        first = next(resp.iter_lines())
        assert first == "event: connected"
    client.post("/api/init", json={"name": "demo"}, headers=WRITE)


def test_external_edit_broadcast_via_refresh(tmp_path):
    # refresh_after_external_change reindexes and the watcher publishes;
    # here we verify the reindex half directly (awatch loop is exercised
    # by the ui command smoke test in the M2.4 commit).
    from huginn.core.manifest import Manifest
    from huginn.server.watcher import refresh_after_external_change
    from huginn.storage import db as storage_db

    paths = WorkspacePaths.for_root(tmp_path, "working_tree")
    paths.ensure_dirs()
    manifest = Manifest.create(paths.manifest_path, "demo", device_alias="laptop")
    manifest.save()
    state = HuginnState(paths=paths)
    assert refresh_after_external_change(state) is None
    conn = storage_db.connect(paths.db_path)
    try:
        assert storage_db.get_meta(conn, "project_name") == "demo"
    finally:
        conn.close()
    # Corrupt the manifest externally: watcher reports error, no crash.
    paths.manifest_path.write_text("[project\nbroken", encoding="utf-8")
    error = refresh_after_external_change(state)
    assert error
    assert time.time() > 0
