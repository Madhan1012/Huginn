"""Deterministic monotonic task ID generation: tsk-01, tsk-02, ..."""

from __future__ import annotations

import re
from collections.abc import Iterable

_PATTERN = re.compile(r"^tsk-(\d+)$")


def numeric_suffix(task_id: str) -> int | None:
    match = _PATTERN.match(task_id.strip())
    return int(match.group(1)) if match else None


def resolve_task_id(existing_ids: Iterable[str], ref: str) -> str | None:
    """Resolve a user ref to a full ID: exact match or numeric shorthand.

    `1`, `01`, and `tsk-1` all resolve to `tsk-01` when that ID exists.
    """
    ids = list(existing_ids)
    ref = ref.strip()
    if ref in ids:
        return ref
    suffix = numeric_suffix(ref)
    if suffix is None and ref.isdigit():
        suffix = int(ref)
    if suffix is None:
        return None
    for task_id in ids:
        if numeric_suffix(task_id) == suffix:
            return task_id
    return None


def next_task_id(existing_ids: Iterable[str]) -> str:
    """Max existing numeric suffix + 1 (append-only; IDs are never reused)."""
    highest = 0
    for task_id in existing_ids:
        suffix = numeric_suffix(task_id)
        if suffix is not None and suffix > highest:
            highest = suffix
    return f"tsk-{highest + 1:02d}"
