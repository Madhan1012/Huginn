"""huginn merge-driver: git merge-driver entry point + installer (4.3)."""

from __future__ import annotations

from pathlib import Path

import typer

from huginn.cli.commands.common import emit, fail, resolve_paths, state_from_ctx
from huginn.git.merge_driver import merge_manifests
from huginn.git.repo import run_git

GITATTRIBUTES_LINE = ".tasks merge=huginn"


def _install(paths) -> dict:
    attrs = paths.repo_root / ".gitattributes"
    existing = attrs.read_text(encoding="utf-8") if attrs.is_file() else ""
    lines = [ln.strip() for ln in existing.splitlines()]
    installed_attrs = GITATTRIBUTES_LINE not in lines
    if installed_attrs:
        prefix = existing + ("" if not existing or existing.endswith("\n") else "\n")
        attrs.write_text(prefix + GITATTRIBUTES_LINE + "\n", encoding="utf-8", newline="\n")
    driver_cmd = "huginn merge-driver %O %A %B"
    cfg_ok = True
    for key, value in (
        ("merge.huginn.driver", driver_cmd),
        ("merge.huginn.name", "Huginn structured .tasks merge"),
    ):
        out = run_git(paths.repo_root, ["config", key, value])
        cfg_ok = cfg_ok and out is not None
    if not cfg_ok:
        fail("git config failed - is this a git repository?")
    return {"gitattributes_updated": installed_attrs, "driver": driver_cmd}


def merge_driver_command(
    ctx: typer.Context,
    ancestor: str = typer.Argument("", help="Ancestor file (%O) - internal."),
    current: str = typer.Argument("", help="Current file (%A, rewritten in place)."),
    other: str = typer.Argument("", help="Other file (%B) - internal."),
    install: bool = typer.Option(False, "--install", help="Register driver in this repo."),
) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    if install:
        result = _install(paths)
        emit(
            state, result,
            "merge driver installed (.gitattributes + git config merge.huginn.driver)",
        )
        return
    if not (ancestor and current and other):
        fail("usage: huginn merge-driver <ancestor> <current> <other>  (or --install)")
    try:
        ancestor_text = Path(ancestor).read_text(encoding="utf-8")
        current_text = Path(current).read_text(encoding="utf-8")
        other_text = Path(other).read_text(encoding="utf-8")
    except OSError as exc:
        fail(str(exc))
        raise
    ok, merged_text, conflicts = merge_manifests(ancestor_text, current_text, other_text)
    Path(current).write_text(merged_text, encoding="utf-8", newline="\n")
    if conflicts:
        for conflict in conflicts:
            typer.echo(f"huginn merge conflict: {conflict}", err=True)
    raise typer.Exit(code=0 if ok else 1)
