from fastapi.testclient import TestClient

from huginn.core.config import WorkspacePaths
from huginn.server.app import create_app
from tests.server.test_api import WRITE


def test_studio_slice_served(tmp_path):
    paths = WorkspacePaths.for_root(tmp_path, "working_tree")
    paths.ensure_dirs()
    client = TestClient(create_app(paths, start_watcher=False))
    client.post("/api/init", json={"name": "demo"}, headers=WRITE)

    index = client.get("/")
    assert index.status_code == 200
    assert "Huginn Studio" in index.text
    assert 'id="root"' in index.text

    import re

    js_match = re.search(r"/static/assets/[^\"']+\.js", index.text)
    assert js_match, "built JS bundle not referenced from index.html"
    js = client.get(js_match.group(0))
    assert js.status_code == 200
    # Phase 5.1/5.3 features compiled into the React bundle.
    for marker in ("EventSource", "/api/tasks", "Welcome to Huginn",
                   "In Progress", "Type a command", "Inspector"):
        assert marker in js.text, marker

    css_match = re.search(r"/static/assets/[^\"']+\.css", index.text)
    assert css_match
    assert client.get(css_match.group(0)).status_code == 200

    # Note round-trip used by the inspector panel.
    client.put(
        "/api/files/note", json={"path": "a.py", "note": "hello"}, headers=WRITE
    )
    got = client.get("/api/files/note", params={"path": "a.py"})
    assert got.json()["note"] == "hello"


def test_init_shadow_mode_via_api(tmp_path):
    paths = WorkspacePaths.for_root(tmp_path, "working_tree")
    paths.ensure_dirs()
    client = TestClient(create_app(paths, start_watcher=False))
    resp = client.post(
        "/api/init",
        json={"name": "shadowdemo", "storage_mode": "shadow"},
        headers=WRITE,
    )
    assert resp.status_code == 200, resp.text
    state = resp.json()
    assert state["storage_mode"] == "shadow"
    assert (tmp_path / "__tasks__" / "shadow" / ".tasks").is_file()
    assert not (tmp_path / ".tasks").exists()
