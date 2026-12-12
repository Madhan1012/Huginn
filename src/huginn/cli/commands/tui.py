"""huginn tui: launch the Textual dashboard (lazy Textual import)."""

from __future__ import annotations

import typer

from huginn.cli.commands.common import fail, load_manifest, resolve_paths, state_from_ctx


def tui_command(ctx: typer.Context) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    load_manifest(paths)  # clean error when uninitialized
    try:
        from huginn.tui.app import run_tui
    except ImportError as exc:
        fail(
            "Textual TUI not installed - install the tui extra: "
            f'pip install "huginn[tui]" ({exc})'
        )
        raise
    run_tui(paths)
