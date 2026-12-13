"""Safe, idempotent registration of __tasks__/ in .git/info/exclude (NFR-2)."""

from __future__ import annotations

from pathlib import Path

EXCLUDE_PATTERNS = ("__tasks__", "__tasks__/", "__tasks__/*")


def git_dir(repo_root: Path) -> Path | None:
    dot_git = Path(repo_root) / ".git"
    if dot_git.is_dir():
        return dot_git
    if dot_git.is_file():  # git worktree: "gitdir: <path>"
        for line in dot_git.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("gitdir:"):
                target = Path(line.split(":", 1)[1].strip())
                return target if target.is_absolute() else (Path(repo_root) / target)
    return None


def exclude_path(repo_root: Path) -> Path | None:
    from huginn.git.repo import run_git

    root = Path(repo_root)
    git_out = run_git(root, ["rev-parse", "--git-path", "info/exclude"])
    if git_out and git_out.strip():
        candidate = Path(git_out.strip())
        return candidate if candidate.is_absolute() else (root / candidate)
    directory = git_dir(root)
    if directory is None:
        return None
    commondir = directory / "commondir"
    if commondir.is_file():
        rel = commondir.read_text(encoding="utf-8", errors="replace").strip()
        if rel:
            base = Path(rel)
            common = base if base.is_absolute() else (directory / base).resolve()
            return common / "info" / "exclude"
    return directory / "info" / "exclude"


def is_excluded(repo_root: Path) -> bool:
    path = exclude_path(repo_root)
    if path is None or not path.is_file():
        return False
    lines = {ln.strip() for ln in path.read_text(encoding="utf-8", errors="replace").splitlines()}
    return any(p in lines for p in EXCLUDE_PATTERNS)


def ensure_excluded(repo_root: Path) -> bool:
    """Append `__tasks__/` once. Returns True when the file was changed."""
    path = exclude_path(repo_root)
    if path is None:
        return False
    if is_excluded(repo_root):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    prefix = ""
    if path.is_file() and path.stat().st_size > 0:
        existing = path.read_bytes()
        if not existing.endswith(b"\n"):
            prefix = "\n"
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(f"{prefix}__tasks__/\n")
    return True
