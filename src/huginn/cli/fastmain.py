"""Lightweight console entry point (Milestone 5.2/5.5 latency fast paths).

`huginn`/`hug` console scripts point here instead of the Typer app.
Warm-cache `status`, plus `add`/`start`/`done`/`list` with well-formed
arguments, are served without importing Typer (or pydantic, which Typer
lazily imports on first invocation); every other invocation delegates
to the full Typer app unchanged. Any fast-path miss (stale cache,
uninitialized repo, field filters on status, prompts, unknown shapes,
validation failures detected before mutation) also delegates, so
behavior is identical - just faster when hit.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

_VALUE_OPTIONS = {"--repo", "--device"}
_BUILTIN_ALIASES = {
    "st": "status",
    "ls": "list",
    "new": "add",
    "fin": "done",
    "did": "done",
}


def _parse_global(argv: list[str]):
    """Return (repo, device, json_flag, command, command_index, version_hit)."""
    repo = device = None
    json_flag = False
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "--version":
            return repo, device, json_flag, None, i, True
        if tok in _VALUE_OPTIONS:
            if i + 1 >= len(argv):
                return repo, device, json_flag, None, i, False
            if tok == "--repo":
                repo = argv[i + 1]
            else:
                device = argv[i + 1]
            i += 2
            continue
        if tok.startswith("--repo="):
            repo = tok.split("=", 1)[1]
            i += 1
            continue
        if tok.startswith("--device="):
            device = tok.split("=", 1)[1]
            i += 1
            continue
        if tok == "--json":
            json_flag = True
            i += 1
            continue
        if tok.startswith("-"):
            return repo, device, json_flag, None, i, False  # unknown: delegate
        return repo, device, json_flag, tok, i, False
    return repo, device, json_flag, None, i, False


def _parse_status_options(rest: list[str]):
    opts = {"all": False, "brief": False, "mine": False,
            "unassigned": False, "overdue": False, "json": False}
    for tok in rest:
        if tok == "--all":
            opts["all"] = True
        elif tok == "--brief":
            opts["brief"] = True
        elif tok == "--mine":
            opts["mine"] = True
        elif tok == "--unassigned":
            opts["unassigned"] = True
        elif tok == "--overdue":
            opts["overdue"] = True
        elif tok == "--json":
            opts["json"] = True
        else:
            return None  # unknown shape: delegate to Typer
    return opts


def _fast_branch(root: Path) -> str | None:
    """Branch name from .git/HEAD without spawning git (fast path only)."""
    dot_git = root / ".git"
    git_dir = dot_git
    try:
        if dot_git.is_file():  # worktree: "gitdir: <path>"
            for line in dot_git.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("gitdir:"):
                    target = Path(line.split(":", 1)[1].strip())
                    git_dir = target if target.is_absolute() else root / target
        head = (git_dir / "HEAD").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    if head.startswith("ref:"):
        return head.rsplit("/", 1)[-1] or None
    return None  # detached HEAD: delegate branch resolution to git below


def _render_fast_status(repo, device, opts) -> bool:
    """Serve warm status without Typer. False = delegate to Typer path."""
    from huginn.core.config import WorkspacePaths
    from huginn.core.fast_status import load_fast_view, sort_tasks

    paths = WorkspacePaths.discover(explicit=Path(repo) if repo else None)
    view = load_fast_view(paths, device)
    if view is None:
        return False
    profile = view.profile
    alias = view.alias
    branch = _fast_branch(paths.repo_root)
    if branch is None:
        from huginn.git.repo import current_branch

        branch = current_branch(paths.repo_root) or "not-a-repo"
    visible = (
        list(view.tasks) if opts["all"]
        else [t for t in view.tasks if view.runnable.get(t.id)]
    )
    visible = sort_tasks(visible)
    counts = {
        s: sum(1 for t in visible if t.status == s)
        for s in ("todo", "in_progress", "done")
    }
    next_task = next((t for t in visible if t.status != "done"), None)
    scope = "all" if opts["all"] else "this device"
    device_label = alias or "unmatched"
    handoff = view.handoff

    if opts["json"]:
        payload = {
            "project": view.project_name,
            "branch": branch,
            "storage_mode": paths.storage_mode,
            "device": device_label,
            "profile": {
                "hostname": profile.hostname, "os": profile.os, "arch": profile.arch,
                "ram_gb": profile.ram_gb, "gpu_vendor": profile.gpu_vendor,
                "gpu_model": profile.gpu_model, "vram_gb": profile.vram_gb,
                "is_headless": profile.is_headless, "is_ssh": profile.is_ssh,
            },
            "handoff": handoff,
            "mentions": [],
            "counts": counts,
            "tasks": [
                {"id": t.id, "title": t.title, "status": t.status,
                 "device": t.device, "tags": list(t.tags), "file": t.file,
                 "assignee": t.assignee, "priority": t.priority,
                 "due": str(t.due) if t.due else None,
                 "runnable_here": view.runnable.get(t.id, False)}
                for t in visible
            ],
        }
        print(json.dumps(payload, indent=2, default=str))
        return True

    if opts["brief"]:
        lines = [
            f"huginn: {view.project_name} @ {branch}",
            f"device: {device_label} - {profile.summary()}",
            f"tasks ({scope}): {counts['todo']} todo, "
            f"{counts['in_progress']} in progress, {counts['done']} done",
        ]
        if next_task is not None:
            lines.append(f"next: {next_task.id} {next_task.title}")
        if handoff is not None:
            arrow = f"{handoff['source_device']} -> {handoff['target_device']}"
            lines.append(f"handoff: {arrow}: {handoff['summary']}")
        print("\n".join(lines[:5]))
        return True

    lines = [
        f"project: {view.project_name} (storage: {paths.storage_mode})",
        f"branch: {branch}",
        f"device: {device_label} - {profile.summary()}",
    ]
    if handoff is not None:
        lines.append(
            f"handoff: {handoff['source_device']} -> {handoff['target_device']} "
            f"on {handoff['branch']}: {handoff['summary']}"
        )
    lines.append(
        f"tasks ({scope}): {counts['todo']} todo, "
        f"{counts['in_progress']} in progress, {counts['done']} done"
    )
    for t in visible:
        marker = " " if t.status == "done" else "*"
        age = ""
        if t.status == "in_progress" and t.updated_at is not None:
            try:
                age = f" ({(datetime.now(UTC) - t.updated_at).days}d)"
            except TypeError:
                age = ""
        lines.append(f" {marker} {t.id} [{t.status}] {t.device} {t.title}{age}")
    print("\n".join(lines))
    return True


def _parse_opts(rest: list[str], value_opts: set[str], flag_opts: set[str]):
    """Parse command options; None = unknown shape (delegate to Typer)."""
    positionals: list[str] = []
    values: dict[str, list[str]] = {name: [] for name in value_opts}
    flags: set[str] = set()
    i = 0
    while i < len(rest):
        tok = rest[i]
        if tok in value_opts:
            if i + 1 >= len(rest):
                return None
            values[tok].append(rest[i + 1])
            i += 2
            continue
        matched = False
        for name in value_opts:
            if tok.startswith(name + "="):
                values[name].append(tok.split("=", 1)[1])
                matched = True
                break
        if matched:
            i += 1
            continue
        if tok in flag_opts:
            flags.add(tok)
            i += 1
            continue
        if tok.startswith("-"):
            return None
        positionals.append(tok)
        i += 1
    return positionals, values, flags


def _load_or_delegate(paths):
    from huginn.core.manifest import Manifest

    if not paths.manifest_path.is_file():
        return None
    try:
        return Manifest.load(paths.manifest_path)
    except Exception:
        return None  # Typer path prints the clean error


def _fast_add(repo, device, json_flag, rest) -> bool:
    parsed = _parse_opts(
        rest,
        {"--device", "--file", "--assignee", "--priority", "--due",
         "--every", "--template", "--cmd", "--tag", "--subtask"},
        {"--json"},
    )
    if parsed is None:
        return False
    positionals, values, flags = parsed
    if len(positionals) != 1:
        return False  # 0 = interactive prompt path; >1 = Typer handles/errors
    from huginn.core.config import WorkspacePaths
    from huginn.core.persist import (
        TASK_TEMPLATES,
        persist_manifest,
        resolve_profile_alias,
        task_dict,
    )

    def last(name):
        return values[name][-1] if values[name] else None

    template = last("--template")
    spec = TASK_TEMPLATES.get(template) if template else None
    if template is not None and spec is None:
        return False
    priority = last("--priority") or (spec["priority"] if spec else None)
    if priority is not None and priority not in ("low", "normal", "high"):
        return False
    every = last("--every")
    if every is not None and every not in ("day", "week", "month"):
        return False
    due = last("--due")
    if due is not None:
        from datetime import date

        try:
            date.fromisoformat(due)
        except ValueError:
            return False
    tags = list(values["--tag"])
    subtasks = list(values["--subtask"])
    if spec:
        for t in spec["tags"]:
            if t not in tags:
                tags.append(t)
        for s in spec["subtasks"]:
            if s not in subtasks:
                subtasks.append(s)
    paths = WorkspacePaths.discover(explicit=Path(repo) if repo else None)
    manifest = _load_or_delegate(paths)
    if manifest is None:
        return False
    from huginn.core.manifest import ManifestValidationError

    try:
        task = manifest.add_task(
            positionals[0], device=last("--device") or "@any", tags=tags,
            file=last("--file"), assignee=last("--assignee"), priority=priority,
            due=due, recurrence=every, cmd=last("--cmd"), subtasks=subtasks or None,
        )
    except (ManifestValidationError, ValueError):
        return False  # Typer path prints the clean error; nothing saved yet
    profile, alias = resolve_profile_alias(paths, manifest.to_data(), device)
    persist_manifest(paths, manifest, profile=profile, matched_alias=alias)
    if json_flag or "--json" in flags:
        print(json.dumps(task_dict(task), indent=2, default=str))
    else:
        print(f"added {task.id}: {task.title}")
    return True


def _fast_set_status(repo, device, json_flag, rest, *, done: bool) -> bool:
    parsed = _parse_opts(rest, set(), {"--json"})
    if parsed is None:
        return False
    positionals, _values, flags = parsed
    if len(positionals) != 1:
        return False  # prompt path delegates
    from huginn.core.config import WorkspacePaths
    from huginn.core.ids import resolve_task_id
    from huginn.core.persist import persist_manifest, resolve_profile_alias, task_dict

    paths = WorkspacePaths.discover(explicit=Path(repo) if repo else None)
    manifest = _load_or_delegate(paths)
    if manifest is None:
        return False
    resolved = resolve_task_id((t.id for t in manifest.tasks), positionals[0])
    if resolved is None:
        return False
    respawned = None
    if done:
        task, respawned = manifest.mark_done_with_recurrence(resolved)
    else:
        task = manifest.set_task_status(resolved, "in_progress")
    profile, alias = resolve_profile_alias(paths, manifest.to_data(), device)
    persist_manifest(paths, manifest, profile=profile, matched_alias=alias)
    if json_flag or "--json" in flags:
        payload = task_dict(task)
        if respawned is not None:
            payload["respawned"] = respawned.id
        print(json.dumps(payload, indent=2, default=str))
    else:
        verb = "done" if done else "started"
        text = f"{verb} {task.id}: {task.title} [{task.status}]"
        if respawned is not None:
            text += f"\nrespawned {respawned.id}: {respawned.title} (due {respawned.due})"
        print(text)
    return True


def _fast_list(repo, device, json_flag, rest) -> bool:
    parsed = _parse_opts(rest, set(), {"--all", "--mine", "--unassigned", "--overdue", "--json"})
    if parsed is None:
        return False
    positionals, _values, flags = parsed
    if positionals:
        return False
    from huginn.core.config import WorkspacePaths
    from huginn.core.fast_status import filter_tasks, sort_tasks
    from huginn.core.persist import resolve_profile_alias, task_dict
    from huginn.core.predicates import runnable_here

    paths = WorkspacePaths.discover(explicit=Path(repo) if repo else None)
    manifest = _load_or_delegate(paths)
    if manifest is None:
        return False
    data = manifest.to_data()
    profile, alias = resolve_profile_alias(paths, data, device)
    show_all = "--all" in flags
    tasks = data.tasks if show_all else [
        t for t in data.tasks
        if runnable_here(t.device, profile, matched_alias=alias, devices=data.devices)
    ]
    tasks = filter_tasks(
        tasks, alias=alias, mine="--mine" in flags,
        unassigned="--unassigned" in flags, overdue="--overdue" in flags,
    )
    tasks = sort_tasks(tasks)
    if json_flag or "--json" in flags:
        print(json.dumps({"tasks": [task_dict(t) for t in tasks]}, indent=2, default=str))
        return True
    lines = []
    for t in tasks:
        tags = f" [{','.join(t.tags)}]" if t.tags else ""
        file = f" ({t.file})" if t.file else ""
        extra = ""
        if t.assignee:
            extra += f" @{t.assignee}"
        if t.priority and t.priority != "normal":
            extra += f" !{t.priority}"
        if t.due:
            extra += f" due:{t.due.isoformat()}"
        lines.append(f"{t.id} [{t.status}] {t.device} {t.title}{tags}{file}{extra}")
    print("\n".join(lines) or "(no tasks)")
    return True


def _finish(paths, manifest, device, as_json, payload, text) -> bool:
    from huginn.core.persist import persist_manifest, resolve_profile_alias

    profile, alias = resolve_profile_alias(paths, manifest.to_data(), device)
    persist_manifest(paths, manifest, profile=profile, matched_alias=alias)
    print(json.dumps(payload, indent=2, default=str) if as_json else text)
    return True


def _load(repo):
    from huginn.core.config import WorkspacePaths

    paths = WorkspacePaths.discover(explicit=Path(repo) if repo else None)
    return paths, _load_or_delegate(paths)


def _resolve(manifest, ref):
    from huginn.core.ids import resolve_task_id

    return resolve_task_id((t.id for t in manifest.tasks), ref)


def _fast_edit(repo, device, json_flag, rest) -> bool:
    parsed = _parse_opts(
        rest,
        {"--title", "--device", "--tag", "--file", "--assignee",
         "--priority", "--due", "--status", "--cmd"},
        {"--clear-assignee", "--clear-due", "--clear-cmd", "--json"},
    )
    if parsed is None:
        return False
    positionals, values, flags = parsed
    if len(positionals) != 1:
        return False

    def last(name):
        return values[name][-1] if values[name] else None

    changes: dict = {}
    for opt, field in (("--title", "title"), ("--device", "device"), ("--file", "file"),
                       ("--assignee", "assignee"), ("--priority", "priority"),
                       ("--due", "due"), ("--status", "status"), ("--cmd", "cmd")):
        if last(opt) is not None:
            changes[field] = last(opt)
    if values["--tag"]:
        changes["tags"] = list(values["--tag"])
    if "--clear-assignee" in flags:
        changes["assignee"] = None
    if "--clear-due" in flags:
        changes["due"] = None
    if "--clear-cmd" in flags:
        changes["cmd"] = None
    if not changes:
        return False
    paths, manifest = _load(repo)
    if manifest is None:
        return False
    resolved = _resolve(manifest, positionals[0])
    if resolved is None:
        return False
    from huginn.core.manifest import ManifestValidationError
    from huginn.core.persist import task_dict

    try:
        task = manifest.update_task(resolved, **changes)
    except (ManifestValidationError, ValueError):
        return False
    return _finish(paths, manifest, device, json_flag or "--json" in flags,
                   task_dict(task), f"edited {task.id}: {task.title}")


def _fast_delete(repo, device, json_flag, rest) -> bool:
    parsed = _parse_opts(rest, set(), {"--yes", "--json"})
    if parsed is None:
        return False
    positionals, _values, flags = parsed
    if len(positionals) != 1 or "--yes" not in flags:
        return False  # confirmation prompt delegates
    paths, manifest = _load(repo)
    if manifest is None:
        return False
    resolved = _resolve(manifest, positionals[0])
    if resolved is None:
        return False
    from huginn.core.manifest import ManifestValidationError

    try:
        removed = manifest.delete_task(resolved)
    except ManifestValidationError:
        return False
    return _finish(paths, manifest, device, json_flag or "--json" in flags,
                   {"deleted": removed.id}, f"deleted {removed.id}: {removed.title}")


def _fast_archive(repo, device, json_flag, rest) -> bool:
    parsed = _parse_opts(rest, set(), {"--done", "--json"})
    if parsed is None:
        return False
    positionals, _values, flags = parsed
    if positionals:
        return False
    paths, manifest = _load(repo)
    if manifest is None:
        return False
    archived = manifest.archive_done_tasks()
    return _finish(paths, manifest, device, json_flag or "--json" in flags,
                   {"archived": [t.id for t in archived]},
                   f"archived {len(archived)} done task(s)")


def _fast_subtask(repo, device, json_flag, rest) -> bool:
    parsed = _parse_opts(rest, set(), {"--json"})
    if parsed is None:
        return False
    positionals, _values, flags = parsed
    if len(positionals) not in (2, 3):
        return False
    action, ref = positionals[0], positionals[1]
    value = positionals[2] if len(positionals) == 3 else ""
    paths, manifest = _load(repo)
    if manifest is None:
        return False
    resolved = _resolve(manifest, ref)
    if resolved is None:
        return False
    from huginn.core.manifest import ManifestValidationError

    as_json = json_flag or "--json" in flags
    try:
        if action == "list":
            subtasks = manifest.get_task(resolved).subtasks  # type: ignore[union-attr]
            lines = [f"{i}. [{'x' if s.done else ' '}] {s.title}"
                     for i, s in enumerate(subtasks, start=1)]
            payload = {"id": resolved, "subtasks": [
                {"title": s.title, "done": s.done} for s in subtasks]}
            print(json.dumps(payload, indent=2, default=str) if as_json
                  else "\n".join(lines) or "(no subtasks)")
            return True
        if action == "add":
            if not value:
                return False
            manifest.add_subtask(resolved, value)
            text = f"added subtask to {resolved}: {value}"
        elif action == "done":
            manifest.set_subtask_done(resolved, int(value))
            text = f"subtask {value} of {resolved} done: " \
                   f"{manifest.get_task(resolved).subtasks[int(value)-1].title}"  # type: ignore[index,union-attr]
        else:
            return False
    except (ManifestValidationError, ValueError, IndexError):
        return False
    payload = {"id": resolved, "subtasks": [
        {"title": s.title, "done": s.done}
        for s in manifest.get_task(resolved).subtasks]}  # type: ignore[union-attr]
    return _finish(paths, manifest, device, as_json, payload, text)


def _fast_note(repo, device, json_flag, rest) -> bool:
    parsed = _parse_opts(rest, set(), {"--clear", "--json"})
    if parsed is None:
        return False
    positionals, _values, flags = parsed
    if len(positionals) not in (1, 2):
        return False
    paths, manifest = _load(repo)
    if manifest is None:
        return False
    from huginn.core.manifest import ManifestValidationError, normalize_note_path

    try:
        key = normalize_note_path(positionals[0])
    except ManifestValidationError:
        return False
    as_json = json_flag or "--json" in flags
    if "--clear" in flags:
        manifest.set_note(key, None)
        return _finish(paths, manifest, device, as_json,
                       {"file": key, "note": None}, f"cleared note for {key}")
    if len(positionals) == 1:
        note = manifest.get_note(key)
        print(json.dumps({"file": key, "note": note}, indent=2, default=str)
              if as_json else (note or ""))
        return True
    manifest.set_note(key, positionals[1])
    return _finish(paths, manifest, device, as_json,
                   {"file": key, "note": positionals[1]}, f"noted {key}")


def _fast_scratch(repo, device, json_flag, rest) -> bool:
    parsed = _parse_opts(rest, {"--append"}, {"--edit", "--json"})
    if parsed is None:
        return False
    positionals, values, flags = parsed
    if len(positionals) > 1 or "--edit" in flags:
        return False  # editor interaction delegates to Typer
    tab = positionals[0] if positionals else "shared"
    paths, manifest = _load(repo)
    if manifest is None:
        return False
    current = manifest.get_scratchpad(tab)
    as_json = json_flag or "--json" in flags
    if values["--append"]:
        sep = "" if not current or current.endswith("\n") else "\n"
        updated = current + sep + values["--append"][-1] + "\n"
        manifest.set_scratchpad(tab, updated)
        return _finish(paths, manifest, device, as_json,
                       {"tab": tab, "content": updated},
                       f"appended to scratchpad '{tab}'")
    print(json.dumps({"tab": tab, "content": current}, indent=2, default=str)
          if as_json else current)
    return True


def _fast_undo(repo, device, json_flag, rest) -> bool:
    parsed = _parse_opts(rest, set(), {"--json"})
    if parsed is None:
        return False
    positionals, _values, flags = parsed
    if positionals:
        return False
    from huginn.core.config import WorkspacePaths
    from huginn.core.persist import apply_undo, undo_journal_path

    paths = WorkspacePaths.discover(explicit=Path(repo) if repo else None)
    if not undo_journal_path(paths).is_file():
        return False  # Typer prints the clean error
    if not apply_undo(paths):
        return False
    if json_flag or "--json" in flags:
        print(json.dumps({"undone": True}, indent=2))
    else:
        print("undid last change to .tasks")
    return True


def _fast_readonly(repo, device, json_flag, rest, command: str) -> bool:
    parsed = _parse_opts(rest, set(), {"--json"})
    if parsed is None:
        return False
    positionals, _values, flags = parsed
    if len(positionals) != 1:
        return False
    paths, manifest = _load(repo)
    if manifest is None:
        return False
    as_json = json_flag or "--json" in flags
    if command == "share":
        resolved = _resolve(manifest, positionals[0])
        if resolved is None:
            return False
        from huginn.core.persist import task_dict

        task = manifest.get_task(resolved)
        assert task is not None
        lines = [f"## {task.id}: {task.title}", "", f"- Status: {task.status}",
                 f"- Device: {task.device}"]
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
        print(json.dumps(task_dict(task), indent=2, default=str) if as_json else text)
        return True
    # search
    from huginn.core.persist import task_dict

    data = manifest.to_data()
    needle = positionals[0].lower()
    hits: dict = {"tasks": [], "notes": [], "doc": [], "scratchpads": []}
    for t in data.tasks:
        if needle in t.title.lower() or any(needle in tag.lower() for tag in t.tags):
            hits["tasks"].append(task_dict(t))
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
    if as_json:
        print(json.dumps(hits, indent=2, default=str))
    else:
        lines = [f"task {t['id']}: {t['title']}" for t in hits["tasks"]]
        lines += [f"note {n['path']}: {n['note']}" for n in hits["notes"]]
        lines += [f"doc:{d['line']}: {d['text']}" for d in hits["doc"]]
        lines += [f"scratch[{s['tab']}]:{s['line']}: {s['text']}" for s in hits["scratchpads"]]
        print("\n".join(lines) or "(no matches)")
    return True


def _try_fast(argv: list[str]) -> bool:
    repo, device, json_flag, command, cmd_index, version_hit = _parse_global(argv)
    if version_hit:
        from huginn import __version__

        print(f"huginn {__version__}")
        return True
    if device is None:
        from huginn.core.user_config import get_config

        device = get_config("device")
    if command is not None:
        command = _BUILTIN_ALIASES.get(command, command)
    rest = argv[cmd_index + 1:] if command else []
    try:
        if command == "status":
            opts = _parse_status_options(rest)
            if opts is None:
                return False
            if opts["mine"] or opts["unassigned"] or opts["overdue"]:
                return False  # field filters need the manifest (Typer path)
            opts["json"] = opts["json"] or json_flag
            return _render_fast_status(repo, device, opts)
        if command == "add":
            return _fast_add(repo, device, json_flag, rest)
        if command == "start":
            return _fast_set_status(repo, device, json_flag, rest, done=False)
        if command == "done":
            return _fast_set_status(repo, device, json_flag, rest, done=True)
        if command == "list":
            return _fast_list(repo, device, json_flag, rest)
        if command == "edit":
            return _fast_edit(repo, device, json_flag, rest)
        if command == "delete":
            return _fast_delete(repo, device, json_flag, rest)
        if command == "archive":
            return _fast_archive(repo, device, json_flag, rest)
        if command == "subtask":
            return _fast_subtask(repo, device, json_flag, rest)
        if command == "note":
            return _fast_note(repo, device, json_flag, rest)
        if command == "scratch":
            return _fast_scratch(repo, device, json_flag, rest)
        if command == "undo":
            return _fast_undo(repo, device, json_flag, rest)
        if command in ("share", "search"):
            return _fast_readonly(repo, device, json_flag, rest, command)
    except Exception:
        return False  # any surprise pre-mutation: delegate to Typer
    return False


def main() -> None:
    argv = sys.argv[1:]
    try:
        from huginn.core.user_config import expand_alias

        expanded = expand_alias(argv)
        if expanded != argv:
            argv = expanded
            sys.argv = [sys.argv[0], *argv]
    except Exception:
        pass
    try:
        if _try_fast(argv):
            return
    except Exception:
        pass
    from huginn.cli.app import main as typer_main

    typer_main()


if __name__ == "__main__":
    main()
