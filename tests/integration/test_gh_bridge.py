import os
import subprocess

import pytest
from typer.testing import CliRunner

from huginn.cli.app import app

runner = CliRunner()


@pytest.fixture()
def repo(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    r = runner.invoke(app, ["--repo", str(tmp_path), "init", "--no-ui"])
    assert r.exit_code == 0, r.output
    r = runner.invoke(app, ["--repo", str(tmp_path), "add", "bridge me", "--tag", "x"])
    assert r.exit_code == 0, r.output
    return tmp_path


def hug(repo, *args, **kw):
    return runner.invoke(app, ["--repo", str(repo), *args], **kw)


def test_gh_absent_skips_cleanly(repo, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent-dir")
    result = hug(repo, "gh", "sync")
    assert result.exit_code == 0, result.output
    assert "skipped" in result.output


def test_gh_dry_run_and_create_with_fake_gh(repo, tmp_path, monkeypatch):
    fake_bin = tmp_path / "fakebin"
    fake_bin.mkdir()
    log = tmp_path / "gh.log"
    if os.name == "nt":
        # Windows resolves gh via PATHEXT: an extensionless POSIX script is
        # invisible to shutil.which. A .cmd shim with the same behavior.
        script = fake_bin / "gh.cmd"
        script.write_text(
            "@echo off\r\n"
            'echo %* >> "%GH_LOG%"\r\n'
            'if "%2"=="list" echo []\r\n'
            'if "%2"=="list" exit /b 0\r\n'
            "echo https://example.invalid/issues/1\r\n",
            encoding="utf-8",
        )
    else:
        script = fake_bin / "gh"
        script.write_text(
            "#!/bin/sh\n"
            'echo "$@" >> "$GH_LOG"\n'
            'if [ "$2" = "list" ]; then echo "[]"; exit 0; fi\n'
            'echo "https://example.invalid/issues/1"\n',
            encoding="utf-8",
        )
        script.chmod(0o755)
    monkeypatch.setenv(
        "PATH", os.pathsep.join([str(fake_bin), os.environ.get("PATH", "")])
    )
    monkeypatch.setenv("GH_LOG", str(log))

    result = hug(repo, "gh", "sync", "--dry-run")
    assert result.exit_code == 0, result.output
    assert "[tsk-01] bridge me" in result.output
    assert not log.exists()  # dry run executes nothing

    result = hug(repo, "gh", "sync")
    assert result.exit_code == 0, result.output
    assert "1 created" in result.output
    calls = log.read_text(encoding="utf-8")
    assert "issue list" in calls and "issue create" in calls
