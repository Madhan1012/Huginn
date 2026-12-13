"""huginn add / start / done / list / edit / delete / archive."""

from __future__ import annotations

import typer

from huginn.cli.commands.common import (
    CliState,
    current_profile,
    emit,
    fail,
    filter_tasks,
    load_manifest,
    persist,
    resolve_paths,
    sort_tasks,
    state_from_ctx,
)
from huginn.core.ids import resolve_task_id
from huginn.core.manifest import ManifestValidationError
from huginn.core.persist import TASK_TEMPLATES as TEMPLATES
from huginn.core.predicates import runnable_here

TagOption = typer.Option([], "--tag", help="Tag (repeatable).")
SubtaskOption = typer.Option([], "--subtask", help="Subtask title (repeatable).")


def _task_dict(task) -> dict:
    return {
        "id": task.id, "title": task.title, "status": task.status,
        "device": task.device, "tags": list(task.tags), "file": task.file,
        "assignee": task.assignee, "priority": task.priority,
        "due": str(task.due) if task.due else None,
        "recurrence": task.recurrence,
        "cmd": task.cmd,
        "subtasks": [
            {"title": s.title, "done": s.done} for s in task.subtasks
        ],
    }


def resolve_ref(manifest, ref: str | None, *, prompt_label: str = "Task") -> str:
    """Resolve full/short IDs; prompt (TTY/CliRunner stdin) when omitted."""
    if ref is None:
        for t in manifest.tasks:
            typer.echo(f"  {t.id} [{t.status}] {t.title}")
        try:
            ref = typer.prompt(prompt_label)
        except typer.Abort:
            fail("no task selected")
            raise
    resolved = resolve_task_id((t.id for t in manifest.tasks), str(ref))
    if resolved is None:
        fail(f"no such task: {ref}")
    return resolved  # type: ignore[return-value]


def add_command(
    ctx: typer.Context,
    title: str | None = typer.Argument(None, help="Task title (quoted if multi-word)."),
    device: str | None = typer.Option(None, "--device", help="Predicate, e.g. @gpu."),
    tag: list[str] = TagOption,
    file: str | None = typer.Option(None, "--file", help="Repo-relative related file."),
    assignee: str | None = typer.Option(None, "--assignee", help="Owner device alias or name."),
    priority: str | None = typer.Option(None, "--priority", help="low | normal | high."),
    due: str | None = typer.Option(None, "--due", help="Due date YYYY-MM-DD."),
    every: str | None = typer.Option(None, "--every", help="day | week | month (recurring)."),
    template: str | None = typer.Option(None, "--template", help="bug | feature | research."),
    cmd: str | None = typer.Option(None, "--cmd", help="Shell command for `huginn run`."),
    subtask: list[str] = SubtaskOption,
) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    manifest = load_manifest(paths)
    if title is None:
        if state.json:
            fail("title is required (arguments are not prompted with --json)")
        try:
            title = typer.prompt("Task title")
        except typer.Abort:
            fail("no title given")
            raise
    final_tags = list(tag)
    final_subtasks = list(subtask)
    if template is not None:
        spec = TEMPLATES.get(template)
        if spec is None:
            fail(f"unknown template: {template} (bug|feature|research)")
            raise typer.Exit(code=1)
        for t in spec["tags"]:
            if t not in final_tags:
                final_tags.append(t)
        for s in spec["subtasks"]:
            if s not in final_subtasks:
                final_subtasks.append(s)
        if priority is None:
            priority = spec["priority"]
    try:
        task = manifest.add_task(
            title, device=device or "@any", tags=final_tags, file=file,
            assignee=assignee, priority=priority, due=due,
            recurrence=every, cmd=cmd, subtasks=final_subtasks or None,
        )
    except ManifestValidationError as exc:
        fail(str(exc))
        raise
    profile, alias = current_profile(paths, state, manifest.to_data())
    persist(paths, manifest, state, profile=profile, matched_alias=alias)
    emit(state, _task_dict(task), f"added {task.id}: {task.title}")


def _set_status(
    ctx: typer.Context, task_id: str | None, status: str, verb: str
) -> None:
    state: CliState = state_from_ctx(ctx)
    paths = resolve_paths(state)
    manifest = load_manifest(paths)
    resolved = resolve_ref(manifest, task_id)
    respawned = None
    if status == "done":
        task, respawned = manifest.mark_done_with_recurrence(resolved)
    else:
        task = manifest.set_task_status(resolved, status)
    profile, alias = current_profile(paths, state, manifest.to_data())
    persist(paths, manifest, state, profile=profile, matched_alias=alias)
    text = f"{verb} {task.id}: {task.title} [{task.status}]"
    payload = _task_dict(task)
    if respawned is not None:
        text += f"\nrespawned {respawned.id}: {respawned.title} (due {respawned.due})"
        payload["respawned"] = respawned.id
    emit(state, payload, text)


def start_command(
    ctx: typer.Context,
    task_id: str | None = typer.Argument(None, help="Task ID or short number, e.g. 1."),
) -> None:
    _set_status(ctx, task_id, "in_progress", "started")


def done_command(
    ctx: typer.Context,
    task_id: str | None = typer.Argument(None, help="Task ID or short number, e.g. 1."),
) -> None:
    _set_status(ctx, task_id, "done", "done")


def list_command(
    ctx: typer.Context,
    show_all: bool = typer.Option(False, "--all", help="Show tasks for all devices."),
    mine: bool = typer.Option(False, "--mine", help="Only tasks assigned to this device."),
    unassigned: bool = typer.Option(False, "--unassigned", help="Only tasks with no assignee."),
    overdue: bool = typer.Option(False, "--overdue", help="Only overdue (due < today, not done)."),
) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    manifest = load_manifest(paths)
    data = manifest.to_data()
    profile, alias = current_profile(paths, state, data)
    tasks = data.tasks if show_all else [
        t for t in data.tasks
        if runnable_here(t.device, profile, matched_alias=alias, devices=data.devices)
    ]
    tasks = filter_tasks(tasks, alias=alias, mine=mine, unassigned=unassigned, overdue=overdue)
    tasks = sort_tasks(tasks)
    lines = []
    for t in tasks:
        tags = f" [{','.join(t.tags)}]" if t.tags else ""
        file = f" ({t.file})" if t.file else ""
        extra = ""
        if t.assignee:
            extra += f" @{t.assignee}"
        if t.priority and t.priority != "normal":
            extra += f" !{t.priority}"
        if t.due:
            extra += f" due:{t.due.isoformat()}"
        lines.append(f"{t.id} [{t.status}] {t.device} {t.title}{tags}{file}{extra}")
    emit(state, {"tasks": [_task_dict(t) for t in tasks]}, "\n".join(lines) or "(no tasks)")


def edit_command(
    ctx: typer.Context,
    task_id: str = typer.Argument(..., help="Task ID or short number."),
    title: str | None = typer.Option(None, "--title"),
    device: str | None = typer.Option(None, "--device"),
    tag: list[str] = TagOption,
    file: str | None = typer.Option(None, "--file"),
    assignee: str | None = typer.Option(None, "--assignee"),
    clear_assignee: bool = typer.Option(False, "--clear-assignee"),
    priority: str | None = typer.Option(None, "--priority"),
    due: str | None = typer.Option(None, "--due"),
    clear_due: bool = typer.Option(False, "--clear-due"),
    status: str | None = typer.Option(None, "--status"),
    cmd: str | None = typer.Option(None, "--cmd"),
    clear_cmd: bool = typer.Option(False, "--clear-cmd"),
) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    manifest = load_manifest(paths)
    resolved = resolve_ref(manifest, task_id)
    changes: dict = {}
    if title is not None:
        changes["title"] = title
    if device is not None:
        changes["device"] = device
    if tag:
        changes["tags"] = list(tag)
    if file is not None:
        changes["file"] = file
    if clear_assignee:
        changes["assignee"] = None
    elif assignee is not None:
        changes["assignee"] = assignee
    if priority is not None:
        changes["priority"] = priority
    if clear_due:
        changes["due"] = None
    elif due is not None:
        changes["due"] = due
    if status is not None:
        changes["status"] = status
    if clear_cmd:
        changes["cmd"] = None
    elif cmd is not None:
        changes["cmd"] = cmd
    if not changes:
        fail("nothing to change - pass at least one --option")
    try:
        task = manifest.update_task(resolved, **changes)
    except ManifestValidationError as exc:
        fail(str(exc))
        raise
    profile, alias = current_profile(paths, state, manifest.to_data())
    persist(paths, manifest, state, profile=profile, matched_alias=alias)
    emit(state, _task_dict(task), f"edited {task.id}: {task.title}")


def delete_command(
    ctx: typer.Context,
    task_id: str = typer.Argument(..., help="Task ID or short number."),
    yes: bool = typer.Option(False, "--yes", help="Skip confirmation."),
) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    manifest = load_manifest(paths)
    resolved = resolve_ref(manifest, task_id)
    task = manifest.get_task(resolved)
    if not yes:
        try:
            confirmed = typer.confirm(f"Delete {resolved} ({task.title if task else ''})?")
        except typer.Abort:
            fail("cancelled")
            raise
        if not confirmed:
            fail("cancelled")
    try:
        removed = manifest.delete_task(resolved)
    except ManifestValidationError as exc:
        fail(str(exc))
        raise
    profile, alias = current_profile(paths, state, manifest.to_data())
    persist(paths, manifest, state, profile=profile, matched_alias=alias)
    emit(state, {"deleted": removed.id}, f"deleted {removed.id}: {removed.title}")


def archive_command(
    ctx: typer.Context,
    done_only: bool = typer.Option(True, "--done", help="Archive done tasks (only mode)."),
) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    manifest = load_manifest(paths)
    archived = manifest.archive_done_tasks()
    profile, alias = current_profile(paths, state, manifest.to_data())
    persist(paths, manifest, state, profile=profile, matched_alias=alias)
    emit(
        state,
        {"archived": [t.id for t in archived]},
        f"archived {len(archived)} done task(s)",
    )


def subtask_command(
    ctx: typer.Context,
    action: str = typer.Argument(..., help="add | done | list"),
    task_id: str = typer.Argument(..., help="Task ID or short number."),
    value: str = typer.Argument("", help="Subtask title (add) or 1-based index (done)."),
) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    manifest = load_manifest(paths)
    resolved = resolve_ref(manifest, task_id)
    try:
        if action == "add":
            if not value:
                fail("subtask title required: huginn subtask add <id> <title>")
            sub = manifest.add_subtask(resolved, value)
            text = f"added subtask to {resolved}: {sub.title}"
        elif action == "done":
            try:
                index = int(value)
            except ValueError:
                fail(f"subtask index must be a number, got {value!r}")
                raise
            sub = manifest.set_subtask_done(resolved, index)
            text = f"subtask {index} of {resolved} done: {sub.title}"
        elif action == "list":
            subtasks = manifest.get_task(resolved).subtasks  # type: ignore[union-attr]
            lines = [
                f"{i}. [{'x' if s.done else ' '}] {s.title}"
                for i, s in enumerate(subtasks, start=1)
            ]
            emit(state, {"id": resolved, "subtasks": [
                {"title": s.title, "done": s.done} for s in subtasks
            ]}, "\n".join(lines) or "(no subtasks)")
            return
        else:
            fail(f"unknown subtask action: {action} (add|done|list)")
            raise
    except ManifestValidationError as exc:
        fail(str(exc))
        raise
    profile, alias = current_profile(paths, state, manifest.to_data())
    persist(paths, manifest, state, profile=profile, matched_alias=alias)
    emit(state, {"id": resolved, "subtasks": [
        {"title": s.title, "done": s.done}
        for s in manifest.get_task(resolved).subtasks  # type: ignore[union-attr]
    ]}, text)


def run_command(
    ctx: typer.Context,
    task_id: str = typer.Argument(..., help="Task ID or short number."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print command & predicate verdict."),
) -> None:
    import subprocess

    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    manifest = load_manifest(paths)
    resolved = resolve_ref(manifest, task_id)
    task = manifest.get_task(resolved)
    assert task is not None
    if not task.cmd:
        fail(f"task {task.id} has no `cmd` configured (set one with --cmd)")
    data = manifest.to_data()
    profile, alias = current_profile(paths, state, data)
    ok = runnable_here(task.device, profile, matched_alias=alias, devices=data.devices)
    if dry_run:
        payload = {
            "id": task.id,
            "cmd": task.cmd,
            "device": task.device,
            "runnable_here": ok,
        }
        verdict = "runnable" if ok else f"blocked (predicate {task.device} does not match)"
        emit(state, payload, f"{task.id} [{verdict}]: {task.cmd}")
        return
    if not ok:
        fail(
            f"task {task.id} requires {task.device}, which does not match this device "
            f"({alias or profile.hostname})"
        )
    proc = subprocess.run(task.cmd, shell=True, cwd=str(paths.repo_root), check=False)
    if proc.returncode != 0:
        raise typer.Exit(code=proc.returncode)
