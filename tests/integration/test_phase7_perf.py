"""Tests for Phase 7 performance fixes (7.2 - 7.6)."""

from __future__ import annotations

import subprocess
from pathlib import Path

from huginn.cli.commands.init import detect_stack
from huginn.core.config import WorkspacePaths
from huginn.core.manifest import Manifest
from huginn.git import handoff as handoff_mod


def test_detect_stack_prunes_gitignored_dirs(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    ignored = tmp_path / "node_modules" / "pkg"
    ignored.mkdir(parents=True)
    # A .cu file inside an ignored directory must not trigger "cuda".
    (ignored / "kernel.cu").write_text("// ignored\n", encoding="utf-8")
    assert "cuda" not in detect_stack(tmp_path)

    # A non-ignored .cu file IS detected.
    src = tmp_path / "src"
    src.mkdir()
    (src / "real.cu").write_text("// real\n", encoding="utf-8")
    assert "cuda" in detect_stack(tmp_path)


def test_manifest_to_data_cache_and_single_pass_archive(tmp_path: Path) -> None:
    p = tmp_path / ".tasks"
    m = Manifest.create(p, "demo")
    d1 = m.to_data()
    d2 = m.to_data()
    assert d1 is d2  # cached snapshot reused

    for i in range(5):
        t = m.add_task(f"task {i}")
        if i % 2 == 0:
            m.set_task_status(t.id, "done")
    d3 = m.to_data()
    assert d3 is not d1
    assert len(d3.tasks) == 5

    archived = m.archive_done_tasks()
    assert len(archived) == 3
    assert len(m.tasks) == 2


def test_handoff_probes_hardware_at_most_once(tmp_path: Path, monkeypatch) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "A"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "a@example.com"], cwd=repo, check=True)

    paths = WorkspacePaths.for_root(repo)
    m = Manifest.create(paths.manifest_path, "demo", device_alias="ws")
    m.upsert_device("laptop", hostname="laptop")
    m.save()

    calls = 0
    real_probe = __import__("huginn.hardware.probe", fromlist=["probe_hardware"]).probe_hardware

    def counting_probe(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_probe(*args, **kwargs)

    monkeypatch.setattr("huginn.core.persist.probe_hardware", counting_probe)
    handoff_mod.perform_handoff(paths, target="laptop", summary="test", push=False)
    assert calls <= 1, f"expected at most 1 hardware probe, got {calls}"
