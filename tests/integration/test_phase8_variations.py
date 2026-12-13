"""Tests for Phase 8 multi-machine and Git variations (8.1 - 8.6)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from typer.testing import CliRunner

from huginn.cli.app import app
from huginn.core.predicates import evaluate
from huginn.git.repo import resolve_remote
from huginn.hardware.gpu import parse_nvidia_smi, parse_rocm_smi, probe_gpu
from huginn.hardware.probe import HardwareProfile, detect_headless
from huginn.storage import db as storage_db
from huginn.storage.scanner import collect_entries

runner = CliRunner()


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


def _hug(repo: Path, *args: str):
    return runner.invoke(app, ["--repo", str(repo), *args])


def _init_git(repo: Path, name: str = "A", email: str = "a@example.com") -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.name", name)
    _git(repo, "config", "user.email", email)


# 8.1 Handoff of work-in-progress code (--wip) --------------------------------
def test_wip_handoff_and_resume_roundtrip(tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)

    a = tmp_path / "clone-a"
    _init_git(a, "A", "a@example.com")
    _git(a, "remote", "add", "origin", str(origin))
    (a / "train.py").write_text("epochs = 10\n", encoding="utf-8")
    _git(a, "add", "train.py")
    _git(a, "commit", "-m", "initial")
    assert _hug(a, "--device", "laptop", "init", "--no-ui").exit_code == 0
    assert _hug(a, "--device", "gpu-box", "init", "--no-ui").exit_code == 0
    _git(a, "add", ".tasks")
    _git(a, "commit", "-m", "add tasks")
    _git(a, "push", "-u", "origin", "HEAD")

    b = tmp_path / "clone-b"
    subprocess.run(["git", "clone", "-q", str(origin), str(b)], check=True)
    _git(b, "config", "user.name", "B")
    _git(b, "config", "user.email", "b@example.com")

    # Uncommitted edit on A, handed off with --wip.
    (a / "train.py").write_text("epochs = 50\n", encoding="utf-8")
    res = _hug(a, "handoff", "--to", "gpu-box", "-m", "try 50 epochs", "--wip")
    assert res.exit_code == 0, res.output
    assert "wip:" in res.output

    # Resume WITHOUT --wip on B: working tree stays at epochs = 10.
    res_plain = _hug(b, "resume")
    assert res_plain.exit_code == 0, res_plain.output
    assert (b / "train.py").read_text(encoding="utf-8") == "epochs = 10\n"

    # Resume WITH --wip on B: uncommitted edit appears in working tree.
    res_wip = _hug(b, "resume", "--wip")
    assert res_wip.exit_code == 0, res_wip.output
    assert (b / "train.py").read_text(encoding="utf-8") == "epochs = 50\n"


# 8.2 Multi-GPU & Apple Silicon truthfulness ----------------------------------
def test_multi_gpu_picks_max_vram_and_counts() -> None:
    nvidia_out = "Intel UHD, 2048\nNVIDIA RTX 4090, 24576\nNVIDIA RTX 3060, 12288\n"
    info = parse_nvidia_smi(nvidia_out)
    assert info is not None
    assert info.model == "NVIDIA RTX 4090"
    assert info.vram_gb == 24.0
    assert info.count == 3

    rocm_out = json.dumps({
        "card0": {"Card series": "Radeon iGPU", "VRAM Total Memory (B)": 2 * 1024**3},
        "card1": {"Card series": "MI250X", "VRAM Total Memory (B)": 64 * 1024**3},
    })
    amd = parse_rocm_smi(rocm_out)
    assert amd is not None
    assert amd.vram_gb == 64.0
    assert amd.count == 2


def test_apple_silicon_reports_unified_vram_without_auto_discrete_gpu() -> None:
    def fake_runner(cmd: list[str], timeout: float = 0.5) -> str | None:
        if cmd == ["sysctl", "-n", "machdep.cpu.brand_string"]:
            return "Apple M3 Max\n"
        if cmd == ["sysctl", "-n", "hw.memsize"]:
            return str(64 * 1024**3) + "\n"
        return None

    gpu = probe_gpu("darwin", "arm64", runner=fake_runner)
    assert gpu.vendor == "apple"
    assert gpu.vram_gb == 64.0
    assert gpu.count == 1
    profile = HardwareProfile(
        hostname="mac", os="darwin", arch="arm64", ram_gb=64.0,
        gpu_vendor=gpu.vendor, gpu_model=gpu.model, vram_gb=gpu.vram_gb, gpu_count=gpu.count,
    )
    assert evaluate("@vram>=16g", profile) is True
    assert evaluate("@gpu", profile) is False
    assert evaluate("@gpu", profile, capabilities=["@gpu"]) is True


# 8.3 Headless/SSH detection completeness -------------------------------------
def test_headless_ssh_on_darwin_and_device_cache_rederives_ssh(
    tmp_path: Path, monkeypatch
) -> None:
    assert detect_headless("darwin", {"SSH_CONNECTION": "1 2 3 4"}) is True
    assert detect_headless("darwin", {}) is False
    assert detect_headless("windows", {"SSH_TTY": "/dev/pts/0"}) is True

    db_path = tmp_path / "index.db"
    conn = storage_db.connect(db_path)
    storage_db.init_schema(conn)
    prof = HardwareProfile(
        hostname="mac", os="darwin", arch="arm64", ram_gb=32.0, gpu_count=1
    )
    storage_db.save_device_cache(conn, prof, "mac")

    monkeypatch.setenv("SSH_CONNECTION", "10.0.0.1 1234 10.0.0.2 22")
    loaded = storage_db.load_device_cache(conn)
    conn.close()
    assert loaded is not None
    assert loaded[0].is_ssh is True
    assert loaded[0].gpu_count == 1


# 8.4 Non-origin remotes ------------------------------------------------------
def test_non_origin_remote_resolution_and_shadow_sync(tmp_path: Path) -> None:
    upstream = tmp_path / "upstream.git"
    subprocess.run(["git", "init", "-q", "--bare", str(upstream)], check=True)

    repo = tmp_path / "repo"
    _init_git(repo)
    _git(repo, "remote", "add", "upstream", str(upstream))
    (repo / "README.md").write_text("hi\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "init")
    _git(repo, "push", "-u", "upstream", "HEAD")

    assert resolve_remote(repo) == "upstream"
    assert _hug(repo, "--device", "ws", "init", "--shadow", "--no-ui").exit_code == 0
    assert _hug(repo, "add", "upstream shadow task").exit_code == 0
    res = _hug(repo, "sync")
    assert res.exit_code == 0, res.output
    ref = subprocess.run(
        ["git", "-C", str(upstream), "rev-parse", "refs/huginn/main"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert ref


# 8.5 Nested .gitignore files -------------------------------------------------
def test_scanner_respects_nested_gitignore(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text("*.log\n", encoding="utf-8")
    fe = tmp_path / "frontend"
    (fe / "dist").mkdir(parents=True)
    (fe / ".gitignore").write_text("dist/\n", encoding="utf-8")
    (fe / "dist" / "bundle.js").write_text("console.log(1)\n", encoding="utf-8")
    (fe / "app.ts").write_text("export {}\n", encoding="utf-8")
    (tmp_path / "debug.log").write_text("x\n", encoding="utf-8")

    entries = collect_entries(tmp_path)
    assert "frontend/app.ts" in entries
    assert "debug.log" not in entries
    assert "frontend/dist/bundle.js" not in entries


# 8.6 Runnable tasks (huginn run) ---------------------------------------------
def test_runnable_task_predicate_guard_and_execution(tmp_path: Path, monkeypatch) -> None:
    repo = tmp_path / "repo"
    _init_git(repo)
    assert _hug(repo, "--device", "laptop", "init", "--no-ui").exit_code == 0

    py = sys.executable
    assert _hug(
        repo, "add", "ok task", "--cmd", f'"{py}" -c "print(42)"'
    ).exit_code == 0
    assert _hug(
        repo, "add", "fail task", "--cmd", f'"{py}" -c "import sys; sys.exit(7)"'
    ).exit_code == 0
    assert _hug(
        repo, "add", "gpu task", "--device", "@gpu", "--cmd", f'"{py}" -c "print(1)"'
    ).exit_code == 0

    # Dry-run succeeds for ok task.
    dry = _hug(repo, "run", "1", "--dry-run")
    assert dry.exit_code == 0, dry.output
    assert "runnable" in dry.output

    # Execute ok task -> exit 0.
    ok_res = _hug(repo, "run", "1")
    assert ok_res.exit_code == 0, ok_res.output

    # Execute failing task -> propagates exit code 7.
    fail_res = _hug(repo, "run", "2")
    assert fail_res.exit_code == 7

    # Mock no-GPU profile -> @gpu task refused naming predicate.
    no_gpu = HardwareProfile(hostname="laptop", os="linux", arch="x86_64", ram_gb=16.0)
    monkeypatch.setattr(
        "huginn.cli.commands.tasks.current_profile",
        lambda paths, state, data: (no_gpu, "laptop"),
    )
    blocked = _hug(repo, "run", "3")
    assert blocked.exit_code == 1
    assert "@gpu" in blocked.output
