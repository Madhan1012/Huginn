import subprocess

from typer.testing import CliRunner

from huginn.cli.app import app
from huginn.core.manifest import Manifest
from huginn.git.merge_driver import merge_manifests

runner = CliRunner()


def _manifest_text(tmp_path, name, build):
    path = tmp_path / name
    manifest = Manifest.create(path, "demo", device_alias="laptop")
    build(manifest)
    manifest.save()
    return path.read_text(encoding="utf-8")


def test_disjoint_adds_and_comments_union(tmp_path):
    def base(m):
        m.add_task("base")

    ancestor = _manifest_text(tmp_path, "anc.tasks", base)

    def cur(m):
        t = m.add_task("base")
        m.add_task("current-only")
        m.add_comment(t.id, "laptop", "note from current")

    def oth(m):
        t = m.add_task("base")
        m.add_task("other-only")
        m.add_comment(t.id, "workstation", "note from other")

    current = _manifest_text(tmp_path, "cur.tasks", cur)
    other = _manifest_text(tmp_path, "oth.tasks", oth)
    ok, merged, conflicts = merge_manifests(ancestor, current, other)
    assert ok and conflicts == []
    path = tmp_path / "merged.tasks"
    path.write_text(merged, encoding="utf-8")
    data = Manifest.load(path).to_data()
    assert {t.title for t in data.tasks} == {"base", "current-only", "other-only"}
    base_task = next(t for t in data.tasks if t.title == "base")
    assert {c.author for c in base_task.comments} == {"laptop", "workstation"}


def test_same_field_conflict_reported(tmp_path):
    ancestor = _manifest_text(tmp_path, "a.tasks", lambda m: m.add_task("base"))

    def edited(title):
        def build(m):
            t = m.add_task("base")
            m.update_task(t.id, title=title)
        return build

    current = _manifest_text(tmp_path, "c.tasks", edited("current title"))
    other = _manifest_text(tmp_path, "o.tasks", edited("other title"))
    ok, merged, conflicts = merge_manifests(ancestor, current, other)
    assert not ok
    assert any("tsk-01.title" in c for c in conflicts)
    path = tmp_path / "merged.tasks"
    path.write_text(merged, encoding="utf-8")
    # Current side wins in the output; conflict is reported, not hidden.
    assert Manifest.load(path).to_data().tasks[0].title == "current title"


def test_one_side_change_wins(tmp_path):
    ancestor = _manifest_text(tmp_path, "a.tasks", lambda m: m.add_task("base"))

    def changed(m):
        t = m.add_task("base")
        m.set_task_status(t.id, "done")

    current = _manifest_text(tmp_path, "c.tasks", lambda m: m.add_task("base"))
    other = _manifest_text(tmp_path, "o.tasks", changed)
    ok, merged, conflicts = merge_manifests(ancestor, current, other)
    assert ok and conflicts == []
    path = tmp_path / "merged.tasks"
    path.write_text(merged, encoding="utf-8")
    assert Manifest.load(path).to_data().tasks[0].status == "done"


def test_merge_driver_cli_and_install(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    r = runner.invoke(app, ["--repo", str(tmp_path), "merge-driver", "--install"])
    assert r.exit_code == 0, r.output
    attrs = (tmp_path / ".gitattributes").read_text(encoding="utf-8")
    assert ".tasks merge=huginn" in attrs
    cfg = subprocess.run(
        ["git", "config", "--get", "merge.huginn.driver"],
        cwd=tmp_path, capture_output=True, text=True, check=True,
    ).stdout
    assert "merge-driver" in cfg

    def base(m):
        m.add_task("x")

    ancestor = _manifest_text(tmp_path, "anc", base)
    cur_path = tmp_path / "cur"
    cur_path.write_text(ancestor, encoding="utf-8")
    oth_path = tmp_path / "oth"
    oth_path.write_text(
        _manifest_text(tmp_path, "oth2", lambda m: (m.add_task("x"), m.add_task("y"))[1]),
        encoding="utf-8",
    )
    anc_path = tmp_path / "ancf"
    anc_path.write_text(ancestor, encoding="utf-8")
    r = runner.invoke(
        app, ["--repo", str(tmp_path), "merge-driver", str(anc_path), str(cur_path), str(oth_path)]
    )
    assert r.exit_code == 0, r.output
    data = Manifest.load(cur_path).to_data()
    assert {t.title for t in data.tasks} == {"x", "y"}
