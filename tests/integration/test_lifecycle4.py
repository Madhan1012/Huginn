import subprocess

import pytest
from typer.testing import CliRunner

from huginn.cli.app import app
from huginn.core.manifest import Manifest

runner = CliRunner()


@pytest.fixture()
def repo(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    r = runner.invoke(app, ["--repo", str(tmp_path), "init", "--no-ui"])
    assert r.exit_code == 0, r.output
    return tmp_path


def hug(repo, *args):
    return runner.invoke(app, ["--repo", str(repo), *args])


def test_subtasks_cli(repo):
    hug(repo, "add", "parent task")
    result = hug(repo, "subtask", "add", "1", "first step")
    assert result.exit_code == 0, result.output
    result = hug(repo, "subtask", "add", "1", "second step")
    assert result.exit_code == 0
    result = hug(repo, "subtask", "list", "1")
    assert "first step" in result.output and "second step" in result.output
    result = hug(repo, "subtask", "done", "1", "2")
    assert result.exit_code == 0, result.output
    task = Manifest.load(repo / ".tasks").to_data().tasks[0]
    assert [s.done for s in task.subtasks] == [False, True]
    result = hug(repo, "subtask", "done", "1", "9")
    assert result.exit_code == 1 and "out of range" in result.output


def test_template_and_recurrence(repo):
    result = hug(repo, "add", "crash on save", "--template", "bug")
    assert result.exit_code == 0, result.output
    task = Manifest.load(repo / ".tasks").to_data().tasks[0]
    assert "bug" in task.tags and task.priority == "high"
    assert [s.title for s in task.subtasks] == ["reproduce", "fix", "test"]

    result = hug(repo, "add", "weekly report", "--every", "week", "--due", "2026-12-20")
    assert result.exit_code == 0, result.output
    result = hug(repo, "done", "2")
    assert result.exit_code == 0, result.output
    assert "respawned tsk-03" in result.output
    data = Manifest.load(repo / ".tasks").to_data()
    assert data.tasks[1].status == "done"
    clone = data.tasks[2]
    assert clone.title == "weekly report" and clone.status == "todo"
    assert clone.recurrence == "week" and clone.recurrence_of == "tsk-02"
    assert str(clone.due) == "2026-12-27"


def test_recurrence_month_clamp_and_status_age(repo):
    result = hug(repo, "add", "monthly", "--every", "month", "--due", "2026-01-31")
    assert result.exit_code == 0, result.output
    hug(repo, "start", "1")
    result = hug(repo, "status")
    assert result.exit_code == 0 and "(0d)" in result.output
    result = hug(repo, "done", "1")
    assert result.exit_code == 0, result.output
    data = Manifest.load(repo / ".tasks").to_data()
    assert str(data.tasks[1].due) == "2026-02-28"  # clamped to Feb length
