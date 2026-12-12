"""huginn status [--all] [--brief] [--json via global flag].

Warm-cache fast path (§4.2): when the manifest fingerprint matches the
SQLite mirror, render from tasks_index/device_cache without reparsing
TOML. Falls back to a full manifest parse on any cache mismatch.
"""

from __future__ import annotations

import typer

from huginn.cli.commands.common import (
    CliState,
    current_profile,
    emit,
    filter_tasks,
    load_fast_view,
    load_manifest,
    resolve_paths,
    sort_tasks,
    state_from_ctx,
)
from huginn.core.predicates import runnable_here
from huginn.git.repo import current_branch


def status_command(
    ctx: typer.Context,
    show_all: bool = typer.Option(False, "--all", help="Show tasks for all devices."),
    brief: bool = typer.Option(False, "--brief", help="Compact 3-5 line summary (git hooks)."),
    mine: bool = typer.Option(False, "--mine", help="Only tasks assigned to this device."),
    unassigned: bool = typer.Option(False, "--unassigned", help="Only tasks with no assignee."),
    overdue: bool = typer.Option(False, "--overdue", help="Only overdue tasks."),
) -> None:
    state: CliState = state_from_ctx(ctx)
    paths = resolve_paths(state)
    branch = current_branch(paths.repo_root) or "not-a-repo"
    device_label = "unmatched"

    # assignee/priority/due live in the manifest, not tasks_index: the
    # field filters need the full parse path.
    fast = None if (mine or unassigned or overdue) else load_fast_view(paths, state)
    mention_hits: list[str] = []
    if fast is not None:
        project_name = fast.project_name
        profile = fast.profile
        alias = fast.alias
        here_map = fast.runnable
        handoff = fast.handoff
        all_tasks = fast.tasks
    else:
        manifest = load_manifest(paths)
        data = manifest.to_data()
        project_name = data.project.name
        profile, alias = current_profile(paths, state, data)
        all_tasks = data.tasks
        here_map = {
            t.id: runnable_here(t.device, profile, matched_alias=alias, devices=data.devices)
            for t in all_tasks
        }
        h = data.handoff
        handoff = (
            {"source_device": h.source_device, "target_device": h.target_device,
             "branch": h.branch, "summary": h.summary}
            if h is not None else None
        )
        if alias:
            needle = f"@{alias}"
            haystacks = [data.doc, *data.file_notes.values()]
            for t in data.tasks:
                haystacks.extend(c.text for c in t.comments)
            mention_hits = [
                line.strip() for text in haystacks for line in text.splitlines()
                if needle in line
            ]

    if alias:
        device_label = alias
    visible = all_tasks if show_all else [t for t in all_tasks if here_map.get(t.id)]
    visible = filter_tasks(
        visible, alias=alias, mine=mine, unassigned=unassigned, overdue=overdue
    )
    visible = sort_tasks(visible)
    counts = {
        s: sum(1 for t in visible if t.status == s)
        for s in ("todo", "in_progress", "done")
    }
    next_task = next((t for t in visible if t.status != "done"), None)
    scope = "all" if show_all else "this device"

    if state.json:
        emit(state, {
            "project": project_name,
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
            "mentions": mention_hits,
            "counts": counts,
            "tasks": [
                {"id": t.id, "title": t.title, "status": t.status,
                 "device": t.device, "tags": list(t.tags), "file": t.file,
                 "assignee": t.assignee, "priority": t.priority,
                 "due": str(t.due) if t.due else None,
                 "runnable_here": here_map.get(t.id, False)}
                for t in visible
            ],
        }, "")
        return

    if brief:
        lines = [
            f"huginn: {project_name} @ {branch}",
            f"device: {device_label} - {profile.summary()}",
            f"tasks ({scope}): {counts['todo']} todo, "
            f"{counts['in_progress']} in progress, {counts['done']} done",
        ]
        if next_task is not None:
            lines.append(f"next: {next_task.id} {next_task.title}")
        if handoff is not None:
            arrow = f"{handoff['source_device']} -> {handoff['target_device']}"
            lines.append(f"handoff: {arrow}: {handoff['summary']}")
        if mention_hits:
            lines.append(f"mentions: {len(mention_hits)} for @{alias}")
        typer.echo("\n".join(lines[:5]))
        return

    lines = [
        f"project: {project_name} (storage: {paths.storage_mode})",
        f"branch: {branch}",
        f"device: {device_label} - {profile.summary()}",
    ]
    if handoff is not None:
        lines.append(
            f"handoff: {handoff['source_device']} -> {handoff['target_device']} "
            f"on {handoff['branch']}: {handoff['summary']}"
        )
    if mention_hits:
        lines.append(f"mentions for @{alias}: {len(mention_hits)}")
        for hit in mention_hits[:3]:
            lines.append(f"  {hit}")
    lines.append(
        f"tasks ({scope}): {counts['todo']} todo, "
        f"{counts['in_progress']} in progress, {counts['done']} done"
    )
    for t in visible:
        marker = " " if t.status == "done" else "*"
        age = ""
        if t.status == "in_progress" and t.updated_at is not None:
            from datetime import UTC, datetime

            try:
                days = (datetime.now(UTC) - t.updated_at).days
                age = f" ({days}d)"
            except TypeError:
                age = ""
        lines.append(f" {marker} {t.id} [{t.status}] {t.device} {t.title}{age}")
    typer.echo("\n".join(lines))
