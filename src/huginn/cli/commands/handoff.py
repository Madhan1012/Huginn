"""huginn handoff / resume / sync CLI commands (Milestone 3.1)."""

from __future__ import annotations

import typer

from huginn.cli.commands.common import (
    CliState,
    current_profile,
    emit,
    fail,
    load_manifest,
    resolve_paths,
    state_from_ctx,
)
from huginn.core.predicates import runnable_here
from huginn.git.handoff import HandoffError, perform_handoff, perform_resume, perform_sync


def _run(fn, state: CliState) -> dict:
    try:
        return fn()
    except HandoffError as exc:
        fail(str(exc))
        raise


def handoff_command(
    ctx: typer.Context,
    to: str = typer.Option(..., "--to", help="Target device alias."),
    summary: str = typer.Option("", "-m", "--message", help="Handoff summary."),
    no_push: bool = typer.Option(False, "--no-push", help="Commit locally, do not push."),
    include_dirty: bool = typer.Option(False, "--include-dirty", help="Record dirty files."),
    wip: bool = typer.Option(False, "--wip", help="Snapshot & push uncommitted code to WIP ref."),
) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    paths.ensure_dirs()
    result = _run(
        lambda: perform_handoff(
            paths, target=to, summary=summary,
            include_dirty=include_dirty, push=not no_push, wip=wip,
        ),
        state,
    )
    h = result["handoff"]
    lines = [
        f"handoff: {h['source_device']} -> {h['target_device']} on {h['branch']}",
        f"summary: {h['summary'] or '(none)'}",
        f"committed: {result['committed']}  pushed: {result['pushed']}",
    ]
    if h.get("wip_ref"):
        lines.append(f"wip: {h['wip_ref']}")
    emit(state, result, "\n".join(lines))


def resume_command(
    ctx: typer.Context,
    no_pull: bool = typer.Option(False, "--no-pull", help="Skip git pull / shadow fetch."),
    no_checkout: bool = typer.Option(
        False, "--no-checkout", help="Do not check out handoff branch."
    ),
    wip: bool = typer.Option(False, "--wip", help="Fetch and apply WIP snapshot to working tree."),
) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    load_manifest(paths)  # fail cleanly when uninitialized, before any git work
    result = _run(
        lambda: perform_resume(paths, pull=not no_pull, checkout=not no_checkout, wip=wip),
        state,
    )
    lines = [f"resumed on branch {result.get('branch')} (pulled: {result.get('pulled')})"]
    if result.get("wip_applied"):
        lines.append("wip: applied uncommitted snapshot to working tree")
    h = result.get("handoff")
    if h:
        lines.append(f"handoff: {h['source_device']} -> {h['target_device']}: {h['summary']}")
        if h.get("dirty_files"):
            lines.append(f"dirty at handoff: {', '.join(h['dirty_files'])}")
    else:
        lines.append("no pending handoff")
    data = load_manifest(paths).to_data()
    profile, alias = current_profile(paths, state, data)
    nxt = [
        t for t in data.tasks
        if t.status != "done"
        and runnable_here(t.device, profile, matched_alias=alias, devices=data.devices)
    ]
    for t in nxt[:5]:
        lines.append(f"next: {t.id} [{t.status}] {t.title}")
    result_out = dict(result)
    result_out["next"] = [t.id for t in nxt[:5]]
    emit(state, result_out, "\n".join(lines))


def sync_command(ctx: typer.Context) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    result = _run(lambda: perform_sync(paths), state)
    emit(
        state, result,
        f"synced ({result.get('mode')}): pulled={result.get('pulled')} "
        f"pushed={result.get('pushed')}",
    )
