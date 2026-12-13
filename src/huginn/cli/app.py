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
from huginn.cli.commands.backup import backup_command, restore_command
from huginn.cli.commands.collab import (
    activity_command,
    assign_command,
    claim_command,
    comment_command,
    comments_command,
    hook_command,
    release_command,
    report_command,
)
from huginn.cli.commands.common import CliState
from huginn.cli.commands.config_cmd import config_command
from huginn.cli.commands.doctor import doctor_command
from huginn.cli.commands.extras import (
    export_command,
    import_command,
    open_command,
    search_command,
    share_command,
    undo_command,
)
from huginn.cli.commands.gh_bridge import gh_command
from huginn.cli.commands.handoff import handoff_command, resume_command, sync_command
from huginn.cli.commands.init import init_command
from huginn.cli.commands.merge_driver import merge_driver_command
from huginn.cli.commands.notes import note_command, scratch_command
from huginn.cli.commands.status import status_command
from huginn.cli.commands.tasks import (
    add_command,
    archive_command,
    delete_command,
    done_command,
    edit_command,
    list_command,
    run_command,
    start_command,
    subtask_command,
)
from huginn.cli.commands.tui import tui_command
from huginn.cli.commands.ui import ui_command

app = typer.Typer(
    name="huginn",
    help="Git-native, local-first project studio for multi-device workflows.",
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
    if device is None:
        from huginn.core.user_config import get_config

        device = get_config("device")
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
app.command("handoff")(handoff_command)
app.command("resume")(resume_command)
app.command("sync")(sync_command)
app.command("tui")(tui_command)
app.command("edit")(edit_command)
app.command("delete")(delete_command)
app.command("archive")(archive_command)
app.command("subtask")(subtask_command)
app.command("run")(run_command)
app.command("search")(search_command)
app.command("undo")(undo_command)
app.command("open")(open_command)
app.command("share")(share_command)
app.command("export")(export_command)
app.command("import")(import_command)
app.command("assign")(assign_command)
app.command("claim")(claim_command)
app.command("release")(release_command)
app.command("comment")(comment_command)
app.command("comments")(comments_command)
app.command("activity")(activity_command)
app.command("report")(report_command)
app.command("hook")(hook_command)
app.command(
    "config",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)(config_command)
app.command("backup")(backup_command)
app.command("restore")(restore_command)
app.command("merge-driver")(merge_driver_command)
app.command("gh")(gh_command)
# Built-in verb aliases (Milestone 2.5; user aliases arrive with global
# config in Milestone 4.2).
app.command("st")(status_command)
app.command("ls")(list_command)
app.command("new")(add_command)
app.command("fin")(done_command)
app.command("did")(done_command)


def main() -> None:
    # Expand user-defined verb aliases (Milestone 4.2) before Typer sees argv.
    import sys

    try:
        from huginn.core.user_config import expand_alias

        expanded = expand_alias(sys.argv[1:])
        if expanded != sys.argv[1:]:
            sys.argv = [sys.argv[0], *expanded]
    except Exception:
        pass
    app()


if __name__ == "__main__":
    main()
