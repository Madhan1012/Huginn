"""Structured three-way merge for .tasks (Milestone 4.3).

Used as a git merge driver (`.tasks merge=huginn`) and by the shadow-ref
engine when refs diverge. Tasks merge by stable ID; comments union
append-only; notes/scratchpads/doc/project/handoff use field-level
three-way rules. Genuinely ambiguous same-field edits are reported as
conflicts (current side wins in the output) with exit-style failure.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from huginn.core.manifest import Manifest

_TASK_FIELDS = (
    "title", "status", "device", "tags", "file",
    "assignee", "priority", "due", "recurrence", "cmd",
)


def _load_text(text: str, name: str) -> Manifest:
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / name
        path.write_text(text, encoding="utf-8", newline="\n")
        return Manifest.load(path)


def _three_way(ancestor, current, other, label: str, conflicts: list[str]):
    """Return merged scalar/list value or record a conflict (keep current)."""
    if current == other:
        return current
    if ancestor == current:
        return other
    if ancestor == other:
        return current
    conflicts.append(label)
    return current


def _merge_task_fields(anc, cur, oth, conflicts: list[str]) -> dict:
    merged: dict = {}
    for field in _TASK_FIELDS:
        a = getattr(anc, field) if anc else None
        c = getattr(cur, field)
        o = getattr(oth, field) if oth else None
        if field == "tags":
            a_list = list(a or [])
            c_list = list(c or [])
            o_list = list(o or [])
            if c_list == o_list:
                merged[field] = c_list
            elif a_list == c_list:
                merged[field] = o_list
            elif a_list == o_list:
                merged[field] = c_list
            else:  # union, current order first
                merged[field] = c_list + [t for t in o_list if t not in c_list]
            continue
        merged[field] = _three_way(a, c, o, f"{cur.id}.{field}", conflicts)
    return merged


def merge_manifests(
    ancestor_text: str, current_text: str, other_text: str
) -> tuple[bool, str, list[str]]:
    """Merge other into current relative to ancestor.

    Returns (ok, merged_text, conflicts). On conflict merged_text still
    contains all non-conflicting merges with current winning conflicts.
    """
    try:
        anc_m = _load_text(ancestor_text, "ancestor.tasks")
        cur_m = _load_text(current_text, "current.tasks")
        oth_m = _load_text(other_text, "other.tasks")
    except Exception as exc:
        return False, current_text, [f"unparseable operand: {exc}"]

    anc = anc_m.to_data()
    oth = oth_m.to_data()
    conflicts: list[str] = []
    anc_by_id = {t.id: t for t in anc.tasks}
    oth_by_id = {t.id: t for t in oth.tasks}
    cur_by_id = {t.id: t for t in cur_m.to_data().tasks}

    # --- tasks: deletions and additions -----------------------------------
    for task_id, anc_task in anc_by_id.items():
        if task_id not in oth_by_id and task_id in cur_by_id:
            if cur_by_id[task_id] == anc_task:
                cur_m.delete_task(task_id)
            else:
                conflicts.append(f"{task_id}: deleted on other side, modified here")
    remapped_ids: set[str] = set()
    for task_id, oth_task in oth_by_id.items():
        if task_id in anc_by_id:
            continue
        if task_id in cur_by_id and oth_task == cur_by_id[task_id]:
            continue  # same task added identically on both sides
        if task_id in cur_by_id:
            # ID collision: both sides minted tsk-NN independently for
            # different tasks. Keep the other task under a fresh local ID
            # (add_task assigns max+1) instead of falsely conflicting.
            remapped_ids.add(task_id)
        new = cur_m.add_task(
            oth_task.title, device=oth_task.device, tags=list(oth_task.tags),
            file=oth_task.file, assignee=oth_task.assignee,
            priority=oth_task.priority, due=oth_task.due,
            recurrence=oth_task.recurrence, recurrence_of=oth_task.recurrence_of,
            cmd=oth_task.cmd,
            subtasks=[s.title for s in oth_task.subtasks] or None,
            created_at=oth_task.created_at,
        )
        if oth_task.status != "todo":
            cur_m.update_task(new.id, status=oth_task.status)
        for i, sub in enumerate(oth_task.subtasks, start=1):
            if sub.done:
                cur_m.set_subtask_done(new.id, i)
        for c in oth_task.comments:
            cur_m.add_comment(new.id, c.author, c.text, created_at=c.created_at)

    # --- tasks: field merges + comment/subtask unions ----------------------
    cur_snapshot = {t.id: t for t in cur_m.to_data().tasks}
    for task_id, cur_task in cur_snapshot.items():
        if task_id in remapped_ids:
            continue  # other side's colliding task was re-added under a new ID
        base_task = anc_by_id.get(task_id)
        other_task = oth_by_id.get(task_id)
        if other_task is None:
            continue  # deleted on other side: handled in the deletion pass
        if base_task is None:
            # Added on both sides independently with the same ID (rare):
            # fall through to field merge with ancestor=None.
            merged = _merge_task_fields(None, cur_task, other_task, conflicts)
        elif cur_task == base_task:
            merged = {f: getattr(other_task, f) for f in _TASK_FIELDS}
        elif other_task == base_task:
            merged = {f: getattr(cur_task, f) for f in _TASK_FIELDS}
        elif cur_task == other_task:
            merged = {f: getattr(cur_task, f) for f in _TASK_FIELDS}
        else:
            merged = _merge_task_fields(base_task, cur_task, other_task, conflicts)
        changes = {
            f: merged[f] for f in _TASK_FIELDS
            if getattr(cur_task, f) != merged[f]
        }
        if changes:
            cur_m.update_task(task_id, **changes)
        # Comments: union by (author, text, created_at).
        existing = {
            (c.author, c.text, str(c.created_at)) for c in cur_task.comments
        }
        for c in other_task.comments:
            if (c.author, c.text, str(c.created_at)) not in existing:
                cur_m.add_comment(task_id, c.author, c.text, created_at=c.created_at)
        # Subtasks: union by title; done uses three-way per title.
        anc_subs = {s.title: s.done for s in (base_task.subtasks if base_task else [])}
        cur_subs = {s.title: s.done for s in cur_task.subtasks}
        for s in other_task.subtasks:
            if s.title not in cur_subs:
                cur_m.add_subtask(task_id, s.title)
                if s.done:
                    idx = [t.title for t in cur_m.get_task(task_id).subtasks].index(s.title) + 1  # type: ignore[union-attr]
                    cur_m.set_subtask_done(task_id, idx)
                cur_subs[s.title] = s.done
            else:
                merged_done = _three_way(
                    anc_subs.get(s.title, False), cur_subs[s.title], s.done,
                    f"{task_id}.subtask[{s.title}]", conflicts,
                )
                if merged_done != cur_subs[s.title]:
                    idx = [t.title for t in cur_task.subtasks].index(s.title) + 1
                    cur_m.set_subtask_done(task_id, idx, done=bool(merged_done))

    # --- file notes ---------------------------------------------------------
    all_note_paths = set(anc.file_notes) | set(oth.file_notes) | set(cur_m.to_data().file_notes)
    cur_notes = dict(cur_m.to_data().file_notes)
    for path in sorted(all_note_paths):
        merged = _three_way(
            anc.file_notes.get(path), cur_notes.get(path), oth.file_notes.get(path),
            f"files.{path}.note", conflicts,
        )
        if merged != cur_notes.get(path):
            cur_m.set_note(path, merged)

    # --- scratchpads ----------------------------------------------------------
    cur_data = cur_m.to_data()
    all_tabs = set(anc.scratchpads) | set(oth.scratchpads) | set(cur_data.scratchpads)
    for tab in sorted(all_tabs):
        merged = _three_way(
            anc.scratchpads.get(tab), cur_data.scratchpads.get(tab),
            oth.scratchpads.get(tab), f"scratchpads.{tab}", conflicts,
        )
        if merged != cur_data.scratchpads.get(tab):
            if merged is None:
                cur_m.delete_scratchpad(tab)
            else:
                cur_m.set_scratchpad(tab, merged)

    # --- doc / project / handoff ---------------------------------------------
    cur_data = cur_m.to_data()
    merged_doc = _three_way(anc.doc, cur_data.doc, oth.doc, "doc.content", conflicts)
    if merged_doc != cur_data.doc:
        cur_m.set_doc(merged_doc or "")
    merged_name = _three_way(
        anc.project.name, cur_data.project.name, oth.project.name,
        "project.name", conflicts,
    )
    if merged_name != cur_data.project.name:
        cur_m.set_project_name(merged_name or cur_data.project.name)

    def _handoff_key(h):
        return None if h is None else (
            h.source_device, h.target_device, h.branch, h.summary,
            tuple(h.dirty_files), h.wip_ref,
        )

    merged_handoff = _three_way(
        _handoff_key(anc.handoff), _handoff_key(cur_data.handoff),
        _handoff_key(oth.handoff), "handoff", conflicts,
    )
    merged_handoff_obj = None
    for candidate in (cur_data.handoff, oth.handoff, anc.handoff):
        if _handoff_key(candidate) == merged_handoff:
            merged_handoff_obj = candidate
            break
    if _handoff_key(cur_data.handoff) != merged_handoff:
        if merged_handoff_obj is None:
            cur_m.clear_handoff()
        else:
            cur_m.set_handoff(merged_handoff_obj)

    # --- devices: union aliases, capabilities union on both-changed ----------
    cur_data = cur_m.to_data()
    for alias, oth_dev in oth.devices.items():
        cur_dev = cur_data.devices.get(alias)
        if cur_dev is None:
            cur_m.upsert_device(
                alias, hostname=oth_dev.hostname, os_name=oth_dev.os,
                capabilities=list(oth_dev.capabilities),
            )
        else:
            anc_dev = anc.devices.get(alias)
            hostname = _three_way(
                anc_dev.hostname if anc_dev else None, cur_dev.hostname,
                oth_dev.hostname, f"devices.{alias}.hostname", conflicts,
            )
            caps = list(cur_dev.capabilities)
            for cap in oth_dev.capabilities:
                if cap not in caps:
                    caps.append(cap)
            cur_m.upsert_device(
                alias, hostname=hostname or cur_dev.hostname,
                os_name=cur_dev.os, capabilities=caps,
            )

    return (not conflicts, cur_m.render(), conflicts)
