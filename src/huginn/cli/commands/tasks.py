"""huginn add / start / done / list."""

from __future__ import annotations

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
from huginn.core.manifest import ManifestValidationError
from huginn.core.predicates import runnable_here

TagOption = typer.Option([], "--tag", help="Tag (repeatable).")


def _task_dict(task) -> dict:
    return {
        "id": task.id, "title": task.title, "status": task.status,
        "device": task.device, "tags": list(task.tags), "file": task.file,
    }


def add_command(
    ctx: typer.Context,
    title: str = typer.Argument(..., help="Task title (quote for multi-word titles)."),
    device: str | None = typer.Option(None, "--device", help="Predicate, e.g. @gpu."),
    tag: list[str] = TagOption,
    file: str | None = typer.Option(None, "--file", help="Repo-relative related file."),
) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    manifest = load_manifest(paths)
    try:
        task = manifest.add_task(title, device=device or "@any", tags=list(tag), file=file)
    except ManifestValidationError as exc:
        fail(str(exc))
        raise
    profile, alias = current_profile(paths, state, manifest.to_data())
    persist(paths, manifest, state, profile=profile, matched_alias=alias)
    emit(state, _task_dict(task), f"added {task.id}: {task.title}")


def _set_status(ctx: typer.Context, task_id: str, status: str, verb: str) -> None:
    state: CliState = state_from_ctx(ctx)
    paths = resolve_paths(state)
    manifest = load_manifest(paths)
    if manifest.get_task(task_id) is None:
        fail(f"no such task: {task_id}")
    task = manifest.set_task_status(task_id, status)
    profile, alias = current_profile(paths, state, manifest.to_data())
    persist(paths, manifest, state, profile=profile, matched_alias=alias)
    emit(state, _task_dict(task), f"{verb} {task.id}: {task.title} [{task.status}]")


def start_command(ctx: typer.Context, task_id: str = typer.Argument(...)) -> None:
    _set_status(ctx, task_id, "in_progress", "started")


def done_command(ctx: typer.Context, task_id: str = typer.Argument(...)) -> None:
    _set_status(ctx, task_id, "done", "done")


def list_command(
    ctx: typer.Context,
    show_all: bool = typer.Option(False, "--all", help="Show tasks for all devices."),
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
    lines = []
    for t in tasks:
        tags = f" [{','.join(t.tags)}]" if t.tags else ""
        file = f" ({t.file})" if t.file else ""
        lines.append(f"{t.id} [{t.status}] {t.device} {t.title}{tags}{file}")
    emit(state, {"tasks": [_task_dict(t) for t in tasks]}, "\n".join(lines) or "(no tasks)")
