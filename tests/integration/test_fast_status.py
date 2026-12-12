import json
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from huginn.cli.app import app

runner = CliRunner()
_PY_PARENT = Path(sys.executable).parent
CONSOLE = next(
    (p for p in (_PY_PARENT / "huginn", _PY_PARENT / "huginn.exe",
                 _PY_PARENT / "Scripts" / "huginn.exe")
     if p.exists()),
    _PY_PARENT / "huginn",
)
pytestmark = pytest.mark.skipif(
    not CONSOLE.exists(), reason="huginn console script not installed next to interpreter"
)


@pytest.fixture()
def repo(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    r = runner.invoke(app, ["--repo", str(tmp_path), "init", "--no-ui", "--name", "demo"])
    assert r.exit_code == 0, r.output
    r = runner.invoke(app, ["--repo", str(tmp_path), "add", "fast task"])
    assert r.exit_code == 0, r.output
    return tmp_path


def _console(repo, *args):
    return subprocess.run(
        [str(CONSOLE), "--repo", str(repo), *args],
        capture_output=True, text=True, check=True,
    ).stdout


def _typer(repo, *args):
    return subprocess.run(
        [sys.executable, "-m", "huginn.cli.app", "--repo", str(repo), *args],
        capture_output=True, text=True, check=True,
    ).stdout


def test_fast_status_matches_typer_output(repo):
    for args in (["status", "--brief"], ["status"], ["status", "--all"]):
        assert _console(repo, *args) == _typer(repo, *args), args


def test_fast_status_json_matches(repo):
    fast = json.loads(_console(repo, "--json", "status"))
    slow = json.loads(_typer(repo, "--json", "status"))
    assert fast == slow


def test_fast_status_falls_back_when_stale(repo):
    # External edit invalidates the fingerprint: fast path delegates to
    # Typer, which re-parses and shows the new title.
    text = (repo / ".tasks").read_text(encoding="utf-8")
    (repo / ".tasks").write_text(text.replace("fast task", "edited task"), encoding="utf-8")
    out = _console(repo, "status")
    assert "edited task" in out and "fast task" not in out


def test_fast_version(repo):
    out = subprocess.run(
        [str(CONSOLE), "--version"], capture_output=True, text=True, check=True
    ).stdout
    assert out.strip().startswith("huginn ")


def _median_ms(cmd, n=7):
    samples = []
    for _ in range(n):
        start = time.perf_counter()
        subprocess.run(cmd, capture_output=True, text=True, check=True)
        samples.append((time.perf_counter() - start) * 1000)
    return statistics.median(samples)


def test_fast_status_latency(repo):
    fast = _median_ms([str(CONSOLE), "--repo", str(repo), "status", "--brief"])
    slow = _median_ms(
        [sys.executable, "-m", "huginn.cli.app", "--repo", str(repo), "status", "--brief"]
    )
    # Generous absolute bound for shared CI hardware; the point is the
    # fast path is decisively faster than the Typer invocation path.
    assert fast < 150, f"fast status median {fast:.0f}ms"
    assert fast < slow, f"fast {fast:.0f}ms not faster than typer {slow:.0f}ms"
    assert shutil.which("git") is not None
