"""Minimal git wrapper: branch + dirty files, short timeouts, never raises."""

from __future__ import annotations

import subprocess
from pathlib import Path


def run_git(root: Path, args: list[str], timeout: float = 2.0) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, timeout=timeout, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def is_git_repo(root: Path) -> bool:
    return run_git(root, ["rev-parse", "--git-dir"]) is not None


def current_branch(root: Path) -> str | None:
    branch = run_git(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    if branch and branch.strip() and branch.strip() != "HEAD":
        return branch.strip()
    # Unborn branch (fresh repo, no commits yet): symbolic-ref still works.
    symbolic = run_git(root, ["symbolic-ref", "--short", "HEAD"])
    if symbolic and symbolic.strip():
        return symbolic.strip()
    sha = run_git(root, ["rev-parse", "--short", "HEAD"])
    return sha.strip() if sha and sha.strip() else None


def dirty_files(root: Path) -> list[str]:
    out = run_git(root, ["status", "--porcelain"])
    if not out:
        return []
    files: list[str] = []
    for line in out.splitlines():
        path = line[3:].strip() if len(line) > 3 else line.strip()
        if " -> " in path:  # rename "old -> new"
            path = path.rsplit(" -> ", 1)[1]
        if path:
            files.append(path)
    return files
