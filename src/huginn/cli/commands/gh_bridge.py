"""huginn gh sync - OPTIONAL GitHub Issues bridge (Milestone 4.4, non-core).

Off by default and never required by any core workflow (NFR-5 offline
invariant): without the `gh` CLI present it reports "skipped" and exits
0. With gh present it mirrors open tasks as GitHub issues, skipping
issues whose [tsk-NN] title prefix already exists.
"""

from __future__ import annotations

import json
import shutil
import subprocess

import typer

from huginn.cli.commands.common import emit, load_manifest, resolve_paths, state_from_ctx


def _gh(exe: str, *args: str) -> subprocess.CompletedProcess:
    # Invoke the exact path shutil.which resolved: on Windows, letting
    # CreateProcess re-search PATH for "gh" prefers any gh.exe over a
    # gh.cmd shim earlier in PATH, which would run a different binary
    # than the one discovery found.
    return subprocess.run(
        [exe, *args], capture_output=True, text=True, timeout=30, check=False
    )


def gh_command(
    ctx: typer.Context,
    action: str = typer.Argument("sync", help="sync (only action)"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print planned gh commands only."),
) -> None:
    state = state_from_ctx(ctx)
    if action != "sync":
        from huginn.cli.commands.common import fail

        fail(f"unknown gh action: {action} (sync)")
        raise typer.Exit(code=1)
    paths = resolve_paths(state)
    data = load_manifest(paths).to_data()
    open_tasks = [t for t in data.tasks if t.status != "done"]

    gh_exe = shutil.which("gh")
    if gh_exe is None:
        emit(
            state,
            {"skipped": True, "reason": "gh not found", "tasks": len(open_tasks)},
            "gh bridge skipped: `gh` CLI not found on PATH (bridge is optional)",
        )
        return

    planned: list[list[str]] = []
    created: list[str] = []
    skipped_existing: list[str] = []
    failures: list[str] = []
    for task in open_tasks:
        title = f"[{task.id}] {task.title}"
        if not dry_run:
            search = _gh(
                gh_exe,
                "issue", "list", "--search", title.replace("[", "").replace("]", ""),
                "--json", "title", "--limit", "50",
            )
            existing_titles: list[str] = []
            if search.returncode == 0:
                try:
                    parsed = json.loads(search.stdout or "[]")
                    existing_titles = [i.get("title", "") for i in parsed]
                except json.JSONDecodeError:
                    existing_titles = []
            if title in existing_titles:
                skipped_existing.append(task.id)
                continue
        cmd = [gh_exe, "issue", "create", "--title", title]
        if task.tags:
            cmd += ["--label", ",".join(task.tags)]
        body_parts = [f"Huginn task {task.id}", f"Status: {task.status}"]
        if task.file:
            body_parts.append(f"File: {task.file}")
        # Single-line body: embedded newlines break cmd.exe batch-file
        # invocation on Windows (gh.cmd shims are parsed line-by-line).
        cmd += ["--body", " · ".join(body_parts)]
        planned.append(cmd)
        if dry_run:
            continue
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
        if result.returncode == 0:
            created.append(task.id)
        else:
            failures.append(f"{task.id}: {(result.stderr or '').strip()[:200]}")

    lines = [
        f"gh bridge: {len(open_tasks)} open task(s), "
        f"{len(created)} created, {len(skipped_existing)} already on GitHub, "
        f"{len(failures)} failed"
    ]
    if dry_run:
        lines = ["dry run - planned commands:"] + [" ".join(cmd) for cmd in planned]
    lines.extend(failures)
    emit(
        state,
        {
            "planned": planned, "created": created,
            "skipped_existing": skipped_existing, "failures": failures,
            "dry_run": dry_run,
        },
        "\n".join(lines),
    )
