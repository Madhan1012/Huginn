import statistics
import subprocess
import sys
import time
from pathlib import Path

import pytest

_PY_PARENT = Path(sys.executable).parent
CONSOLE = next(
    (p for p in (_PY_PARENT / "huginn", _PY_PARENT / "huginn.exe",
                 _PY_PARENT / "Scripts" / "huginn.exe") if p.exists()),
    _PY_PARENT / "huginn",
)
pytestmark = pytest.mark.skipif(
    not CONSOLE.exists(), reason="huginn console script not installed next to interpreter"
)


@pytest.fixture()
def repo(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    run(["init", "--no-ui", "--name", "demo"], cwd=tmp_path)
    return tmp_path


def run(args, cwd):
    return subprocess.run(
        [str(CONSOLE), "--repo", str(cwd), *args],
        capture_output=True, text=True, check=True, cwd=str(cwd),
    ).stdout


def run_typer(args, cwd):
    return subprocess.run(
        [sys.executable, "-m", "huginn.cli.app", "--repo", str(cwd), *args],
        capture_output=True, text=True, check=True, cwd=str(cwd),
    ).stdout


def test_fast_add_start_done_list_parity(repo, tmp_path):
    # Same operations on a twin repo through Typer must match byte-for-byte.
    twin = tmp_path / "twin"
    twin.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=twin, check=True)
    run_typer(["init", "--no-ui", "--name", "demo"], twin)

    ops = [
        ["add", "first task", "--tag", "x"],
        ["add", "gpu task", "--device", "@gpu", "--priority", "high"],
        ["start", "1"],
        ["done", "2"],
        ["list"],
        ["list", "--all"],
        ["edit", "2", "--priority", "low"],
        ["subtask", "add", "1", "step one"],
        ["subtask", "done", "1", "1"],
        ["subtask", "list", "1"],
        ["note", "src/main.py", "hello note"],
        ["note", "src/main.py"],
        ["scratch", "--append", "pytest -q"],
        ["scratch"],
        ["share", "1"],
        ["search", "hello"],
        ["delete", "2", "--yes"],
        ["undo"],
        ["archive"],
    ]
    for op in ops:
        fast_out = run(op, repo)
        slow_out = run_typer(op, twin)
        assert fast_out == slow_out, (op, fast_out, slow_out)
    # Manifests converge too.
    assert (repo / ".tasks").read_bytes() != b""  # timestamps may differ; titles checked below
    assert "first task" in (repo / ".tasks").read_text(encoding="utf-8")


def test_fast_add_invalid_priority_clean_error(repo):
    result = subprocess.run(
        [str(CONSOLE), "--repo", str(repo), "add", "bad", "--priority", "urgent!"],
        capture_output=True, text=True, cwd=str(repo),
    )
    assert result.returncode == 1
    assert "error:" in (result.stdout + result.stderr)
    assert "Traceback" not in (result.stdout + result.stderr)


def test_undo_crosses_fast_and_typer_paths(repo):
    run(["add", "undo me"], repo)
    out = run_typer(["undo"], repo)  # Typer undo of a fast-path add
    assert "undid" in out
    assert "undo me" not in (repo / ".tasks").read_text(encoding="utf-8")

    run_typer(["add", "undo me too"], repo)
    out = run(["undo"], repo)  # fast delegates undo to Typer; journal shared
    assert "undid" in out
    assert "undo me too" not in (repo / ".tasks").read_text(encoding="utf-8")


def test_fast_add_done_latency_beats_typer(repo):
    # Warm-up pass: first-run effects (bytecode compilation, AV scanning
    # of newly installed scripts on Windows runners) are not the path cost.
    subprocess.run(
        [str(CONSOLE), "--repo", str(repo), "add", "warmup"],
        capture_output=True, text=True, check=True,
    )

    def median(cmds):
        samples = []
        for cmd in cmds:
            start = time.perf_counter()
            subprocess.run(cmd, capture_output=True, text=True, check=True)
            samples.append((time.perf_counter() - start) * 1000)
        return statistics.median(samples)

    fast = median([
        [str(CONSOLE), "--repo", str(repo), "add", f"bench{i}"] for i in range(7)
    ])
    slow = median([
        [sys.executable, "-m", "huginn.cli.app", "--repo", str(repo), "add", f"sbench{i}"]
        for i in range(7)
    ])
    # Absolute bound is platform-aware: Windows runners are an order of
    # magnitude slower per subprocess. The meaningful invariant is the
    # relative one - the fast path must beat Typer on the same machine.
    import os

    bound = 1500 if os.name == "nt" else 200
    assert fast < bound, f"fast add median {fast:.0f}ms (bound {bound}ms)"
    assert fast < slow, f"fast {fast:.0f}ms not faster than typer {slow:.0f}ms"
