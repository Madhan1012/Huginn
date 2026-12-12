import asyncio

from textual.widgets import ListView

from huginn.core.config import WorkspacePaths
from huginn.core.manifest import Manifest
from huginn.tui.app import HuginnApp


def _setup(tmp_path):
    paths = WorkspacePaths.for_root(tmp_path, "working_tree")
    paths.ensure_dirs()
    manifest = Manifest.create(
        paths.manifest_path, "demo", device_alias="laptop",
        hostname="h", os_name="linux", capabilities=["@linux"],
    )
    manifest.add_task("first task")
    manifest.add_task("second task")
    manifest.save()
    (tmp_path / "a.py").write_text("x=1\n", encoding="utf-8")
    return paths


def test_tui_renders_and_quits(tmp_path):
    paths = _setup(tmp_path)

    async def scenario():
        app = HuginnApp(paths)
        async with app.run_test() as pilot:
            await pilot.pause()
            tasks = app.query_one("#task-list", ListView)
            assert len(list(tasks.children)) == 2
            header = str(app.query_one("#header").render())
            assert "demo" in header
            await pilot.press("q")

    asyncio.run(scenario())


def test_tui_space_toggles_first_task(tmp_path):
    paths = _setup(tmp_path)

    async def scenario():
        app = HuginnApp(paths)
        async with app.run_test() as pilot:
            await pilot.pause()
            app.query_one("#task-list", ListView).focus()
            await pilot.pause()
            await pilot.press("space")
            await pilot.pause()
            await pilot.press("q")

    asyncio.run(scenario())
    data = Manifest.load(paths.manifest_path).to_data()
    assert data.tasks[0].status == "in_progress"
    assert data.tasks[1].status == "todo"


def test_tui_add_task_via_a_key(tmp_path):
    paths = _setup(tmp_path)

    async def scenario():
        app = HuginnApp(paths)
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("a")
            await pilot.pause()
            await pilot.press(*"third task")
            await pilot.press("enter")
            await pilot.pause()
            await pilot.press("q")

    asyncio.run(scenario())
    titles = [t.title for t in Manifest.load(paths.manifest_path).to_data().tasks]
    assert "third task" in titles
