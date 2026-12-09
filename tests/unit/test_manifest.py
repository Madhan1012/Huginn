import pytest

from huginn.core.ids import next_task_id
from huginn.core.manifest import Manifest, ManifestValidationError, normalize_note_path


def test_next_task_id_monotonic():
    assert next_task_id([]) == "tsk-01"
    assert next_task_id(["tsk-01", "tsk-02"]) == "tsk-03"
    assert next_task_id(["tsk-09", "other", "tsk-10"]) == "tsk-11"
    assert next_task_id(["tsk-99"]) == "tsk-100"


def test_round_trip_preserves_comments(tmp_path):
    path = tmp_path / ".tasks"
    path.write_text(
        '# my hand-written comment\n[project]\nname = "demo"  # inline\nversion = "1.0.0"\n\n'
        '[[tasks]]\nid = "tsk-01"\ntitle = "first"\nstatus = "todo"\ndevice = "@any"\n',
        encoding="utf-8",
    )
    manifest = Manifest.load(path)
    added = manifest.add_task("second", tags=["gpu"], file="src/main.py")
    assert added.id == "tsk-02"
    manifest.save()
    text = path.read_text(encoding="utf-8")
    assert "# my hand-written comment" in text
    assert "# inline" in text
    assert text.endswith("\n") and "\r" not in text
    reloaded = Manifest.load(path)
    assert [t.title for t in reloaded.tasks] == ["first", "second"]
    assert reloaded.tasks[1].tags == ["gpu"]


def test_create_and_canonical_order(tmp_path):
    path = tmp_path / ".tasks"
    manifest = Manifest.create(
        path, "demo", device_alias="laptop", hostname="h", os_name="linux",
        capabilities=["@linux"],
    )
    manifest.add_task("a")
    manifest.set_note("b.py", "note b")
    manifest.set_note("a.py", "note a")
    manifest.set_scratchpad("shared", "ls\n")
    manifest.set_doc("# Doc\n")
    manifest.save()
    text = path.read_text(encoding="utf-8")
    sections = (
        "[project]", "[devices.laptop]", "[[tasks]]",
        '[files."a.py"]', "[scratchpads]", "[doc]",
    )
    order = [text.index(s) for s in sections]
    assert order == sorted(order)
    assert text.index('[files."a.py"]') < text.index('[files."b.py"]')  # sorted keys
    data = Manifest.load(path).to_data()
    assert data.scratchpads["shared"] == "ls\n"
    assert data.doc == "# Doc\n"
    assert data.file_notes == {"a.py": "note a", "b.py": "note b"}


def test_conflict_markers_raise_with_section(tmp_path):
    from huginn.core.conflicts import ManifestConflictError

    path = tmp_path / ".tasks"
    body = (
        '[project]\nname = "demo"\n\n[doc]\ncontent = """\n<<<<<<< HEAD\nours\n'
        "=======\ntheirs\n>>>>>>> branch\n\"\"\"\n"
    )
    path.write_text(body, encoding="utf-8")
    with pytest.raises(ManifestConflictError) as excinfo:
        Manifest.load(path)
    diagnostics = excinfo.value.diagnostics
    assert [d.marker for d in diagnostics] == ["<<<<<<<", "=======", ">>>>>>>"]
    assert all(d.section == "doc.content" or d.section == "doc" for d in diagnostics)
    assert "huginn doctor" in str(excinfo.value)


def test_add_after_reload_of_empty_tasks(tmp_path):
    # Regression: an empty AoT serializes as `tasks = []` (plain Array on
    # reload); appending must still render valid [[tasks]] TOML.
    path = tmp_path / ".tasks"
    Manifest.create(path, "demo").save()
    manifest = Manifest.load(path)
    task = manifest.add_task("first", tags=["x"])
    manifest.save()
    assert "[[tasks]]" in path.read_text(encoding="utf-8")
    assert Manifest.load(path).tasks[0].id == task.id


def test_canonical_order_after_reload_adds(tmp_path):
    # Regression: [[tasks]] must stay between [devices.*] and [files.*]
    # across save/load/add cycles (empty-AoT serialization pitfall).
    path = tmp_path / ".tasks"
    Manifest.create(path, "demo", device_alias="laptop", hostname="h").save()
    for title in ("one", "two"):
        manifest = Manifest.load(path)
        manifest.add_task(title)
        manifest.set_note("a.py", "n")
        manifest.save()
    text = path.read_text(encoding="utf-8")
    assert text.index("[devices.laptop]") < text.index("[[tasks]]")
    assert text.index("[[tasks]]") < text.index('[files."a.py"]')
    assert [t.title for t in Manifest.load(path).tasks] == ["one", "two"]


def test_prose_dividers_are_not_conflict_markers(tmp_path):
    # Regression: '====' dividers (7+ '=') inside [doc] content must not
    # be treated as the '=======' separator of a merge conflict.
    from huginn.core.conflicts import scan_text

    body = (
        '[project]\nname = "demo"\n\n[doc]\ncontent = """\nTitle\n'
        "================\nbody\n=======\nafter-7-div-only-if-inside-conflict\n"
        '"""\n\n[scratchpads]\nshared = "x"\n\n[[tasks]]\n'
        'id = "tsk-01"\ntitle = "t"\nstatus = "todo"\ndevice = "@any"\n'
    )
    assert scan_text(body) == []
    path = tmp_path / ".tasks"
    path.write_text(body, encoding="utf-8")
    assert Manifest.load(path).tasks[0].id == "tsk-01"


def test_long_marker_like_lines_not_flagged():
    from huginn.core.conflicts import scan_text

    text = "<<<<<<<<\n========\n>>>>>>>> extra-long-close-but-8-chars>>>>>>>\n"
    assert scan_text(text) == []


def test_validation_rejects_bad_status(tmp_path):
    path = tmp_path / ".tasks"
    path.write_text(
        '[project]\nname = "demo"\n\n[[tasks]]\nid = "tsk-01"\ntitle = "x"\nstatus = "doing"\n',
        encoding="utf-8",
    )
    with pytest.raises(ManifestValidationError, match="status"):
        Manifest.load(path)


def test_update_status_and_clear_note(tmp_path):
    path = tmp_path / ".tasks"
    manifest = Manifest.create(path, "demo", device_alias="laptop")
    task = manifest.add_task("t")
    manifest.set_task_status(task.id, "in_progress")
    assert manifest.get_task(task.id).status == "in_progress"
    manifest.set_note("src/x.py", "hello")
    manifest.set_note("src/x.py", None)
    assert manifest.get_note("src/x.py") is None


def test_normalize_note_path_rejects_escape():
    assert normalize_note_path("src\\a.py") == "src/a.py"
    with pytest.raises(ManifestValidationError):
        normalize_note_path("../secret")
    with pytest.raises(ManifestValidationError):
        normalize_note_path("/abs/path")
