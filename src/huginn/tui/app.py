"""Textual 3-pane dashboard (Milestone 3.4).

Header (branch/hardware/handoff) | file tree with badges | tasks,
detail pane, add-task input, search filter.
Keys: j/k navigate (ListView), Space toggle status, a add, f toggle
this-device/all, / search, Tab switch panes, q quit.
"""

from __future__ import annotations

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Input, ListItem, ListView, Static

from huginn.core.config import WorkspacePaths
from huginn.core.manifest import Manifest
from huginn.core.predicates import runnable_here
from huginn.git.repo import current_branch
from huginn.hardware.matcher import match_device
from huginn.hardware.probe import probe_hardware
from huginn.storage import db as storage_db
from huginn.storage.scanner import collect_entries, refresh_tasks_only

_NEXT_STATUS = {"todo": "in_progress", "in_progress": "done", "done": "todo"}


class HuginnApp(App):
    CSS = """
    #header { height: 1; padding: 0 1; background: $primary; color: $text; }
    #main { height: 1fr; }
    #files { width: 32%; border-right: solid $surface; }
    #right { width: 68%; }
    #task-list { height: 1fr; }
    #detail { height: 6; padding: 0 1; border-top: solid $surface; }
    Input { display: none; }
    Input.visible { display: block; }
    """
    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("space", "toggle_task", "Toggle task", priority=True),
        Binding("a", "focus_add", "Add task"),
        Binding("f", "toggle_filter", "This device / all"),
        Binding("/", "focus_search", "Search"),
        Binding("r", "reload_files", "Reload files"),
    ]

    def __init__(self, paths: WorkspacePaths) -> None:
        super().__init__()
        self.paths = paths
        self.show_all = False
        self.search_text = ""
        self._manifest: Manifest | None = None
        self._visible_ids: list[str] = []

    # -- data -------------------------------------------------------------
    def _load(self) -> None:
        self._manifest = Manifest.load(self.paths.manifest_path)

    def _profile(self):
        if self.paths.db_path.is_file():
            conn = storage_db.connect(self.paths.db_path)
            try:
                loaded = storage_db.load_device_cache(conn)
            except Exception:
                loaded = None
            finally:
                conn.close()
            if loaded:
                return loaded[0], loaded[1]
        return probe_hardware(), None

    def _tasks(self):
        assert self._manifest is not None
        data = self._manifest.to_data()
        if self.show_all:
            tasks = list(data.tasks)
        else:
            profile, alias = self._profile()
            alias = match_device(profile, data.devices) or alias
            tasks = [
                t for t in data.tasks
                if runnable_here(t.device, profile, matched_alias=alias, devices=data.devices)
            ]
        if self.search_text:
            needle = self.search_text.lower()
            tasks = [t for t in tasks if needle in t.title.lower() or needle in t.id]
        return tasks

    # -- layout -------------------------------------------------------------
    def compose(self) -> ComposeResult:
        yield Static("huginn", id="header")
        with Horizontal(id="main"):
            yield ListView(id="files")
            with Vertical(id="right"):
                yield ListView(id="task-list")
                yield Static("", id="detail")
        yield Input(placeholder="New task title… (Enter to add)", id="add-input")
        yield Input(placeholder="Search tasks… (Enter to filter)", id="search-input")

    def _file_paths(self) -> list[str]:
        if self.paths.db_path.is_file():
            conn = storage_db.connect(self.paths.db_path)
            try:
                rows = conn.execute(
                    "SELECT path FROM files WHERE is_dir = 0 ORDER BY path"
                ).fetchall()
                if rows:
                    return [str(r[0]) for r in rows]
            except Exception:
                pass
            finally:
                conn.close()
        return [
            p for p, (_s, _m, is_dir) in sorted(collect_entries(self.paths.repo_root).items())
            if not is_dir
        ]

    def on_mount(self) -> None:
        self._load()
        self.refresh_files()
        self.refresh_all()
        self.query_one("#task-list", ListView).focus()

    # -- rendering ----------------------------------------------------------
    def refresh_files(self) -> None:
        assert self._manifest is not None
        data = self._manifest.to_data()
        counts: dict[str, int] = {}
        for t in data.tasks:
            if t.file:
                counts[t.file] = counts.get(t.file, 0) + 1
        files_view = self.query_one("#files", ListView)
        files_view.clear()
        for path in self._file_paths():
            badges = []
            if path in data.file_notes:
                badges.append("note")
            if counts.get(path):
                badges.append(f"t{counts[path]}")
            label = path + (f"  [{','.join(badges)}]" if badges else "")
            files_view.append(ListItem(Static(label)))

    def refresh_all(self) -> None:
        assert self._manifest is not None
        data = self._manifest.to_data()
        profile, alias = self._profile()
        alias = match_device(profile, data.devices) or alias
        branch = current_branch(self.paths.repo_root) or "-"
        header = f"{data.project.name} @ {branch}   {profile.summary()}"
        if data.handoff:
            header += f"   HANDOFF {data.handoff.source_device}->{data.handoff.target_device}"
        self.query_one("#header", Static).update(header)

        tasks_view = self.query_one("#task-list", ListView)
        tasks_view.clear()
        self._visible_ids = []
        for t in self._tasks():
            self._visible_ids.append(t.id)
            mark = "x" if t.status == "done" else ("~" if t.status == "in_progress" else " ")
            tasks_view.append(ListItem(Static(f"[{mark}] {t.id} {t.title}  ({t.device})")))

    def action_reload_files(self) -> None:
        self._load()
        self.refresh_files()
        self.refresh_all()

    def _persist(self) -> None:
        assert self._manifest is not None
        self._manifest.save()
        data = self._manifest.to_data()
        profile, alias = self._profile()
        alias = match_device(profile, data.devices) or alias
        refresh_tasks_only(
            self.paths, data, profile=profile, matched_alias=alias, devices=data.devices
        )

    # -- actions --------------------------------------------------------------
    def action_toggle_filter(self) -> None:
        self.show_all = not self.show_all
        self.refresh_all()

    def action_focus_add(self) -> None:
        self.query_one("#add-input", Input).add_class("visible")
        self.query_one("#add-input", Input).focus()

    def action_focus_search(self) -> None:
        self.query_one("#search-input", Input).add_class("visible")
        self.query_one("#search-input", Input).focus()

    async def action_toggle_task(self) -> None:
        tasks_view = self.query_one("#task-list", ListView)
        if self.focused is not tasks_view or not self._visible_ids:
            return
        index = tasks_view.index or 0
        if index >= len(self._visible_ids):
            return
        assert self._manifest is not None
        task_id = self._visible_ids[index]
        task = self._manifest.get_task(task_id)
        if task is None:
            return
        self._manifest.set_task_status(task_id, _NEXT_STATUS[task.status])
        self._persist()
        self.refresh_all()
        detail = (
            f"{task_id}: {task.title}\nstatus -> {_NEXT_STATUS[task.status]}"
        )
        self.query_one("#detail", Static).update(detail)

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        assert self._manifest is not None
        if event.list_view.id == "task-list":
            index = event.list_view.index or 0
            if index < len(self._visible_ids):
                task_id = self._visible_ids[index]
                task = self._manifest.get_task(task_id)
                if task:
                    extra = f"\nfile: {task.file}" if task.file else ""
                    self.query_one("#detail", Static).update(
                        f"{task.id} [{task.status}] {task.title}{extra}"
                    )
        elif event.list_view.id == "files":
            item = event.item
            label = str(item.query_one(Static).render()).strip() if item else ""
            path = label.split("  [")[0]
            note = self._manifest.get_note(path) or "(no note)"
            self.query_one("#detail", Static).update(f"{path}\n{note}")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        assert self._manifest is not None
        value = event.value.strip()
        event.input.remove_class("visible")
        event.input.value = ""
        self.query_one("#task-list", ListView).focus()
        if not value:
            return
        if event.input.id == "add-input":
            self._manifest.add_task(value)
            self._persist()
        elif event.input.id == "search-input":
            self.search_text = value
        self.refresh_all()


def run_tui(paths: WorkspacePaths) -> None:
    HuginnApp(paths).run()
