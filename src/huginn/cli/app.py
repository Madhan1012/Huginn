"""Typer root app.

Only light dependencies (typer) are imported here. FastAPI/Uvicorn/Textual/
watchfiles must never be imported at module load (NFR-1, Risk 1); Milestone
2/3 subcommands will lazy-import them inside their handlers.
"""

from __future__ import annotations

import typer

from huginn import __version__

app = typer.Typer(
    name="huginn",
    help="Git-native, local-first project studio (Phase 1: core engine & CLI).",
    no_args_is_help=True,
    invoke_without_command=True,
)


@app.callback()
def _root(
    version: bool = typer.Option(False, "--version", help="Show version and exit."),
) -> None:
    if version:
        typer.echo(f"huginn {__version__}")
        raise typer.Exit()


def main() -> None:
    app()


if __name__ == "__main__":
    main()
