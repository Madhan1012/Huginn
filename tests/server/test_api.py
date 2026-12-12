import pytest
from fastapi.testclient import TestClient

from huginn.core.config import WorkspacePaths
from huginn.server.app import create_app

WRITE = {"X-Huginn-Request": "1"}


@pytest.fixture()
def client(tmp_path):
    import subprocess

    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=tmp_path, check=True)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("x = 1\n", encoding="utf-8")
    paths = WorkspacePaths.for_root(tmp_path, "working_tree")
    paths.ensure_dirs()
    return TestClient(create_app(paths))


def test_state_uninitialized_then_init(client):
    state = client.get("/api/state").json()
    assert state["initialized"] is False
    resp = client.post("/api/init", json={"name": "demo"}, headers=WRITE)
    assert resp.status_code == 200, resp.text
    state = resp.json()
    assert state["initialized"] is True
    assert state["project"]["name"] == "demo"
    assert any(f["path"] == "src/main.py" for f in state["files"])


def test_tasks_crud_and_filters(client):
    client.post("/api/init", json={"name": "demo"}, headers=WRITE)
    resp = client.post(
        "/api/tasks",
        json={"title": "train", "device": "@gpu", "tags": ["ml"], "file": "src/main.py"},
        headers=WRITE,
    )
    assert resp.status_code == 201, resp.text
    task = resp.json()
    assert task["id"] == "tsk-01" and task["runnable_here"] is False

    resp = client.post("/api/tasks", json={"title": "local"}, headers=WRITE)
    assert resp.json()["runnable_here"] is True

    scoped = client.get("/api/tasks", params={"scope": "this_device"}).json()["tasks"]
    assert [t["title"] for t in scoped] == ["local"]
    tagged = client.get("/api/tasks", params={"tag": "ml"}).json()["tasks"]
    assert [t["title"] for t in tagged] == ["train"]

    patched = client.patch(
        "/api/tasks/tsk-01", json={"status": "in_progress"}, headers=WRITE
    )
    assert patched.status_code == 200 and patched.json()["status"] == "in_progress"

    missing = client.patch("/api/tasks/tsk-99", json={"status": "done"}, headers=WRITE)
    assert missing.status_code == 404

    deleted = client.delete("/api/tasks/tsk-01", headers=WRITE)
    assert deleted.status_code == 200
    remaining = client.get("/api/tasks").json()["tasks"]
    assert [t["id"] for t in remaining] == ["tsk-02"]


def test_doc_scratchpads_and_file_notes(client):
    client.post("/api/init", json={"name": "demo"}, headers=WRITE)
    assert client.put("/api/doc", json={"content": "# Hi\n"}, headers=WRITE).status_code == 200
    assert client.get("/api/doc").json()["content"] == "# Hi\n"

    client.put("/api/scratchpads/work", json={"content": "pytest"}, headers=WRITE)
    assert client.get("/api/scratchpads").json()["scratchpads"]["work"] == "pytest"
    assert client.delete(
        "/api/scratchpads/shared", headers=WRITE
    ).status_code == 400
    assert client.delete("/api/scratchpads/work", headers=WRITE).status_code == 200
    assert "work" not in client.get("/api/scratchpads").json()["scratchpads"]

    client.put(
        "/api/files/note", json={"path": "src/main.py", "note": "entry"}, headers=WRITE
    )
    files = {f["path"]: f for f in client.get("/api/files").json()["files"]}
    assert files["src/main.py"]["has_note"] is True
    client.put(
        "/api/files/note", json={"path": "src/main.py", "note": None}, headers=WRITE
    )
    files = {f["path"]: f for f in client.get("/api/files").json()["files"]}
    assert files["src/main.py"]["has_note"] is False


def test_assets_upload_serve_and_traversal(client):
    client.post("/api/init", json={"name": "demo"}, headers=WRITE)
    resp = client.post(
        "/api/assets",
        files={"file": ("pic.png", b"PNGDATA", "image/png")},
        headers=WRITE,
    )
    assert resp.status_code == 201, resp.text
    filename = resp.json()["filename"]
    got = client.get(f"/api/assets/{filename}")
    assert got.status_code == 200 and got.content == b"PNGDATA"
    assert ".tasks.assets/" in resp.json()["markdown"]

    evil = client.get("/api/assets/..%2F..%2Fsecret.png")
    assert evil.status_code in (400, 404)


def test_security_guards(client):
    # Mutations without the CSRF header are rejected.
    assert client.post("/api/init", json={"name": "x"}).status_code == 403
    # Unknown Host header is rejected even for reads.
    evil = client.get("/api/state", headers={"Host": "evil.example"})
    assert evil.status_code == 403
    # Foreign Origin on a mutation is rejected.
    client.post("/api/init", json={"name": "demo"}, headers=WRITE)
    bad_origin = client.post(
        "/api/tasks",
        json={"title": "x"},
        headers={**WRITE, "Origin": "https://evil.example"},
    )
    assert bad_origin.status_code == 403


def test_handoff_endpoint(client):
    client.post(
        "/api/init",
        json={"name": "demo", "device": "laptop", "capabilities": ["@linux"]},
        headers=WRITE,
    )
    resp = client.post(
        "/api/handoff", json={"to": "laptop", "summary": "wip"}, headers=WRITE
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["handoff"]["summary"] == "wip"
    state = client.get("/api/state").json()
    assert state["handoff"]["target_device"] == "laptop"
    assert client.post("/api/handoff", json={"to": "nope"}, headers=WRITE).status_code == 404
