"""huginn search / undo / open / share / export / import (Milestone 2.5)."""

from __future__ import annotations

import csv
import io
import json
import os
import subprocess
import tempfile
from pathlib import Path

import typer

from huginn.cli.commands.common import (
    apply_undo,
    current_profile,
    emit,
    fail,
    load_manifest,
    persist,
    resolve_paths,
    state_from_ctx,
    undo_journal_path,
)
from huginn.cli.commands.tasks import _task_dict, resolve_ref
from huginn.core.manifest import ManifestValidationError


def search_command(
    ctx: typer.Context,
    keyword: str = typer.Argument(..., help="Case-insensitive keyword."),
) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    data = load_manifest(paths).to_data()
    needle = keyword.lower()
    hits: dict = {"tasks": [], "notes": [], "doc": [], "scratchpads": []}
    for t in data.tasks:
        if needle in t.title.lower() or any(needle in tag.lower() for tag in t.tags):
            hits["tasks"].append(_task_dict(t))
    for path, note in data.file_notes.items():
        if needle in note.lower() or needle in path.lower():
            hits["notes"].append({"path": path, "note": note})
    for i, line in enumerate(data.doc.splitlines(), start=1):
        if needle in line.lower():
            hits["doc"].append({"line": i, "text": line})
    for tab, content in data.scratchpads.items():
        for i, line in enumerate(content.splitlines(), start=1):
            if needle in line.lower():
                hits["scratchpads"].append({"tab": tab, "line": i, "text": line})
    lines: list[str] = []
    for t in hits["tasks"]:
        lines.append(f"task {t['id']}: {t['title']}")
    for n in hits["notes"]:
        lines.append(f"note {n['path']}: {n['note']}")
    for d in hits["doc"]:
        lines.append(f"doc:{d['line']}: {d['text']}")
    for s in hits["scratchpads"]:
        lines.append(f"scratch[{s['tab']}]:{s['line']}: {s['text']}")
    emit(state, hits, "\n".join(lines) or "(no matches)")


def undo_command(ctx: typer.Context) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    if not undo_journal_path(paths).is_file():
        fail("nothing to undo (no journaled mutation)")
    if not apply_undo(paths):
        fail("nothing to undo (no journaled mutation)")
    emit(state, {"undone": True}, "undid last change to .tasks")


def _run_editor(path: Path) -> None:
    editor = os.environ.get("EDITOR", "vi")
    code = subprocess.call([editor, str(path)])
    if code != 0:
        fail(f"editor exited with code {code}")


def open_command(
    ctx: typer.Context,
    target: str = typer.Argument("studio", help="studio | tasks | assets | doc"),
    port: int = typer.Option(7474, "--port", help="Studio port (studio target only)."),
    no_open: bool = typer.Option(False, "--no-open", help="Do not open the browser (studio)."),
) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    target = target.lower()
    if target == "studio":
        from huginn.cli.commands.ui import run_ui

        paths.ensure_dirs()
        raise typer.Exit(code=run_ui(paths, port=port, open_browser=not no_open))
    if target not in ("tasks", "assets", "doc"):
        fail(f"unknown open target: {target} (studio|tasks|assets|doc)")
    manifest = load_manifest(paths) if target in ("tasks", "doc") else None
    if target == "tasks":
        _run_editor(paths.manifest_path)
        typer.echo(f"opened {paths.manifest_path}")
    elif target == "assets":
        paths.assets_dir.mkdir(parents=True, exist_ok=True)
        opener = os.environ.get("XDG_OPEN", "xdg-open")
        try:
            subprocess.Popen([opener, str(paths.assets_dir)])
            typer.echo(f"opened {paths.assets_dir}")
        except OSError:
            typer.echo(str(paths.assets_dir))
    elif target == "doc" and manifest is not None:
        with tempfile.NamedTemporaryFile(
            "w+", encoding="utf-8", suffix=".md", delete=False
        ) as tmp:
            tmp.write(manifest.doc_content)
            tmp_path = Path(tmp.name)
        try:
            _run_editor(tmp_path)
            content = tmp_path.read_text(encoding="utf-8")
            if content != manifest.doc_content:
                manifest.set_doc(content)
                profile, alias = current_profile(paths, state, manifest.to_data())
                persist(paths, manifest, state, profile=profile, matched_alias=alias)
                typer.echo("saved doc")
            else:
                typer.echo("doc unchanged")
        finally:
            tmp_path.unlink(missing_ok=True)


def share_command(ctx: typer.Context, task_id: str = typer.Argument(...)) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    manifest = load_manifest(paths)
    resolved = resolve_ref(manifest, task_id)
    task = manifest.get_task(resolved)
    assert task is not None
    lines = [
        f"## {task.id}: {task.title}",
        "",
        f"- Status: {task.status}",
        f"- Device: {task.device}",
    ]
    if task.assignee:
        lines.append(f"- Assignee: {task.assignee}")
    if task.priority:
        lines.append(f"- Priority: {task.priority}")
    if task.due:
        lines.append(f"- Due: {task.due.isoformat()}")
    if task.tags:
        lines.append(f"- Tags: {', '.join(task.tags)}")
    if task.file:
        lines.append(f"- File: `{task.file}`")
        note = manifest.get_note(task.file)
        if note:
            lines.append(f"- Note: {note}")
    text = "\n".join(lines) + "\n"
    emit(state, _task_dict(task), text)


def export_command(
    ctx: typer.Context,
    format: str = typer.Option("json", "--format", help="json | csv | md"),
    output: str | None = typer.Option(None, "--output", help="Write to file instead of stdout."),
) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    data = load_manifest(paths).to_data()
    fmt = format.lower()
    if fmt == "json":
        text = json.dumps([_task_dict(t) for t in data.tasks], indent=2)
    elif fmt == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["id", "title", "status", "device", "tags", "file",
                         "assignee", "priority", "due"])
        for t in data.tasks:
            d = _task_dict(t)
            writer.writerow([d["id"], d["title"], d["status"], d["device"],
                             ";".join(d["tags"]), d["file"] or "",
                             d["assignee"] or "", d["priority"] or "", d["due"] or ""])
        text = buf.getvalue()
    elif fmt == "md":
        lines = []
        for t in data.tasks:
            mark = "x" if t.status == "done" else " "
            lines.append(f"- [{mark}] {t.title} ({t.id})")
        text = "\n".join(lines) + ("\n" if lines else "")
    else:
        fail(f"unknown export format: {format} (json|csv|md)")
        return
    if output:
        Path(output).write_text(text, encoding="utf-8", newline="\n")
        typer.echo(f"exported {len(data.tasks)} task(s) to {output}")
    else:
        typer.echo(text, nl=False)


def import_command(
    ctx: typer.Context,
    file: str = typer.Argument(..., help="CSV, JSON, or Markdown checklist file."),
) -> None:
    state = state_from_ctx(ctx)
    paths = resolve_paths(state)
    source = Path(file)
    if not source.is_file():
        fail(f"no such file: {file}")
    manifest = load_manifest(paths)
    text = source.read_text(encoding="utf-8")
    created: list[str] = []
    try:
        if source.suffix.lower() == ".csv":
            for row in csv.DictReader(io.StringIO(text)):
                if not (row.get("title") or "").strip():
                    continue
                task = manifest.add_task(
                    row["title"].strip(),
                    device=(row.get("device") or "@any").strip() or "@any",
                    tags=[t for t in (row.get("tags") or "").split(";") if t],
                    file=(row.get("file") or None),
                    assignee=(row.get("assignee") or None),
                    priority=(row.get("priority") or None),
                    due=(row.get("due") or None),
                )
                if (row.get("status") or "") == "done":
                    manifest.set_task_status(task.id, "done")
                created.append(task.id)
        elif source.suffix.lower() == ".json":
            for item in json.loads(text):
                task = manifest.add_task(
                    str(item.get("title", "")),
                    device=str(item.get("device") or "@any"),
                    tags=[str(t) for t in item.get("tags") or []],
                    file=item.get("file"),
                    assignee=item.get("assignee"),
                    priority=item.get("priority"),
                    due=item.get("due"),
                )
                if item.get("status") in ("in_progress", "done"):
                    manifest.set_task_status(task.id, str(item["status"]))
                created.append(task.id)
        else:  # Markdown checklist: - [ ] title / - [x] title
            for line in text.splitlines():
                stripped = line.strip()
                if not (stripped.startswith("- [ ] ") or stripped.startswith("- [x] ")):
                    continue
                task = manifest.add_task(stripped[6:].strip())
                if stripped.startswith("- [x]"):
                    manifest.set_task_status(task.id, "done")
                created.append(task.id)
    except (ManifestValidationError, ValueError, json.JSONDecodeError) as exc:
        fail(f"import failed: {exc}")
        raise
    profile, alias = current_profile(paths, state, manifest.to_data())
    persist(paths, manifest, state, profile=profile, matched_alias=alias)
    emit(state, {"imported": created}, f"imported {len(created)} task(s): {', '.join(created)}")
