"""Deterministic monotonic task ID generation: tsk-01, tsk-02, ..."""

from __future__ import annotations

import re
from collections.abc import Iterable

_PATTERN = re.compile(r"^tsk-(\d+)$")


def numeric_suffix(task_id: str) -> int | None:
    match = _PATTERN.match(task_id.strip())
    return int(match.group(1)) if match else None


def next_task_id(existing_ids: Iterable[str]) -> str:
    """Max existing numeric suffix + 1 (append-only; IDs are never reused)."""
    highest = 0
    for task_id in existing_ids:
        suffix = numeric_suffix(task_id)
        if suffix is not None and suffix > highest:
            highest = suffix
    return f"tsk-{highest + 1:02d}"
