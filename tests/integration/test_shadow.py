import subprocess

import pytest
from typer.testing import CliRunner

from huginn.cli.app import app
from huginn.core.manifest import Manifest

runner = CliRunner()
REF = "refs/huginn/main"


def _git(cwd, *args):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


def _hug(repo, *args):
    return runner.invoke(app, ["--repo", str(repo), *args])


@pytest.fixture()
def shadow_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "a@example.com")
    _git(repo, "config", "user.name", "A")
    result = _hug(repo, "--device", "workstation", "init", "--shadow", "--no-ui")
    assert result.exit_code == 0, result.output
    assert _hug(repo, "--device", "laptop", "init", "--shadow", "--no-ui").exit_code == 0
    return repo


def test_shadow_handoff_leaves_working_tree_clean(shadow_repo):
    repo = shadow_repo
    assert not (repo / ".tasks").exists()
    assert (repo / "__tasks__" / "shadow" / ".tasks").is_file()
    assert _hug(repo, "add", "shadow task").exit_code == 0

    result = _hug(repo, "handoff", "--to", "laptop", "-m", "wip", "--no-push")
    assert result.exit_code == 0, result.output
    assert result.output and "mode" not in result.output

    ref = _git(repo, "rev-parse", REF).strip()
    assert ref
    shown = _git(repo, "show", f"{REF}:.tasks")
    assert "shadow task" in shown and "wip" in shown
    # Working branch untouched: no .tasks tracked, status clean.
    status = _git(repo, "status", "--porcelain")
    assert ".tasks" not in status


def test_shadow_sync_push_and_resume_second_clone(shadow_repo, tmp_path):
    repo = shadow_repo
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    _git(repo, "remote", "add", "origin", str(origin))
    assert _hug(repo, "add", "shared shadow task").exit_code == 0

    result = _hug(repo, "sync")
    assert result.exit_code == 0, result.output
    remote_ref = subprocess.run(
        ["git", "-C", str(origin), "rev-parse", REF],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert remote_ref

    b = tmp_path / "clone-b"
    b.mkdir()
    _git(b, "init", "-q")
    _git(b, "config", "user.email", "b@example.com")
    _git(b, "config", "user.name", "B")
    _git(b, "remote", "add", "origin", str(origin))
    assert _hug(b, "--device", "laptop", "init", "--shadow", "--no-ui").exit_code == 0
    result = _hug(b, "resume")
    assert result.exit_code == 0, result.output
    data = Manifest.load(b / "__tasks__" / "shadow" / ".tasks").to_data()
    assert [t.title for t in data.tasks] == ["shared shadow task"]
    assert not (b / ".tasks").exists()


def test_shadow_divergence_auto_merges_non_conflicting(shadow_repo, tmp_path):
    repo = shadow_repo
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    _git(repo, "remote", "add", "origin", str(origin))
    _hug(repo, "add", "base task")
    assert _hug(repo, "sync").exit_code == 0

    b = tmp_path / "clone-b"
    subprocess.run(["git", "clone", "-q", str(origin), str(b)], check=True)
    _git(b, "config", "user.email", "b@example.com")
    _git(b, "config", "user.name", "B")
    assert _hug(b, "--device", "laptop", "init", "--shadow", "--no-ui").exit_code == 0
    assert _hug(b, "resume").exit_code == 0

    # Both sides commit different shadow changes offline.
    _hug(repo, "add", "a-only task")
    _hug(b, "add", "b-only task")
    assert _hug(repo, "sync").exit_code == 0
    # Structured merge driver (4.3) auto-merges disjoint task additions.
    result = _hug(b, "sync")
    assert result.exit_code == 0, result.output
    titles = [
        t.title for t in Manifest.load(b / "__tasks__" / "shadow" / ".tasks").to_data().tasks
    ]
    assert "a-only task" in titles and "b-only task" in titles and "base task" in titles
