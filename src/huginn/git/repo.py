"""Minimal git wrapper: branch + dirty files, short timeouts, never raises."""

from __future__ import annotations

import subprocess
from pathlib import Path


def run_git(
    root: Path,
    args: list[str],
    timeout: float = 2.0,
    env: dict[str, str] | None = None,
) -> str | None:
    import os

    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, timeout=timeout, check=False,
            env={**os.environ, **env} if env else None,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def run_git_bytes(
    root: Path,
    args: list[str],
    timeout: float = 2.0,
    env: dict[str, str] | None = None,
) -> bytes | None:
    import os

    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=False, timeout=timeout, check=False,
            env={**os.environ, **env} if env else None,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def git_ok(
    root: Path,
    args: list[str],
    env: dict[str, str] | None = None,
    timeout: float = 2.0,
) -> bool:
    return run_git(root, args, env=env, timeout=timeout) is not None


def git_add(root: Path, paths: list[str]) -> bool:
    return git_ok(root, ["add", "--", *paths])


def git_commit(root: Path, message: str) -> bool:
    return git_ok(root, ["commit", "-m", message])


def git_has_staged_changes(root: Path) -> bool:
    return run_git(root, ["diff", "--cached", "--quiet"]) is None


def resolve_remote(root: Path, configured: str | None = None) -> str:
    """Resolve git remote: explicit > global config > branch upstream > origin."""
    if configured:
        return configured
    from huginn.core.user_config import get_config

    cfg_remote = get_config("remote")
    if cfg_remote:
        return cfg_remote
    upstream = git_upstream(root)
    if upstream and "/" in upstream:
        return upstream.split("/", 1)[0]
    remotes = (run_git(root, ["remote"]) or "").split()
    if "origin" in remotes:
        return "origin"
    if len(remotes) == 1:
        return remotes[0]
    return "origin"


def git_push(
    root: Path,
    refspec: str,
    set_upstream: bool = False,
    remote: str | None = None,
) -> bool:
    target_remote = resolve_remote(root, remote)
    args = ["push"]
    if set_upstream:
        args.append("-u")
    args += [target_remote, refspec]
    return git_ok(root, args, timeout=15.0)


def git_pull_rebase(root: Path) -> bool:
    return git_ok(root, ["pull", "--rebase"], timeout=15.0)


def git_checkout(root: Path, branch: str) -> bool:
    return git_ok(root, ["checkout", branch], timeout=10.0)


def git_has_remote(root: Path, name: str | None = None) -> bool:
    target = resolve_remote(root, name)
    out = run_git(root, ["remote"])
    return bool(out and target in out.split())


def git_upstream(root: Path) -> str | None:
    out = run_git(root, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"])
    return out.strip() if out and out.strip() else None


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
