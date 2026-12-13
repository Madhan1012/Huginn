"""Dataclass models for the .tasks manifest (PLAN §4.1)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal

TaskStatus = Literal["todo", "in_progress", "done"]
TASK_STATUSES: tuple[str, ...] = ("todo", "in_progress", "done")
TASK_PRIORITIES: tuple[str, ...] = ("low", "normal", "high")
RECURRENCES: tuple[str, ...] = ("day", "week", "month")
STORAGE_MODES: tuple[str, ...] = ("working_tree", "shadow")
SCHEMA_VERSION = "1.0.0"


@dataclass
class Project:
    name: str
    version: str = SCHEMA_VERSION
    created_at: datetime | None = None
    storage_mode: str = "working_tree"

    def __post_init__(self) -> None:
        if self.storage_mode not in STORAGE_MODES:
            raise ValueError(
                f"storage_mode must be one of {STORAGE_MODES}, got {self.storage_mode!r}"
            )


@dataclass
class Device:
    hostname: str = ""
    os: str = ""
    capabilities: list[str] = field(default_factory=list)


@dataclass
class Comment:
    author: str
    text: str
    created_at: datetime | None = None


@dataclass
class Subtask:
    title: str
    done: bool = False


@dataclass
class Task:
    id: str
    title: str
    status: str = "todo"
    device: str = "@any"
    tags: list[str] = field(default_factory=list)
    file: str | None = None
    assignee: str | None = None
    priority: str | None = None
    due: date | None = None
    comments: list[Comment] = field(default_factory=list)
    subtasks: list[Subtask] = field(default_factory=list)
    recurrence: str | None = None
    recurrence_of: str | None = None
    cmd: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.status not in TASK_STATUSES:
            raise ValueError(f"task status must be one of {TASK_STATUSES}, got {self.status!r}")
        if self.priority is not None and self.priority not in TASK_PRIORITIES:
            raise ValueError(
                f"task priority must be one of {TASK_PRIORITIES} or None, got {self.priority!r}"
            )
        if self.recurrence is not None and self.recurrence not in RECURRENCES:
            raise ValueError(
                f"recurrence must be one of {RECURRENCES} or None, got {self.recurrence!r}"
            )
        if isinstance(self.due, str):
            self.due = date.fromisoformat(self.due)
        if not self.title.strip():
            raise ValueError("task title must not be empty")


@dataclass
class Handoff:
    source_device: str
    target_device: str
    branch: str
    summary: str
    created_at: datetime | None = None
    dirty_files: list[str] = field(default_factory=list)
    wip_ref: str | None = None


@dataclass
class ManifestData:
    """Plain-data snapshot of a manifest (no tomlkit types)."""

    project: Project
    devices: dict[str, Device] = field(default_factory=dict)
    tasks: list[Task] = field(default_factory=list)
    file_notes: dict[str, str] = field(default_factory=dict)
    scratchpads: dict[str, str] = field(default_factory=dict)
    doc: str = ""
    handoff: Handoff | None = None
