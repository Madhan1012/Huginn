import os
import subprocess

import pytest
from typer.testing import CliRunner

from huginn.cli.app import app
from huginn.core.manifest import Manifest
from huginn.git.hooks import install_hook, uninstall_hook

runner = CliRunner()


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


@pytest.fixture()
def repo(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "a@example.com")
    _git(tmp_path, "config", "user.name", "A")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("x=1\n", encoding="utf-8")
    r = runner.invoke(
        app, ["--repo", str(tmp_path), "--device", "workstation", "init", "--no-ui"]
    )
    assert r.exit_code == 0, r.output
    r = runner.invoke(app, ["--repo", str(tmp_path), "--device", "laptop", "init", "--no-ui"])
    assert r.exit_code == 0, r.output
    r = runner.invoke(app, ["--repo", str(tmp_path), "add", "collab task"])
    assert r.exit_code == 0, r.output
    return tmp_path


def hug(repo, *args):
    return runner.invoke(app, ["--repo", str(repo), *args])


def test_assign_claim_release(repo):
    result = hug(repo, "assign", "1", "--to", "laptop")
    assert result.exit_code == 0 and "assigned tsk-01 -> laptop" in result.output

    result = hug(repo, "--device", "laptop", "list", "--mine")
    assert "collab task" in result.output
    result = hug(repo, "--device", "workstation", "list", "--mine")
    assert "collab task" not in result.output

    result = hug(repo, "--device", "workstation", "claim", "1")
    assert result.exit_code == 0, result.output
    assert "was claimed by laptop" in result.output
    task = Manifest.load(repo / ".tasks").to_data().tasks[0]
    assert task.assignee == "workstation" and task.status == "in_progress"

    result = hug(repo, "release", "1")
    assert result.exit_code == 0 and "released" in result.output
    task = Manifest.load(repo / ".tasks").to_data().tasks[0]
    assert task.assignee is None


def test_comments_roundtrip(repo):
    assert hug(repo, "--device", "laptop", "comment", "1", "blocked on api").exit_code == 0
    assert hug(repo, "--device", "workstation", "comment", "1", "looking now").exit_code == 0
    result = hug(repo, "comments", "1")
    assert result.exit_code == 0, result.output
    assert "laptop" in result.output and "blocked on api" in result.output
    assert "workstation" in result.output
    data = Manifest.load(repo / ".tasks").to_data()
    assert [c.author for c in data.tasks[0].comments] == ["laptop", "workstation"]


def test_activity_and_report(repo):
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "initial work")
    result = hug(repo, "activity")
    assert result.exit_code == 0, result.output
    assert "initial work" in result.output

    hug(repo, "assign", "1", "--to", "laptop")
    result = hug(repo, "report", "--week")
    assert result.exit_code == 0, result.output
    assert "laptop:" in result.output
    assert "initial work" in result.output  # commit section contains it


def test_status_mentions(repo):
    manifest = Manifest.load(repo / ".tasks")
    manifest.set_doc("hey @workstation please review\nsecond line\n")
    manifest.save()
    result = hug(repo, "--device", "workstation", "status")
    assert result.exit_code == 0, result.output
    assert "mentions for @workstation" in result.output
    assert "please review" in result.output


def test_hook_install_uninstall_preserves_user_content(repo):
    hook = repo / ".git" / "hooks" / "post-checkout"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
    hook.chmod(0o755)

    assert install_hook(repo) is True
    content = hook.read_text(encoding="utf-8")
    assert "echo mine" in content and "huginn status --brief" in content
    assert os.access(hook, os.X_OK)
    # Idempotent: second install does not duplicate the block.
    assert install_hook(repo) is False
    assert hook.read_text(encoding="utf-8").count("# >>> huginn >>>") == 1

    assert uninstall_hook(repo) is True
    remaining = hook.read_text(encoding="utf-8")
    assert "echo mine" in remaining and "huginn" not in remaining


def test_hook_cli_and_invalid_action(repo):
    result = hug(repo, "hook", "install")
    assert result.exit_code == 0 and "installed" in result.output
    result = hug(repo, "hook", "uninstall")
    assert result.exit_code == 0 and "removed" in result.output
    result = hug(repo, "hook", "bogus")
    assert result.exit_code == 1 and "unknown hook action" in result.output
    assert "Traceback" not in result.output
