"""Typer root app with lazy subcommand dispatch (NFR-1).

Only light dependencies (typer + core/storage/hardware/git wrappers) are
imported at load. FastAPI/Uvicorn/Textual/watchfiles are strictly
lazy-imported inside their Milestone 2/3 handlers - never here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from huginn import __version__
from huginn.cli.commands.common import CliState
from huginn.cli.commands.doctor import doctor_command
from huginn.cli.commands.init import init_command
from huginn.cli.commands.notes import note_command, scratch_command
from huginn.cli.commands.status import status_command
from huginn.cli.commands.tasks import (
    add_command,
    done_command,
    list_command,
    start_command,
)
from huginn.cli.commands.ui import ui_command

app = typer.Typer(
    name="huginn",
    help="Git-native, local-first project studio (Phase 1: core engine & CLI).",
    no_args_is_help=True,
    invoke_without_command=True,
)


@app.callback()
def _root(
    ctx: typer.Context,
    version: bool = typer.Option(False, "--version", help="Show version and exit."),
    repo: Annotated[Path | None, typer.Option("--repo", help="Override repo root.")] = None,
    device: str | None = typer.Option(None, "--device", help="Override detected device alias."),
    json_output: bool = typer.Option(False, "--json", help="Machine-readable JSON output."),
) -> None:
    if version:
        typer.echo(f"huginn {__version__}")
        raise typer.Exit()
    ctx.obj = CliState(repo=repo, device=device, json=json_output)


app.command("init")(init_command)
app.command("add")(add_command)
app.command("start")(start_command)
app.command("done")(done_command)
app.command("list")(list_command)
app.command("status")(status_command)
app.command("note")(note_command)
app.command("scratch")(scratch_command)
app.command("doctor")(doctor_command)
app.command("ui")(ui_command)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
