"""Deterministic tomlkit round-trip manifest engine (PLAN §4.1).

Preserves comments/formatting across edits, validates schema before parsing
pre-scans for Git conflict markers, writes atomically (tempfile + os.replace
in the same directory), and enforces LF + trailing newline.
"""

from __future__ import annotations

import os
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path, PurePosixPath

import tomlkit

from huginn.core.conflicts import ManifestConflictError, scan_text
from huginn.core.ids import next_task_id
from huginn.core.models import (
    RECURRENCES,
    SCHEMA_VERSION,
    TASK_PRIORITIES,
    TASK_STATUSES,
    Comment,
    Device,
    Handoff,
    ManifestData,
    Project,
    Subtask,
    Task,
)

__all__ = ["Manifest", "ManifestValidationError", "normalize_note_path"]


class ManifestValidationError(ValueError):
    pass


def _now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _advance_due(due: date | None, recurrence: str) -> date | None:
    if due is None:
        return None
    if recurrence == "day":
        from datetime import timedelta

        return due + timedelta(days=1)
    if recurrence == "week":
        from datetime import timedelta

        return due + timedelta(weeks=1)
    # month: same day next month, clamped to the target month's length.
    import calendar

    month = due.month + 1
    year = due.year + (month - 1) // 12
    month = (month - 1) % 12 + 1
    day = min(due.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def normalize_note_path(path: str) -> str:
    """Normalize to a repo-relative POSIX path; reject absolute/escaping paths."""
    posix = str(path).replace("\\", "/").strip()
    pure = PurePosixPath(posix)
    if pure.is_absolute() or not posix or posix.startswith("/"):
        raise ManifestValidationError(f"note path must be repo-relative: {path!r}")
    if ".." in pure.parts:
        raise ManifestValidationError(f"note path must not escape the repo: {path!r}")
    return posix


class Manifest:
    def __init__(self, doc, path: Path):
        self._doc = doc
        self.path = Path(path)
        self._data_cache: ManifestData | None = None

    def _invalidate(self) -> None:
        self._data_cache = None

    # -- construction -----------------------------------------------------
    @classmethod
    def create(
        cls,
        path: Path,
        name: str,
        storage_mode: str = "working_tree",
        device_alias: str | None = None,
        hostname: str = "",
        os_name: str = "",
        capabilities: list[str] | None = None,
        created_at: datetime | None = None,
    ) -> Manifest:
        doc = tomlkit.document()
        project = tomlkit.table()
        project.add("name", name)
        project.add("version", SCHEMA_VERSION)
        project.add("created_at", created_at or _now())
        project.add("storage_mode", storage_mode)
        doc.add("project", project)

        if device_alias:
            devices = tomlkit.table()
            device = tomlkit.table()
            device.add("hostname", hostname)
            device.add("os", os_name)
            caps = tomlkit.array()
            caps.extend(capabilities or [])
            device.add("capabilities", caps)
            devices.add(device_alias, device)
            doc.add("devices", devices)

        # NOTE: no empty [[tasks]] yet - an empty AoT serializes as
        # `tasks = []`, which reparses absorbed into the preceding table.
        # _tasks_aot() inserts the AoT at the canonical position on first add.

        # Pre-seed [files] so note subtables render in canonical order
        # (project, devices, tasks, files, scratchpads, doc) - §4.1.
        doc.add("files", tomlkit.table())
        doc.add("scratchpads", tomlkit.table())
        doc_content = tomlkit.table()
        doc_content.add("content", "")
        doc.add("doc", doc_content)
        manifest = cls(doc, Path(path))
        manifest.validate()
        return manifest

    @classmethod
    def load(cls, path: Path) -> Manifest:
        path = Path(path)
        text = path.read_text(encoding="utf-8")
        diagnostics = scan_text(text)
        if diagnostics:
            raise ManifestConflictError(diagnostics, path)
        try:
            doc = tomlkit.parse(text)
        except Exception as exc:  # tomlkit.TOMLKitError and friends
            raise ManifestValidationError(f"invalid TOML in {path}: {exc}") from exc
        manifest = cls(doc, path)
        manifest.validate()
        return manifest

    # -- validation -------------------------------------------------------
    def validate(self) -> None:
        project = self._doc.get("project")
        if project is None:
            raise ManifestValidationError("missing [project] section")
        if not str(project.get("name", "")).strip():
            raise ManifestValidationError("[project].name must not be empty")
        seen: set[str] = set()
        for raw in self._raw_tasks():
            task_id = str(raw.get("id", "")).strip()
            if not task_id:
                raise ManifestValidationError("task without an id in [[tasks]]")
            if task_id in seen:
                raise ManifestValidationError(f"duplicate task id: {task_id}")
            seen.add(task_id)
            if not str(raw.get("title", "")).strip():
                raise ManifestValidationError(f"task {task_id} has no title")
            status = str(raw.get("status", "todo"))
            if status not in TASK_STATUSES:
                raise ManifestValidationError(
                    f"task {task_id} status must be one of {TASK_STATUSES}, got {status!r}"
                )
            priority = raw.get("priority")
            if priority is not None and str(priority) not in TASK_PRIORITIES:
                raise ManifestValidationError(
                    f"task {task_id} priority must be one of {TASK_PRIORITIES}, got {priority!r}"
                )
            due = raw.get("due")
            if due is not None and not isinstance(due, date):
                try:
                    date.fromisoformat(str(due))
                except ValueError as exc:
                    raise ManifestValidationError(
                        f"task {task_id} due must be ISO date YYYY-MM-DD, got {due!r}"
                    ) from exc

    # -- raw accessors ------------------------------------------------------
    def _raw_tasks(self):
        tasks = self._doc.get("tasks")
        if tasks is None:
            return []
        return list(tasks)

    def _insert_tasks_aot(self, aot) -> None:
        """Insert the [[tasks]] AoT before [files]/[scratchpads]/[doc].

        Uses tomlkit Container._insert_at when available so the container's
        key->index map stays consistent (plain body.insert corrupts lookups
        such as doc["files"] in the same session).
        """
        body = self._doc.body
        for anchor in ("files", "scratchpads", "doc"):
            for index, (key, _value) in enumerate(body):
                if key is not None and getattr(key, "key", None) == anchor:
                    insert_at = getattr(self._doc, "_insert_at", None)
                    if insert_at is not None:
                        insert_at(index, "tasks", aot)
                    else:
                        from tomlkit.items import SingleKey

                        body.insert(index, (SingleKey("tasks"), aot))
                    return
        self._doc.add("tasks", aot)

    def _tasks_aot(self, create: bool = False):
        from tomlkit.items import AoT, Array

        tasks = self._doc.get("tasks")
        if tasks is None:
            if not create:
                return None
            aot = tomlkit.aot()
            self._insert_tasks_aot(aot)
            return aot
        if isinstance(tasks, AoT):
            return tasks
        if isinstance(tasks, Array):
            # Inline `tasks = [{...}, ...]` (or legacy `tasks = []` written
            # by older Huginn): convert to a real AoT at canonical position.
            aot = tomlkit.aot()
            for item in list(tasks):
                table = tomlkit.table()
                for key, value in dict(item).items():
                    table.add(key, value)
                aot.append(table)
            replaced = False
            for index, (key, _value) in enumerate(self._doc.body):
                if key is not None and getattr(key, "key", None) == "tasks":
                    self._doc.body[index] = (key, aot)
                    replaced = True
                    break
            if not replaced:
                with_feedback = self._doc
                try:
                    with_feedback.remove("tasks")
                except Exception:
                    pass
                self._insert_tasks_aot(aot)
            else:
                # Moved into canonical position is unnecessary here: a
                # body-level array already sits where the user put it.
                pass
            return aot
        return tasks

    # -- model snapshot -----------------------------------------------------
    def to_data(self) -> ManifestData:
        if self._data_cache is not None:
            return self._data_cache
        project_raw = self._doc.get("project", {})
        project = Project(
            name=str(project_raw.get("name", "")),
            version=str(project_raw.get("version", SCHEMA_VERSION)),
            created_at=project_raw.get("created_at"),
            storage_mode=str(project_raw.get("storage_mode", "working_tree")),
        )
        devices: dict[str, Device] = {}
        for alias, raw in dict(self._doc.get("devices", {})).items():
            devices[str(alias)] = Device(
                hostname=str(raw.get("hostname", "")),
                os=str(raw.get("os", "")),
                capabilities=[str(c) for c in raw.get("capabilities", [])],
            )
        tasks: list[Task] = []
        for raw in self._raw_tasks():
            tasks.append(
                Task(
                    id=str(raw["id"]),
                    title=str(raw["title"]),
                    status=str(raw.get("status", "todo")),
                    device=str(raw.get("device", "@any")),
                    tags=[str(t) for t in raw.get("tags", [])],
                    file=(str(raw["file"]) if raw.get("file") else None),
                    assignee=(str(raw["assignee"]) if raw.get("assignee") else None),
                    priority=(str(raw["priority"]) if raw.get("priority") else None),
                    due=raw.get("due"),
                    comments=[
                        Comment(
                            author=str(c.get("author", "")),
                            text=str(c.get("text", "")),
                            created_at=c.get("created_at"),
                        )
                        for c in (raw.get("comments") or [])
                    ],
                    subtasks=[
                        Subtask(title=str(s.get("title", "")), done=bool(s.get("done", False)))
                        for s in (raw.get("subtasks") or [])
                    ],
                    recurrence=(str(raw["recurrence"]) if raw.get("recurrence") else None),
                    recurrence_of=(
                        str(raw["recurrence_of"]) if raw.get("recurrence_of") else None
                    ),
                    cmd=(str(raw["cmd"]) if raw.get("cmd") else None),
                    created_at=raw.get("created_at"),
                    updated_at=raw.get("updated_at"),
                )
            )
        notes = {
            str(k): str(v.get("note", ""))
            for k, v in dict(self._doc.get("files", {})).items()
        }
        scratchpads = {
            str(k): str(v) for k, v in dict(self._doc.get("scratchpads", {})).items()
        }
        doc_text = str(self._doc.get("doc", {}).get("content", ""))
        handoff = None
        raw_handoff = self._doc.get("handoff")
        if raw_handoff:
            handoff = Handoff(
                source_device=str(raw_handoff.get("source_device", "")),
                target_device=str(raw_handoff.get("target_device", "")),
                branch=str(raw_handoff.get("branch", "")),
                summary=str(raw_handoff.get("summary", "")),
                created_at=raw_handoff.get("created_at"),
                dirty_files=[str(d) for d in raw_handoff.get("dirty_files", [])],
                wip_ref=(str(raw_handoff["wip_ref"]) if raw_handoff.get("wip_ref") else None),
            )
        data = ManifestData(
            project=project,
            devices=devices,
            tasks=tasks,
            file_notes=notes,
            scratchpads=scratchpads,
            doc=doc_text,
            handoff=handoff,
        )
        self._data_cache = data
        return data

    @property
    def project(self) -> Project:
        return self.to_data().project

    @property
    def tasks(self) -> list[Task]:
        return self.to_data().tasks

    def _all_task_ids(self) -> list[str]:
        """Live + archived IDs, so archived IDs are never reused."""
        ids = [t.id for t in self.tasks]
        archive = self._doc.get("archive")
        if archive is not None:
            for raw in archive:
                if raw.get("id"):
                    ids.append(str(raw["id"]))
        return ids

    def get_task(self, task_id: str) -> Task | None:
        for task in self.tasks:
            if task.id == task_id:
                return task
        return None

    # -- mutations (operate on the tomlkit doc to preserve comments) -------
    def add_task(
        self,
        title: str,
        device: str = "@any",
        tags: list[str] | None = None,
        file: str | None = None,
        assignee: str | None = None,
        priority: str | None = None,
        due: date | str | None = None,
        recurrence: str | None = None,
        subtasks: list[str] | None = None,
        recurrence_of: str | None = None,
        cmd: str | None = None,
        created_at: datetime | None = None,
    ) -> Task:
        if not title.strip():
            raise ManifestValidationError("task title must not be empty")
        task_id = next_task_id(self._all_task_ids())
        now = created_at or _now()
        table = tomlkit.table()
        table.add("id", task_id)
        table.add("title", title)
        table.add("status", "todo")
        table.add("device", device or "@any")
        if tags:
            arr = tomlkit.array()
            arr.extend(tags)
            table.add("tags", arr)
        if file:
            table.add("file", normalize_note_path(file))
        if assignee:
            table.add("assignee", assignee)
        if priority is not None:
            if priority not in TASK_PRIORITIES:
                raise ManifestValidationError(
                    f"priority must be one of {TASK_PRIORITIES}, got {priority!r}"
                )
            table.add("priority", priority)
        if due is not None:
            due_date = date.fromisoformat(str(due)) if isinstance(due, str) else due
            table.add("due", due_date)
        if recurrence is not None:
            if recurrence not in RECURRENCES:
                raise ManifestValidationError(
                    f"recurrence must be one of {RECURRENCES}, got {recurrence!r}"
                )
            table.add("recurrence", recurrence)
        if recurrence_of:
            table.add("recurrence_of", recurrence_of)
        if cmd:
            table.add("cmd", cmd)
        if subtasks:
            subs = tomlkit.aot()
            for sub_title in subtasks:
                sub = tomlkit.table()
                sub.add("title", sub_title)
                sub.add("done", False)
                subs.append(sub)
            table.add("subtasks", subs)
        table.add("created_at", now)
        table.add("updated_at", now)
        aot = self._tasks_aot(create=True)
        if len(aot) > 0:  # blank line separator before subsequent [[tasks]]
            try:
                table.trivia.indent = "\n"
            except Exception:
                pass
        aot.append(table)
        self._invalidate()
        return self.get_task(task_id)  # type: ignore[return-value]

    def update_task(self, task_id: str, **changes) -> Task:
        allowed = {
            "title", "status", "device", "tags", "file",
            "assignee", "priority", "due", "recurrence", "recurrence_of", "cmd",
        }
        unknown = set(changes) - allowed
        if unknown:
            raise ManifestValidationError(f"unknown task fields: {sorted(unknown)}")
        for raw in self._raw_tasks():
            if str(raw.get("id")) == task_id:
                if "status" in changes and changes["status"] not in TASK_STATUSES:
                    raise ManifestValidationError(
                        f"status must be one of {TASK_STATUSES}, got {changes['status']!r}"
                    )
                for key, value in changes.items():
                    if key == "tags":
                        arr = tomlkit.array()
                        arr.extend(value or [])
                        raw[key] = arr
                    elif key == "file" and value:
                        raw[key] = normalize_note_path(value)
                    elif (
                        key in ("file", "assignee", "due", "recurrence_of", "cmd")
                        and value is None
                    ):
                        raw.pop(key, None)
                    elif key == "priority":
                        if value is not None and value not in TASK_PRIORITIES:
                            raise ManifestValidationError(
                                f"priority must be one of {TASK_PRIORITIES} or None, got {value!r}"
                            )
                        if value is None:
                            raw.pop(key, None)
                        else:
                            raw[key] = value
                    elif key == "recurrence":
                        if value is not None and value not in RECURRENCES:
                            raise ManifestValidationError(
                                f"recurrence must be one of {RECURRENCES} or None, got {value!r}"
                            )
                        if value is None:
                            raw.pop(key, None)
                        else:
                            raw[key] = value
                    elif key == "due":
                        raw[key] = (
                            date.fromisoformat(str(value)) if isinstance(value, str) else value
                        )
                    else:
                        raw[key] = value
                raw["updated_at"] = _now()
                self._invalidate()
                self.validate()
                return self.get_task(task_id)  # type: ignore[return-value]
        raise ManifestValidationError(f"no such task: {task_id}")

    def set_task_status(self, task_id: str, status: str) -> Task:
        return self.update_task(task_id, status=status)

    def add_comment(
        self,
        task_id: str,
        author: str,
        text: str,
        created_at: datetime | None = None,
    ) -> Comment:
        if not author.strip():
            raise ManifestValidationError("comment author must not be empty")
        if not text.strip():
            raise ManifestValidationError("comment text must not be empty")
        for raw in self._raw_tasks():
            if str(raw.get("id")) == task_id:
                comments = raw.get("comments")
                if comments is None:

                    comments = tomlkit.aot()
                    raw["comments"] = comments
                table = tomlkit.table()
                table.add("author", author)
                table.add("text", text)
                table.add("created_at", created_at or _now())
                comments.append(table)
                self._invalidate()
                task = self.get_task(task_id)
                assert task is not None
                return task.comments[-1]
        raise ManifestValidationError(f"no such task: {task_id}")

    def _raw_task(self, task_id: str):
        for raw in self._raw_tasks():
            if str(raw.get("id")) == task_id:
                return raw
        raise ManifestValidationError(f"no such task: {task_id}")

    def add_subtask(self, task_id: str, title: str) -> Subtask:
        if not title.strip():
            raise ManifestValidationError("subtask title must not be empty")
        raw = self._raw_task(task_id)
        subs = raw.get("subtasks")
        if subs is None:
            subs = tomlkit.aot()
            raw["subtasks"] = subs
        table = tomlkit.table()
        table.add("title", title)
        table.add("done", False)
        subs.append(table)
        self._invalidate()
        task = self.get_task(task_id)
        assert task is not None
        return task.subtasks[-1]

    def set_subtask_done(self, task_id: str, index: int, done: bool = True) -> Subtask:
        """index is 1-based, matching `huginn subtask done <id> <n>`."""
        raw = self._raw_task(task_id)
        subs = raw.get("subtasks") or []
        if index < 1 or index > len(subs):
            raise ManifestValidationError(
                f"task {task_id} subtask index out of range: {index}"
            )
        subs[index - 1]["done"] = done
        self._invalidate()
        task = self.get_task(task_id)
        assert task is not None
        return task.subtasks[index - 1]

    def mark_done_with_recurrence(self, task_id: str) -> tuple[Task, Task | None]:
        """Mark done; for recurring tasks spawn the next todo instance."""
        task = self.set_task_status(task_id, "done")
        if not task.recurrence:
            return task, None
        next_due = _advance_due(task.due, task.recurrence)
        clone = self.add_task(
            task.title,
            device=task.device,
            tags=list(task.tags),
            file=task.file,
            assignee=task.assignee,
            priority=task.priority,
            due=next_due,
            recurrence=task.recurrence,
            recurrence_of=task.id,
            cmd=task.cmd,
            subtasks=[s.title for s in task.subtasks],
        )
        return task, clone

    def delete_task(self, task_id: str) -> Task:
        for raw in self._raw_tasks():
            if str(raw.get("id")) == task_id:
                task = self.get_task(task_id)
                aot = self._tasks_aot()
                # tomlkit AoT supports remove() by element in recent versions;
                # fall back to body manipulation via the underlying list.
                try:
                    aot.remove(raw)  # type: ignore[attr-defined]
                except Exception:
                    body = aot.body  # type: ignore[attr-defined]
                    for i, item in enumerate(body):
                        if item is raw or dict(item) == dict(raw):
                            del body[i]
                            break
                self._invalidate()
                return task  # type: ignore[return-value]
        raise ManifestValidationError(f"no such task: {task_id}")

    def archive_done_tasks(self) -> list[Task]:
        """Move done tasks into a trailing [archive] AoT in a single pass."""
        done = [t for t in self.tasks if t.status == "done"]
        if not done:
            return []
        if "archive" not in self._doc:
            self._doc.add("archive", tomlkit.aot())
        archive_aot = self._doc["archive"]
        done_ids = {t.id for t in done}
        aot = self._tasks_aot()
        to_remove = []
        for raw in list(self._raw_tasks()):
            if str(raw.get("id")) in done_ids:
                table = tomlkit.table()
                for key, value in dict(raw).items():
                    table.add(key, value)
                archive_aot.append(table)
                to_remove.append(raw)
        if aot is not None and to_remove:
            body = getattr(aot, "body", None)
            if isinstance(body, list):
                remove_ids = {id(r) for r in to_remove}
                aot.body[:] = [item for item in body if id(item) not in remove_ids]
            else:
                for raw in to_remove:
                    aot.remove(raw)
        self._invalidate()
        return done

    def set_project_name(self, name: str) -> None:
        if not name.strip():
            raise ManifestValidationError("project name must not be empty")
        self._doc["project"]["name"] = name
        self._invalidate()

    def upsert_device(
        self,
        alias: str,
        hostname: str = "",
        os_name: str = "",
        capabilities: list[str] | None = None,
    ) -> Device:
        if "devices" not in self._doc:
            self._doc.add("devices", tomlkit.table())
        devices = self._doc["devices"]
        if alias not in devices:
            table = tomlkit.table()
            table.add("hostname", hostname)
            table.add("os", os_name)
            caps = tomlkit.array()
            caps.extend(capabilities or [])
            table.add("capabilities", caps)
            devices.add(alias, table)
        else:
            raw = devices[alias]
            if hostname:
                raw["hostname"] = hostname
            if os_name:
                raw["os"] = os_name
            if capabilities is not None:
                caps = tomlkit.array()
                caps.extend(capabilities)
                raw["capabilities"] = caps
        self._invalidate()
        return self.to_data().devices[alias]

    def get_note(self, path: str) -> str | None:
        key = normalize_note_path(path)
        files = self._doc.get("files", {})
        raw = files.get(key) if hasattr(files, "get") else None
        return str(raw.get("note", "")) if raw is not None else None

    def set_note(self, path: str, note: str | None) -> None:
        key = normalize_note_path(path)
        if "files" not in self._doc:
            self._doc.add("files", tomlkit.table())
        files = self._doc["files"]
        if note is None or note == "":
            if key in files:
                del files[key]
                self._invalidate()
            return
        if key in files:
            files[key]["note"] = note
            self._invalidate()
            return
        # Insert keeping [files.*] keys lexicographically sorted (PLAN §4.1).
        existing = {str(k): v for k, v in dict(files).items()}
        if all(key > k for k in existing):
            table = tomlkit.table()
            table.add("note", note)
            files.add(key, table)
        else:
            rebuilt = tomlkit.table()
            rebuilt["__is_super_table__"] = False  # placeholder removed below
            del rebuilt["__is_super_table__"]
            combined = {**existing, key: None}
            for name in sorted(combined):
                if name == key:
                    table = tomlkit.table()
                    table.add("note", note)
                    rebuilt.add(name, table)
                else:
                    rebuilt.add(name, existing[name])
            self._doc["files"] = rebuilt
        self._invalidate()

    def get_scratchpad(self, tab: str = "shared") -> str:
        return str(self._doc.get("scratchpads", {}).get(tab, ""))

    def set_scratchpad(self, tab: str, content: str) -> None:
        if "scratchpads" not in self._doc:
            self._doc.add("scratchpads", tomlkit.table())
        self._doc["scratchpads"][tab] = content
        self._invalidate()

    def delete_scratchpad(self, tab: str) -> None:
        if "scratchpads" in self._doc and tab in self._doc["scratchpads"]:
            del self._doc["scratchpads"][tab]
            self._invalidate()

    @property
    def doc_content(self) -> str:
        return str(self._doc.get("doc", {}).get("content", ""))

    def set_doc(self, content: str) -> None:
        if "doc" not in self._doc:
            table = tomlkit.table()
            table.add("content", content)
            self._doc.add("doc", table)
        else:
            self._doc["doc"]["content"] = content
        self._invalidate()

    def set_handoff(self, handoff: Handoff) -> None:
        table = tomlkit.table()
        table.add("source_device", handoff.source_device)
        table.add("target_device", handoff.target_device)
        table.add("branch", handoff.branch)
        if handoff.dirty_files:
            arr = tomlkit.array()
            arr.extend(handoff.dirty_files)
            table.add("dirty_files", arr)
        table.add("summary", handoff.summary)
        if handoff.wip_ref:
            table.add("wip_ref", handoff.wip_ref)
        table.add("created_at", handoff.created_at or _now())
        self._doc["handoff"] = table
        self._invalidate()

    def clear_handoff(self) -> None:
        if "handoff" in self._doc:
            del self._doc["handoff"]
            self._invalidate()

    # -- serialization ------------------------------------------------------
    def render(self) -> str:
        text = tomlkit.dumps(self._doc).replace("\r\n", "\n")
        return text if text.endswith("\n") else text + "\n"

    def save(self, path: Path | None = None) -> Path:
        self.validate()
        target = Path(path or self.path)
        target.parent.mkdir(parents=True, exist_ok=True)
        text = self.render()
        fd, tmp_name = tempfile.mkstemp(
            dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, target)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        self.path = target
        return target
