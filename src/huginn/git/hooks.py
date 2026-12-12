"""Idempotent post-checkout hook management (Milestone 3.3).

The managed block is fenced between markers so install/uninstall never
touch hook content the user wrote themselves.
"""

from __future__ import annotations

import re
from pathlib import Path

from huginn.storage.exclude import git_dir

BEGIN = "# >>> huginn >>>"
END = "# <<< huginn <<<"
BLOCK = (
    f"{BEGIN}\n"
    "# huginn: print project status after checkout\n"
    "huginn status --brief || true\n"
    f"{END}\n"
)
_BLOCK_RE = re.compile(rf"^{re.escape(BEGIN)}\n.*?^{re.escape(END)}\n?", re.M | re.S)


class HookError(RuntimeError):
    pass


def hook_path(repo_root: Path) -> Path:
    directory = git_dir(repo_root)
    if directory is None:
        raise HookError("not a git repository - no .git/hooks directory")
    return directory / "hooks" / "post-checkout"


def install_hook(repo_root: Path) -> bool:
    """Install/update the huginn block. Returns True when the file changed."""
    path = hook_path(repo_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text(encoding="utf-8") if path.is_file() else ""
    if BEGIN in existing:
        updated = _BLOCK_RE.sub(BLOCK, existing)
        if not updated.endswith("\n"):
            updated += "\n"
    else:
        prefix = existing
        if prefix and not prefix.endswith("\n"):
            prefix += "\n"
        updated = prefix + BLOCK
    changed = updated != existing
    if changed:
        path.write_text(updated, encoding="utf-8", newline="\n")
    path.chmod(0o755)
    return changed


def uninstall_hook(repo_root: Path) -> bool:
    """Remove only the huginn block. Returns True when the file changed."""
    path = hook_path(repo_root)
    if not path.is_file():
        return False
    existing = path.read_text(encoding="utf-8")
    if BEGIN not in existing:
        return False
    updated = _BLOCK_RE.sub("", existing)
    if updated.strip() == "":
        path.unlink()
    else:
        path.write_text(updated, encoding="utf-8", newline="\n")
        path.chmod(0o755)
    return True


def is_installed(repo_root: Path) -> bool:
    try:
        path = hook_path(repo_root)
    except HookError:
        return False
    return path.is_file() and BEGIN in path.read_text(encoding="utf-8", errors="replace")
