import json
import os
import subprocess
import sys

import pytest
from typer.testing import CliRunner

from huginn.cli.app import app
from huginn.core import user_config
from huginn.core.manifest import Manifest

runner = CliRunner()


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    r = runner.invoke(app, ["--repo", str(tmp_path), "init", "--no-ui"])
    assert r.exit_code == 0, r.output
    return tmp_path


def hug(repo, *args, **kw):
    return runner.invoke(app, ["--repo", str(repo), *args], **kw)


def test_config_set_get_list_and_device_default(repo):
    result = hug(repo, "config", "set", "device", "workstation")
    assert result.exit_code == 0, result.output
    assert user_config.get_config("device") == "workstation"
    result = hug(repo, "config", "get", "device")
    assert result.exit_code == 0 and "workstation" in result.output
    result = hug(repo, "config", "list")
    assert "device = workstation" in result.output

    result = hug(repo, "--json", "status")
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["device"] == "workstation"


def test_user_alias_expansion_unit():
    expanded = user_config.expand_alias(
        ["standup", "--brief"], {"standup": "status --brief"}
    )
    assert expanded == ["status", "--brief", "--brief"]
    # Global options before the command are skipped, not mistaken for it.
    shifted = user_config.expand_alias(
        ["--repo", "/tmp/x", "--json", "standup"], {"standup": "status --brief"}
    )
    assert shifted == ["--repo", "/tmp/x", "--json", "status", "--brief"]
    # Cycles terminate.
    cyclic = user_config.expand_alias(["a"], {"a": "b", "b": "a"})
    assert cyclic == ["a"] or cyclic == ["b"]


def test_user_alias_via_main_subprocess(repo):
    result = hug(repo, "config", "alias", "standup", "status", "--brief")
    assert result.exit_code == 0, result.output
    assert user_config.aliases()["standup"] == "status --brief"
    env = {**os.environ, "XDG_CONFIG_HOME": str(repo / "xdg")}
    proc = subprocess.run(
        [sys.executable, "-m", "huginn.cli.app", "--repo", str(repo), "standup"],
        capture_output=True, text=True, env=env, cwd=str(repo),
    )
    assert proc.returncode == 0, proc.stderr
    assert "tasks" in proc.stdout


def test_backup_and_restore_roundtrip(repo):
    hug(repo, "add", "precious task")
    asset = repo / ".tasks.assets" / "pic.txt"
    asset.parent.mkdir(parents=True, exist_ok=True)
    asset.write_text("image-bytes", encoding="utf-8")

    result = hug(repo, "backup")
    assert result.exit_code == 0, result.output
    backups = sorted((repo / "__tasks__" / "backups").iterdir())
    assert len(backups) == 1 and (backups[0] / ".tasks").is_file()

    hug(repo, "add", "later task")
    asset.unlink()
    result = hug(repo, "restore", "latest")
    assert result.exit_code == 0, result.output
    titles = [t.title for t in Manifest.load(repo / ".tasks").to_data().tasks]
    assert titles == ["precious task"]
    assert asset.read_text(encoding="utf-8") == "image-bytes"

    result = hug(repo, "restore", "no-such-snapshot")
    assert result.exit_code == 1 and "no such backup" in result.output
