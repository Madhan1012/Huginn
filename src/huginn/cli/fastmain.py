"""Lightweight console entry point (Milestone 5.2 latency fast path).

`huginn`/`hug` console scripts point here instead of the Typer app.
Warm-cache `status` (and --version) are served without importing Typer
(or pydantic, which Typer lazily imports on first invocation); every
other invocation delegates to the full Typer app unchanged. Any fast
path miss (stale cache, uninitialized repo, field filters, unknown
shapes) also delegates, so behavior is identical - just faster when hit.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

_VALUE_OPTIONS = {"--repo", "--device"}


def _parse_global(argv: list[str]):
    """Return (repo, device, json_flag, command, command_index, version_hit)."""
    repo = device = None
    json_flag = False
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "--version":
            return repo, device, json_flag, None, i, True
        if tok in _VALUE_OPTIONS:
            if i + 1 >= len(argv):
                return repo, device, json_flag, None, i, False
            if tok == "--repo":
                repo = argv[i + 1]
            else:
                device = argv[i + 1]
            i += 2
            continue
        if tok.startswith("--repo="):
            repo = tok.split("=", 1)[1]
            i += 1
            continue
        if tok.startswith("--device="):
            device = tok.split("=", 1)[1]
            i += 1
            continue
        if tok == "--json":
            json_flag = True
            i += 1
            continue
        if tok.startswith("-"):
            return repo, device, json_flag, None, i, False  # unknown: delegate
        return repo, device, json_flag, tok, i, False
    return repo, device, json_flag, None, i, False


def _parse_status_options(rest: list[str]):
    opts = {"all": False, "brief": False, "mine": False,
            "unassigned": False, "overdue": False, "json": False}
    for tok in rest:
        if tok == "--all":
            opts["all"] = True
        elif tok == "--brief":
            opts["brief"] = True
        elif tok == "--mine":
            opts["mine"] = True
        elif tok == "--unassigned":
            opts["unassigned"] = True
        elif tok == "--overdue":
            opts["overdue"] = True
        elif tok == "--json":
            opts["json"] = True
        else:
            return None  # unknown shape: delegate to Typer
    return opts


def _fast_branch(root: Path) -> str | None:
    """Branch name from .git/HEAD without spawning git (fast path only)."""
    dot_git = root / ".git"
    git_dir = dot_git
    try:
        if dot_git.is_file():  # worktree: "gitdir: <path>"
            for line in dot_git.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("gitdir:"):
                    target = Path(line.split(":", 1)[1].strip())
                    git_dir = target if target.is_absolute() else root / target
        head = (git_dir / "HEAD").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    if head.startswith("ref:"):
        return head.rsplit("/", 1)[-1] or None
    return None  # detached HEAD: delegate branch resolution to git below


def _render_fast_status(repo, device, opts) -> bool:
    """Serve warm status without Typer. False = delegate to Typer path."""
    from huginn.core.config import WorkspacePaths
    from huginn.core.fast_status import load_fast_view, sort_tasks

    paths = WorkspacePaths.discover(explicit=Path(repo) if repo else None)
    view = load_fast_view(paths, device)
    if view is None:
        return False
    profile = view.profile
    alias = view.alias
    branch = _fast_branch(paths.repo_root)
    if branch is None:
        from huginn.git.repo import current_branch

        branch = current_branch(paths.repo_root) or "not-a-repo"
    visible = (
        list(view.tasks) if opts["all"]
        else [t for t in view.tasks if view.runnable.get(t.id)]
    )
    visible = sort_tasks(visible)
    counts = {
        s: sum(1 for t in visible if t.status == s)
        for s in ("todo", "in_progress", "done")
    }
    next_task = next((t for t in visible if t.status != "done"), None)
    scope = "all" if opts["all"] else "this device"
    device_label = alias or "unmatched"
    handoff = view.handoff

    if opts["json"]:
        payload = {
            "project": view.project_name,
            "branch": branch,
            "storage_mode": paths.storage_mode,
            "device": device_label,
            "profile": {
                "hostname": profile.hostname, "os": profile.os, "arch": profile.arch,
                "ram_gb": profile.ram_gb, "gpu_vendor": profile.gpu_vendor,
                "gpu_model": profile.gpu_model, "vram_gb": profile.vram_gb,
                "is_headless": profile.is_headless, "is_ssh": profile.is_ssh,
            },
            "handoff": handoff,
            "mentions": [],
            "counts": counts,
            "tasks": [
                {"id": t.id, "title": t.title, "status": t.status,
                 "device": t.device, "tags": list(t.tags), "file": t.file,
                 "assignee": t.assignee, "priority": t.priority,
                 "due": str(t.due) if t.due else None,
                 "runnable_here": view.runnable.get(t.id, False)}
                for t in visible
            ],
        }
        print(json.dumps(payload, indent=2, default=str))
        return True

    if opts["brief"]:
        lines = [
            f"huginn: {view.project_name} @ {branch}",
            f"device: {device_label} - {profile.summary()}",
            f"tasks ({scope}): {counts['todo']} todo, "
            f"{counts['in_progress']} in progress, {counts['done']} done",
        ]
        if next_task is not None:
            lines.append(f"next: {next_task.id} {next_task.title}")
        if handoff is not None:
            arrow = f"{handoff['source_device']} -> {handoff['target_device']}"
            lines.append(f"handoff: {arrow}: {handoff['summary']}")
        print("\n".join(lines[:5]))
        return True

    lines = [
        f"project: {view.project_name} (storage: {paths.storage_mode})",
        f"branch: {branch}",
        f"device: {device_label} - {profile.summary()}",
    ]
    if handoff is not None:
        lines.append(
            f"handoff: {handoff['source_device']} -> {handoff['target_device']} "
            f"on {handoff['branch']}: {handoff['summary']}"
        )
    lines.append(
        f"tasks ({scope}): {counts['todo']} todo, "
        f"{counts['in_progress']} in progress, {counts['done']} done"
    )
    for t in visible:
        marker = " " if t.status == "done" else "*"
        age = ""
        if t.status == "in_progress" and t.updated_at is not None:
            try:
                age = f" ({(datetime.now(UTC) - t.updated_at).days}d)"
            except TypeError:
                age = ""
        lines.append(f" {marker} {t.id} [{t.status}] {t.device} {t.title}{age}")
    print("\n".join(lines))
    return True


def _try_fast(argv: list[str]) -> bool:
    repo, device, json_flag, command, cmd_index, version_hit = _parse_global(argv)
    if version_hit:
        from huginn import __version__

        print(f"huginn {__version__}")
        return True
    if command != "status":
        return False
    opts = _parse_status_options(argv[cmd_index + 1:])
    if opts is None:
        return False
    if opts["mine"] or opts["unassigned"] or opts["overdue"]:
        return False  # field filters need the manifest (Typer path)
    opts["json"] = opts["json"] or json_flag
    try:
        return _render_fast_status(repo, device, opts)
    except Exception:
        return False  # any surprise: delegate to the battle-tested path


def main() -> None:
    argv = sys.argv[1:]
    try:
        if _try_fast(argv):
            return
    except Exception:
        pass
    from huginn.cli.app import main as typer_main

    typer_main()


if __name__ == "__main__":
    main()
