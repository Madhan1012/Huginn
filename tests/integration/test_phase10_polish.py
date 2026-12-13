"""Tests for Phase 10 polish items (multi-level undo + index refresh)."""

from __future__ import annotations

import subprocess
from pathlib import Path

from typer.testing import CliRunner

from huginn.cli.app import app
from huginn.core.config import WorkspacePaths
from huginn.core.fast_status import load_fast_view

runner = CliRunner()


def _hug(repo: Path, *args: str):
    return runner.invoke(app, ["--repo", str(repo), *args])


def test_multilevel_undo_and_index_refresh(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    assert _hug(repo, "init", "--no-ui").exit_code == 0

    assert _hug(repo, "add", "first").exit_code == 0
    assert _hug(repo, "add", "second").exit_code == 0
    assert _hug(repo, "add", "third").exit_code == 0

    # Undo twice in a row (multi-level stack) and verify SQLite fast view stays warm.
    assert _hug(repo, "undo").exit_code == 0
    paths = WorkspacePaths.for_root(repo)
    view1 = load_fast_view(paths)
    assert view1 is not None
    assert [t.title for t in view1.tasks] == ["first", "second"]

    assert _hug(repo, "undo").exit_code == 0
    view2 = load_fast_view(paths)
    assert view2 is not None
    assert [t.title for t in view2.tasks] == ["first"]

    assert _hug(repo, "undo").exit_code == 0
    view3 = load_fast_view(paths)
    assert view3 is not None
    assert view3.tasks == []

    # Stack is now empty -> clean error.
    empty = _hug(repo, "undo")
    assert empty.exit_code == 1
    assert "nothing to undo" in empty.output
