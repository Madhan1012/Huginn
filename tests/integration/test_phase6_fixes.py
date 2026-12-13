"""Regression tests for Phase 6 correctness fixes (6.1 - 6.7)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from typer.testing import CliRunner

from huginn.cli.app import app
from huginn.core.config import WorkspacePaths
from huginn.core.manifest import Manifest
from huginn.git.merge_driver import merge_manifests
from huginn.git.shadow import commit_shadow, materialize
from huginn.storage.exclude import ensure_excluded

runner = CliRunner()
_PY_PARENT = Path(sys.executable).parent
CONSOLE = next(
    (p for p in (_PY_PARENT / "huginn", _PY_PARENT / "huginn.exe",
                 _PY_PARENT / "Scripts" / "huginn.exe")
     if p.exists()),
    _PY_PARENT / "huginn",
)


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


# 6.1 Shadow binary assets corrupted ------------------------------------------
def test_shadow_binary_assets_roundtrip_exact(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git(repo)
    assert _hug(repo, "--device", "ws", "init", "--shadow", "--no-ui").exit_code == 0

    paths = WorkspacePaths.for_root(repo, storage_mode="shadow")
    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe\x80\x81\x00\x01\r\n\xff"
    asset_file = paths.assets_dir / "20261212-deadbeef.png"
    asset_file.parent.mkdir(parents=True, exist_ok=True)
    asset_file.write_bytes(png_bytes)

    commit_shadow(paths, "huginn: add binary asset")
    # Remove local asset and re-materialize from refs/huginn/main.
    asset_file.unlink()
    assert not asset_file.exists()
    assert materialize(paths)
    assert asset_file.read_bytes() == png_bytes


# 6.2 Shadow merge commit breaks subsequent pushes ----------------------------
def test_shadow_merge_pushes_cleanly_from_both_clones(tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)

    a = tmp_path / "clone-a"
    _init_git(a, "A", "a@example.com")
    _git(a, "remote", "add", "origin", str(origin))
    assert _hug(a, "--device", "ws", "init", "--shadow", "--no-ui").exit_code == 0
    assert _hug(a, "add", "base").exit_code == 0
    assert _hug(a, "sync").exit_code == 0

    b = tmp_path / "clone-b"
    subprocess.run(["git", "clone", "-q", str(origin), str(b)], check=True)
    _git(b, "config", "user.name", "B")
    _git(b, "config", "user.email", "b@example.com")
    assert _hug(b, "--device", "laptop", "init", "--shadow", "--no-ui").exit_code == 0
    assert _hug(b, "resume").exit_code == 0

    # Diverge offline on both clones.
    assert _hug(a, "add", "from-a").exit_code == 0
    assert _hug(b, "add", "from-b").exit_code == 0
    assert _hug(a, "sync").exit_code == 0
    # Clone B auto-merges into a 2-parent merge commit.
    res_b1 = _hug(b, "sync")
    assert res_b1.exit_code == 0, res_b1.output
    parents = _git(b, "rev-list", "--parents", "-n", "1", "refs/huginn/main").strip().split()
    assert len(parents) == 3, f"expected 2-parent merge commit, got {parents}"

    # Next sync from B pushes the merged commit cleanly (fast-forward on origin).
    res_b2 = _hug(b, "sync")
    assert res_b2.exit_code == 0, res_b2.output

    # Clone A pulls the merged result cleanly and sees both tasks.
    res_a = _hug(a, "sync")
    assert res_a.exit_code == 0, res_a.output
    titles_a = [
        t.title for t in Manifest.load(a / "__tasks__" / "shadow" / ".tasks").to_data().tasks
    ]
    assert {"base", "from-a", "from-b"} <= set(titles_a)


# 6.3 Working-tree handoff fails when .tasks.assets/ is absent ----------------
def test_handoff_succeeds_without_assets_dir(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git(repo)
    assert _hug(repo, "--device", "ws", "init", "--no-ui").exit_code == 0
    assert _hug(repo, "--device", "laptop", "init", "--no-ui").exit_code == 0
    assets = repo / ".tasks.assets"
    if assets.exists():
        assets.rmdir()
    assert not assets.exists()

    res = _hug(repo, "handoff", "--to", "laptop", "-m", "no assets dir", "--no-push")
    assert res.exit_code == 0, res.output
    log = _git(repo, "log", "-1", "--pretty=%s")
    assert "handoff to laptop" in log


# 6.4 Fast-path status preserves priority/due/assignee & sort order -----------
def test_fast_status_preserves_priority_due_assignee(tmp_path: Path) -> None:
    if not CONSOLE.exists():
        return
    repo = tmp_path / "repo"
    _init_git(repo)
    assert _hug(repo, "--device", "ws", "init", "--no-ui").exit_code == 0
    assert _hug(repo, "add", "low task", "--priority", "low", "--due", "2026-12-30").exit_code == 0
    assert _hug(
        repo, "add", "high task", "--priority", "high", "--due", "2026-12-15", "--assignee", "ws"
    ).exit_code == 0

    fast_out = subprocess.run(
        [str(CONSOLE), "--repo", str(repo), "--json", "status"],
        capture_output=True, text=True, check=True,
    ).stdout
    slow_out = subprocess.run(
        [sys.executable, "-m", "huginn.cli.app", "--repo", str(repo), "--json", "status"],
        capture_output=True, text=True, check=True,
    ).stdout
    fast_data = json.loads(fast_out)
    slow_data = json.loads(slow_out)
    assert fast_data == slow_data
    assert [t["title"] for t in fast_data["tasks"]] == ["high task", "low task"]
    assert fast_data["tasks"][0]["priority"] == "high"
    assert fast_data["tasks"][0]["due"] == "2026-12-15"
    assert fast_data["tasks"][0]["assignee"] == "ws"


# 6.5 Fast path honors global config device + built-in aliases ----------------
def test_fast_path_honors_config_device_and_builtin_aliases(tmp_path: Path) -> None:
    if not CONSOLE.exists():
        return
    repo = tmp_path / "repo"
    _init_git(repo)
    assert _hug(repo, "--device", "gpu-box", "init", "--no-ui").exit_code == 0
    assert _hug(repo, "--device", "laptop", "init", "--no-ui").exit_code == 0
    assert _hug(repo, "add", "gpu only", "--device", "@gpu-box").exit_code == 0

    xdg = tmp_path / "xdg"
    cfg_dir = xdg / "huginn"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "config.toml").write_text('device = "gpu-box"\n', encoding="utf-8")
    env = {**os.environ, "XDG_CONFIG_HOME": str(xdg)}

    out = subprocess.run(
        [str(CONSOLE), "--repo", str(repo), "--json", "st"],
        capture_output=True, text=True, check=True, env=env,
    ).stdout
    payload = json.loads(out)
    assert payload["device"] == "gpu-box"
    assert [t["title"] for t in payload["tasks"]] == ["gpu only"]


# 6.6 Merge driver: recurrence edit + status on additions ---------------------
def test_merge_driver_recurrence_and_added_status(tmp_path: Path) -> None:
    p = tmp_path / ".tasks"
    base_m = Manifest.create(p, "demo")
    base_m.add_task("recurring task", recurrence="week")
    base_text = base_m.render()

    cur_m = Manifest.load(base_m.save())
    cur_text = cur_m.render()

    oth_m = Manifest.load(p)
    oth_m.update_task("tsk-01", recurrence="day")
    t2 = oth_m.add_task("started on other")
    oth_m.set_task_status(t2.id, "in_progress")
    t3 = oth_m.add_task("finished on other")
    oth_m.set_task_status(t3.id, "done")
    oth_text = oth_m.render()

    ok, merged_text, conflicts = merge_manifests(base_text, cur_text, oth_text)
    assert ok, conflicts
    out_path = tmp_path / "merged.tasks"
    out_path.write_text(merged_text, encoding="utf-8")
    data = Manifest.load(out_path).to_data()
    by_title = {t.title: t for t in data.tasks}
    assert by_title["recurring task"].recurrence == "day"
    assert by_title["started on other"].status == "in_progress"
    assert by_title["finished on other"].status == "done"


# 6.7 Git worktrees exclude __tasks__/ ----------------------------------------
def test_worktree_excludes_tasks_cache(tmp_path: Path) -> None:
    main_repo = tmp_path / "main"
    _init_git(main_repo)
    (main_repo / "README.md").write_text("hi\n", encoding="utf-8")
    _git(main_repo, "add", "README.md")
    _git(main_repo, "commit", "-m", "initial")

    wt = tmp_path / "wt-feature"
    _git(main_repo, "worktree", "add", "-q", "-b", "feature", str(wt))
    ensure_excluded(wt)
    (wt / "__tasks__").mkdir(exist_ok=True)
    (wt / "__tasks__" / "index.db").write_text("x", encoding="utf-8")

    status = _git(wt, "status", "--porcelain")
    assert "__tasks__" not in status
