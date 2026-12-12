"""huginn assign/claim/release/comment(s)/activity/report + hook (3.3/3.6)."""

from __future__ import annotations

from datetime import UTC, datetime

import typer

from huginn.cli.commands.common import (
    CliState,
    current_profile,
    emit,
    fail,
    load_manifest,
    persist,
    resolve_paths,
    state_from_ctx,
)
from huginn.cli.commands.tasks import resolve_ref
from huginn.core.manifest import ManifestValidationError
from huginn.git.hooks import HookError, install_hook, uninstall_hook
from huginn.git.repo import is_git_repo, run_git
from huginn.storage import db as storage_db


def _actor(ctx: typer.Context, paths, state: CliState) -> tuple[str, str | None]:
    """(author label, device alias) for the current invocation."""
    manifest = load_manifest(paths)
    _profile, alias = current_profile(paths, state, manifest.to_data())
    return alias or _profile.hostname, alias


def _mutate(ctx, task_id: str | None, fn, verb: str) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    manifest = load_manifest(paths)
    resolved = resolve_ref(manifest, task_id)
    result = fn(manifest, resolved, paths, state)
    profile, alias = current_profile(paths, state, manifest.to_data())
    persist(paths, manifest, state, profile=profile, matched_alias=alias)
    emit(state, result[0], result[1])


def assign_command(
    ctx: typer.Context,
    task_id: str = typer.Argument(...),
    to: str = typer.Option(..., "--to", help="Device alias or owner name."),
) -> None:
    def do(manifest, resolved, _paths, _state):
        task = manifest.update_task(resolved, assignee=to)
        return {"id": task.id, "assignee": task.assignee}, f"assigned {task.id} -> {to}"

    _mutate(ctx, task_id, do, "assigned")


def claim_command(ctx: typer.Context, task_id: str = typer.Argument(...)) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    manifest0 = load_manifest(paths)
    resolved = resolve_ref(manifest0, task_id)
    author, alias = _actor(ctx, paths, state)
    existing = manifest0.get_task(resolved)
    warning = ""
    if existing and existing.assignee and existing.assignee != author:
        warning = f"warning: {resolved} was claimed by {existing.assignee}\n"
    task = manifest0.update_task(resolved, assignee=author, status="in_progress")
    profile, _a = current_profile(paths, state, manifest0.to_data())
    persist(paths, manifest0, state, profile=profile, matched_alias=alias)
    emit(
        state,
        {"id": task.id, "assignee": task.assignee, "status": task.status},
        f"{warning}claimed {task.id} as {author}",
    )


def release_command(ctx: typer.Context, task_id: str = typer.Argument(...)) -> None:
    def do(manifest, resolved, _paths, _state):
        task = manifest.update_task(resolved, assignee=None)
        return {"id": task.id, "assignee": None}, f"released {task.id}"

    _mutate(ctx, task_id, do, "released")


def comment_command(
    ctx: typer.Context,
    task_id: str = typer.Argument(...),
    text: str = typer.Argument(..., help="Comment text (quote for multi-word)."),
) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    manifest = load_manifest(paths)
    resolved = resolve_ref(manifest, task_id)
    author, alias = _actor(ctx, paths, state)
    try:
        comment = manifest.add_comment(resolved, author, text)
    except ManifestValidationError as exc:
        fail(str(exc))
        raise
    profile, _a = current_profile(paths, state, manifest.to_data())
    persist(paths, manifest, state, profile=profile, matched_alias=alias)
    emit(
        state,
        {"id": resolved, "author": author, "text": text},
        f"commented on {resolved} as {author}: {comment.text}",
    )


def comments_command(ctx: typer.Context, task_id: str = typer.Argument(...)) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    manifest = load_manifest(paths)
    resolved = resolve_ref(manifest, task_id)
    task = manifest.get_task(resolved)
    assert task is not None
    lines = [
        f"{c.author} @ {c.created_at}: {c.text}" for c in task.comments
    ]
    emit(
        state,
        {"id": resolved, "comments": [
            {"author": c.author, "text": c.text,
             "created_at": str(c.created_at) if c.created_at else None}
            for c in task.comments
        ]},
        "\n".join(lines) or "(no comments)",
    )


def _git_log_entries(paths, since: str | None) -> list[dict]:
    if paths.is_shadow:
        target = "refs/huginn/main"
        args = ["log", "--date=iso", "--format=%H%x09%an%x09%ad%x09%s"]
        if since:
            args.append(f"{since}..{target}")
        else:
            args.append(target)
    else:
        args = ["log", "--follow", "--date=iso", "--format=%H%x09%an%x09%ad%x09%s"]
        if since:
            args.append(f"{since}..HEAD")
        args += ["--", ".tasks"]
    out = run_git(paths.repo_root, args, timeout=10.0)
    if not out:
        return []
    entries = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) == 4:
            entries.append({
                "hash": parts[0][:12], "author": parts[1],
                "date": parts[2], "subject": parts[3],
            })
    return entries


def activity_command(
    ctx: typer.Context,
    since: str | None = typer.Option(None, "--since", help="Git ref to start from (exclusive)."),
) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    if not is_git_repo(paths.repo_root):
        fail("not a git repository - activity reads .tasks history from git")
    entries = _git_log_entries(paths, since)
    if entries and paths.db_path.is_file():
        conn = storage_db.connect(paths.db_path)
        try:
            storage_db.init_schema(conn)
            with conn:
                storage_db.set_meta(
                    conn, "activity_last_seen", datetime.now(UTC).isoformat()
                )
        finally:
            conn.close()
    lines = [f"{e['hash']} {e['date']} {e['author']}: {e['subject']}" for e in entries]
    emit(state, {"entries": entries}, "\n".join(lines) or "(no .tasks history yet)")


def report_command(
    ctx: typer.Context,
    week: bool = typer.Option(False, "--week", help="Include commits from the last 7 days."),
    since: str | None = typer.Option(None, "--since", help="Git ref for the commit section."),
) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    data = load_manifest(paths).to_data()
    groups: dict[str, dict] = {}
    for t in data.tasks:
        key = t.assignee or "(unassigned)"
        bucket = groups.setdefault(
            key, {"todo": 0, "in_progress": 0, "done": 0, "titles": []}
        )
        bucket[t.status] += 1
        bucket["titles"].append(f"{t.id} [{t.status}] {t.title}")
    lines = [f"report: {data.project.name}"]
    for owner in sorted(groups):
        b = groups[owner]
        lines.append(
            f"{owner}: {b['todo']} todo, {b['in_progress']} in progress, {b['done']} done"
        )
        lines.extend(f"  {title}" for title in b["titles"])
    commits: list[str] = []
    if week or since:
        args = ["log", "--oneline"]
        if week:
            args.append("--since=7 days ago")
        if since:
            args.append(f"{since}..HEAD")
        if not paths.is_shadow:
            args += ["--", ".tasks"]
        else:
            args.append("refs/huginn/main")
        out = run_git(paths.repo_root, args, timeout=10.0)
        if out:
            commits = out.splitlines()
            lines.append("recent commits touching .tasks:")
            lines.extend(f"  {c}" for c in commits)
    emit(state, {"groups": groups, "commits": commits}, "\n".join(lines))


def hook_command(
    ctx: typer.Context,
    action: str = typer.Argument(..., help="install | uninstall"),
) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    try:
        if action == "install":
            changed = install_hook(paths.repo_root)
            msg = "hook installed" if changed else "hook already up to date"
        elif action == "uninstall":
            changed = uninstall_hook(paths.repo_root)
            msg = "hook removed" if changed else "no huginn hook found"
        else:
            fail(f"unknown hook action: {action} (install|uninstall)")
            raise
    except HookError as exc:
        fail(str(exc))
        raise
    emit(state, {"action": action, "changed": changed}, msg)
