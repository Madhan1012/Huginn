import subprocess

import pytest
from typer.testing import CliRunner

from huginn.cli.app import app
from huginn.core.manifest import Manifest

runner = CliRunner()


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def _hug(repo, *args):
    return runner.invoke(app, ["--repo", str(repo), *args])


@pytest.fixture()
def origin_and_clone_a(tmp_path):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    a = tmp_path / "clone-a"
    a.mkdir()
    _git(a, "init", "-q")
    _git(a, "config", "user.email", "a@example.com")
    _git(a, "config", "user.name", "A")
    _git(a, "remote", "add", "origin", str(origin))
    assert _hug(
        a, "--device", "workstation", "init", "--no-ui", "--name", "demo"
    ).exit_code == 0
    # Register the second device so handoff --to laptop validates.
    assert _hug(a, "--device", "laptop", "init", "--no-ui").exit_code == 0
    assert _hug(a, "add", "auth work").exit_code == 0
    _git(a, "add", "-A")
    _git(a, "commit", "-qm", "initial")
    _git(a, "push", "-qu", "origin", "HEAD")
    return origin, a


def test_handoff_commits_and_pushes(origin_and_clone_a):
    _origin, a = origin_and_clone_a
    result = _hug(a, "handoff", "--to", "laptop", "-m", "wip auth")
    assert result.exit_code == 0, result.output
    assert "pushed: True" in result.output
    data = Manifest.load(a / ".tasks").to_data()
    assert data.handoff is not None
    assert data.handoff.summary == "wip auth"
    assert data.handoff.target_device == "laptop"
    # Remote branch contains the handoff commit.
    log = subprocess.run(
        ["git", "-C", str(a), "log", f"origin/{data.handoff.branch}", "--oneline"],
        capture_output=True, text=True, check=True,
    ).stdout
    assert "huginn: handoff to laptop" in log


def test_resume_in_second_clone(origin_and_clone_a, tmp_path):
    origin, a = origin_and_clone_a
    assert _hug(a, "handoff", "--to", "laptop", "-m", "wip auth").exit_code == 0
    b = tmp_path / "clone-b"
    subprocess.run(["git", "clone", "-q", str(origin), str(b)], check=True)
    _git(b, "config", "user.email", "b@example.com")
    _git(b, "config", "user.name", "B")
    result = _hug(b, "resume")
    assert result.exit_code == 0, result.output
    assert "wip auth" in result.output
    assert "auth work" in result.output  # next-task listing


def test_handoff_unknown_device_and_no_push(origin_and_clone_a):
    _origin, a = origin_and_clone_a
    result = _hug(a, "handoff", "--to", "nope")
    assert result.exit_code == 1 and "unknown device" in result.output
    result = _hug(a, "handoff", "--to", "laptop", "--no-push")
    assert result.exit_code == 0 and "pushed: False" in result.output


def test_sync_after_commit(origin_and_clone_a):
    _origin, a = origin_and_clone_a
    _hug(a, "add", "synced task")
    _git(a, "add", ".tasks")
    _git(a, "commit", "-qm", "add synced task")
    result = _hug(a, "sync")
    assert result.exit_code == 0, result.output
    assert "pushed=True" in result.output
