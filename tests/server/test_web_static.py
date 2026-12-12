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
    assert "/static/app.js" in index.text

    js = client.get("/static/app.js")
    assert js.status_code == 200
    assert "EventSource" in js.text and "/api/tasks" in js.text

    css = client.get("/static/style.css")
    assert css.status_code == 200

    # Note round-trip used by the inspector panel.
    client.put(
        "/api/files/note", json={"path": "a.py", "note": "hello"}, headers=WRITE
    )
    got = client.get("/api/files/note", params={"path": "a.py"})
    assert got.json()["note"] == "hello"
