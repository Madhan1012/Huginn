"""huginn ui: launch the local Web Studio (lazy FastAPI/Uvicorn imports)."""

from __future__ import annotations

import os
import platform
import socket
import threading
import webbrowser

import typer

from huginn.cli.commands.common import CliState, resolve_paths, state_from_ctx
from huginn.core.config import WorkspacePaths
from huginn.hardware.probe import detect_headless, detect_ssh, normalize_os


def find_free_port(preferred: int = 7474) -> int:
    for candidate_port in (preferred, 0):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", candidate_port))
                return sock.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("no free port available")


def _should_fallback_to_tui() -> bool:
    env = os.environ
    if detect_ssh(env):
        return True
    return detect_headless(normalize_os(platform.system()), env, platform.release())


def run_ui(
    paths: WorkspacePaths,
    *,
    port: int = 7474,
    open_browser: bool = True,
) -> int:
    """Start the Studio server (blocking). Returns a process exit code."""
    from huginn.server.app import create_app

    actual_port = find_free_port(port)
    url = f"http://127.0.0.1:{actual_port}/"
    typer.echo(f"Huginn Studio: {url}")
    typer.echo("Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.6, webbrowser.open, args=(url,)).start()

    import uvicorn

    app = create_app(paths)
    uvicorn.run(app, host="127.0.0.1", port=actual_port, log_level="warning")
    return 0


def _launch_tui(paths: WorkspacePaths) -> None:
    try:
        from huginn.tui.app import run_tui
    except ImportError:
        typer.echo(
            "Headless/SSH environment, but the Textual TUI is not installed: "
            'install the tui extra first: pip install "huginn[tui]"'
        )
        return
    run_tui(paths)


def ui_command(
    ctx: typer.Context,
    port: int = typer.Option(7474, "--port", help="Preferred port (auto-increments if busy)."),
    no_open: bool = typer.Option(False, "--no-open", help="Do not open the browser."),
) -> None:
    state: CliState = state_from_ctx(ctx)
    paths = resolve_paths(state)
    paths.ensure_dirs()
    if _should_fallback_to_tui() and not no_open:
        typer.echo("SSH/headless detected - launching the terminal UI instead.")
        _launch_tui(paths)
        return
    if _should_fallback_to_tui():
        typer.echo(
            "warning: SSH/headless with --no-open; serving on loopback only "
            "(remote browsers cannot reach it - use `huginn tui`).",
            err=True,
        )
    raise typer.Exit(code=run_ui(paths, port=port, open_browser=not no_open))
