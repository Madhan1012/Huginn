"""huginn note <file> [<text>] [--clear] and huginn scratch [<tab>]."""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

import typer

from huginn.cli.commands.common import (
    CliState,
    emit,
    fail,
    load_manifest,
    persist,
    resolve_paths,
    state_from_ctx,
)
from huginn.core.manifest import ManifestValidationError, normalize_note_path


def note_command(
    ctx: typer.Context,
    file: str = typer.Argument(..., help="Repo-relative file path."),
    text: str | None = typer.Argument(None, help="Note text (omit to read)."),
    clear: bool = typer.Option(False, "--clear", help="Delete the note."),
) -> None:
    state: CliState = state_from_ctx(ctx)
    paths = resolve_paths(state)
    manifest = load_manifest(paths)
    try:
        key = normalize_note_path(file)
    except ManifestValidationError as exc:
        fail(str(exc))
        return
    if clear:
        manifest.set_note(key, None)
        persist(paths, manifest, state)
        emit(state, {"file": key, "note": None}, f"cleared note for {key}")
        return
    if text is None:
        note = manifest.get_note(key)
        emit(state, {"file": key, "note": note}, note or "")
        return
    manifest.set_note(key, text)
    persist(paths, manifest, state)
    emit(state, {"file": key, "note": text}, f"noted {key}")


def scratch_command(
    ctx: typer.Context,
    tab: str = typer.Argument("shared", help="Scratchpad tab (default: shared)."),
    append_text: str | None = typer.Option(None, "--append", help="Append a line to the tab."),
    edit: bool = typer.Option(False, "--edit", help="Open the tab in $EDITOR."),
) -> None:
    state: CliState = state_from_ctx(ctx)
    paths = resolve_paths(state)
    manifest = load_manifest(paths)
    current = manifest.get_scratchpad(tab)

    if append_text is not None:
        sep = "" if not current or current.endswith("\n") else "\n"
        updated = current + sep + append_text + "\n"
        manifest.set_scratchpad(tab, updated)
        persist(paths, manifest, state)
        emit(state, {"tab": tab, "content": updated}, f"appended to scratchpad '{tab}'")
        return

    if edit:
        editor = os.environ.get("EDITOR", "vi")
        with tempfile.NamedTemporaryFile(
            "w+", encoding="utf-8", suffix=".md", delete=False
        ) as tmp:
            tmp.write(current)
            tmp_path = Path(tmp.name)
        try:
            code = subprocess.call([editor, str(tmp_path)])
            if code != 0:
                fail(f"editor exited with code {code}")
            manifest.set_scratchpad(tab, tmp_path.read_text(encoding="utf-8"))
            persist(paths, manifest, state)
            emit(state, {"tab": tab, "content": manifest.get_scratchpad(tab)},
                 f"saved scratchpad '{tab}'")
        finally:
            tmp_path.unlink(missing_ok=True)
        return

    emit(state, {"tab": tab, "content": current}, current)
