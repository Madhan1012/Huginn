import csv
import io
import json
import subprocess

import pytest
from typer.testing import CliRunner

from huginn.cli.app import app
from huginn.core.ids import resolve_task_id
from huginn.core.manifest import Manifest

runner = CliRunner()


@pytest.fixture()
def repo(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("x=1\n", encoding="utf-8")
    result = runner.invoke(app, ["--repo", str(tmp_path), "init", "--no-ui"])
    assert result.exit_code == 0, result.output
    return tmp_path


def hug(repo, *args, **kw):
    return runner.invoke(app, ["--repo", str(repo), *args], **kw)


def test_resolve_task_id_unit():
    ids = ["tsk-01", "tsk-02", "tsk-10"]
    assert resolve_task_id(ids, "tsk-02") == "tsk-02"
    assert resolve_task_id(ids, "1") == "tsk-01"
    assert resolve_task_id(ids, "01") == "tsk-01"
    assert resolve_task_id(ids, "tsk-10") == "tsk-10"
    assert resolve_task_id(ids, "3") is None
    assert resolve_task_id(ids, "nope") is None


def test_short_ids_and_aliases(repo):
    assert hug(repo, "new", "first task").exit_code == 0
    assert hug(repo, "add", "second task").exit_code == 0
    result = hug(repo, "ls")
    assert result.exit_code == 0 and "first task" in result.output
    result = hug(repo, "st", "--brief")
    assert result.exit_code == 0 and "2 todo" in result.output
    result = hug(repo, "did", "1")
    assert result.exit_code == 0 and "[done]" in result.output
    result = hug(repo, "fin", "2")
    assert result.exit_code == 0 and "[done]" in result.output


def test_prompted_add(repo):
    result = hug(repo, "add", input="prompted title\n")
    assert result.exit_code == 0, result.output
    assert "tsk-01" in result.output
    result = hug(repo, "done", input="1\n")
    assert result.exit_code == 0 and "[done]" in result.output


def test_priority_due_assignee_and_filters(repo):
    # The device alias is derived from this host's init registration -
    # hardcoding a machine name makes the test fail on any other host/CI.
    device_alias = next(iter(Manifest.load(repo / ".tasks").to_data().devices))
    hug(repo, "add", "low old", "--priority", "low", "--due", "2000-01-01")
    hug(repo, "add", "assigned", "--assignee", device_alias, "--priority", "high")
    data = Manifest.load(repo / ".tasks").to_data()
    assert data.tasks[0].due is not None and data.tasks[0].priority == "low"
    assert data.tasks[1].assignee == device_alias

    result = hug(repo, "list", "--overdue")
    assert "low old" in result.output and "assigned" not in result.output
    result = hug(repo, "list", "--mine")
    assert "assigned" in result.output and "low old" not in result.output
    result = hug(repo, "list", "--unassigned")
    assert "low old" in result.output and "assigned" not in result.output
    # Sorting: high priority first.
    result = hug(repo, "list")
    assert result.output.index("assigned") < result.output.index("low old")
    # Invalid priority is a clean error, not a traceback.
    result = hug(repo, "add", "bad", "--priority", "urgent!")
    assert result.exit_code == 1 and "error:" in result.output


def test_edit_delete_archive(repo):
    hug(repo, "add", "original", "--tag", "a")
    result = hug(repo, "edit", "1", "--title", "renamed", "--priority", "high",
                 "--due", "2027-01-01", "--clear-assignee")
    assert result.exit_code == 0, result.output
    task = Manifest.load(repo / ".tasks").to_data().tasks[0]
    assert task.title == "renamed" and task.priority == "high"
    assert task.due is not None and task.due.year == 2027

    hug(repo, "done", "1")
    result = hug(repo, "archive")
    assert result.exit_code == 0 and "archived 1" in result.output
    assert Manifest.load(repo / ".tasks").to_data().tasks == []

    hug(repo, "add", "to delete")
    result = hug(repo, "delete", "2", "--yes")
    assert result.exit_code == 0 and "deleted tsk-02" in result.output
    assert Manifest.load(repo / ".tasks").to_data().tasks == []


def test_search_undo_open(repo, monkeypatch):
    monkeypatch.setenv("EDITOR", "true")
    hug(repo, "add", "findme task")
    hug(repo, "note", "src/main.py", "uses findme internally")
    result = hug(repo, "search", "findme")
    assert result.exit_code == 0, result.output
    assert "tsk-01" in result.output and "src/main.py" in result.output

    before = (repo / ".tasks").read_text(encoding="utf-8")
    hug(repo, "add", "temporary")
    assert "temporary" in (repo / ".tasks").read_text(encoding="utf-8")
    result = hug(repo, "undo")
    assert result.exit_code == 0, result.output
    assert (repo / ".tasks").read_text(encoding="utf-8") == before
    # Multi-level undo (Phase 10.3): drain remaining two mutations (note + add).
    assert hug(repo, "undo").exit_code == 0
    assert hug(repo, "undo").exit_code == 0
    result = hug(repo, "undo")
    assert result.exit_code == 1 and "nothing to undo" in result.output

    result = hug(repo, "open", "tasks")
    assert result.exit_code == 0, result.output


def test_share_export_import_roundtrip(repo):
    hug(repo, "add", "exportable", "--tag", "x;y", "--assignee", "madhan-zenbook")
    result = hug(repo, "share", "1")
    assert result.exit_code == 0 and "## tsk-01: exportable" in result.output

    out = repo / "out.csv"
    result = hug(repo, "export", "--format", "csv", "--output", str(out))
    assert result.exit_code == 0, result.output
    rows = list(csv.DictReader(io.StringIO(out.read_text(encoding="utf-8"))))
    assert rows[0]["title"] == "exportable" and rows[0]["tags"] == "x;y"

    md = repo / "in.md"
    md.write_text("- [ ] from markdown\n- [x] already done\n", encoding="utf-8")
    result = hug(repo, "import", str(md))
    assert result.exit_code == 0, result.output
    data = Manifest.load(repo / ".tasks").to_data()
    titles = {t.title: t.status for t in data.tasks}
    assert titles["from markdown"] == "todo"
    assert titles["already done"] == "done"

    js = repo / "out.json"
    assert hug(repo, "export", "--format", "json", "--output", str(js)).exit_code == 0
    payload = json.loads(js.read_text(encoding="utf-8"))
    assert payload[0]["title"] == "exportable"
