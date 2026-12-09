import json
import subprocess

import pytest
from typer.testing import CliRunner

from huginn.cli.app import app
from huginn.cli.commands.init import detect_stack
from huginn.core.manifest import Manifest

runner = CliRunner()


@pytest.fixture()
def repo(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("print('hi')\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    return tmp_path


def huginn(repo, *args):
    return runner.invoke(app, ["--repo", str(repo), *args])


def test_detect_stack(repo):
    assert detect_stack(repo) == ["python"]


def test_full_lifecycle(repo):
    result = huginn(repo, "init", "--no-ui", "--name", "demo")
    assert result.exit_code == 0, result.output
    assert (repo / ".tasks").is_file()
    assert (repo / "__tasks__" / "index.db").is_file()
    assert (repo / ".tasks.assets").is_dir()

    # __tasks__/ must never appear in git status
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=repo,
        capture_output=True, text=True, check=True,
    ).stdout
    assert "__tasks__" not in status

    result = huginn(repo, "add", "write tests", "--tag", "gpu", "--file", "src/main.py")
    assert result.exit_code == 0, result.output
    assert "tsk-01" in result.output

    result = huginn(repo, "add", "ship it")
    assert "tsk-02" in result.output

    result = huginn(repo, "start", "tsk-01")
    assert result.exit_code == 0 and "in_progress" in result.output

    result = huginn(repo, "list")
    assert result.exit_code == 0 and "write tests" in result.output

    result = huginn(repo, "--json", "status")
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["project"] == "demo"
    assert payload["counts"]["in_progress"] == 1
    assert payload["profile"]["os"] in ("linux", "darwin", "windows")

    result = huginn(repo, "status", "--brief")
    assert result.exit_code == 0
    assert 3 <= len(result.output.strip().splitlines()) <= 5

    result = huginn(repo, "done", "tsk-01")
    assert result.exit_code == 0 and "[done]" in result.output

    result = huginn(repo, "note", "src/main.py", "entry point of the app")
    assert result.exit_code == 0
    result = huginn(repo, "note", "src/main.py")
    assert "entry point" in result.output
    data = Manifest.load(repo / ".tasks").to_data()
    assert data.file_notes["src/main.py"] == "entry point of the app"
    assert data.tasks[0].status == "done" and data.tasks[0].tags == ["gpu"]

    result = huginn(repo, "scratch", "--append", "pytest -q")
    assert result.exit_code == 0
    result = huginn(repo, "scratch")
    assert "pytest -q" in result.output

    result = huginn(repo, "doctor")
    assert result.exit_code == 0, result.output
    assert "healthy" in result.output


def test_handwritten_comment_preserved_across_add(repo):
    assert huginn(repo, "init", "--no-ui").exit_code == 0
    manifest_path = repo / ".tasks"
    text = manifest_path.read_text(encoding="utf-8")
    manifest_path.write_text("# keep this comment\n" + text, encoding="utf-8")
    assert huginn(repo, "add", "another task").exit_code == 0
    assert "# keep this comment" in manifest_path.read_text(encoding="utf-8")


def test_doctor_reports_conflict_markers(repo):
    assert huginn(repo, "init", "--no-ui").exit_code == 0
    manifest_path = repo / ".tasks"
    text = manifest_path.read_text(encoding="utf-8")
    manifest_path.write_text(
        text + '\n[doc]\ncontent = """\n<<<<<<< HEAD\nours\n=======\ntheirs\n>>>>>>> main\n"""\n',
        encoding="utf-8",
    )
    result = huginn(repo, "doctor")
    assert result.exit_code == 1
    assert "conflict markers" in result.output
    assert "line" in result.output


def test_clear_note_updates_index_badges(repo):
    # Regression: clearing a note must reset files.has_note in SQLite
    # immediately, not only after the next full scan.
    import sqlite3

    assert huginn(repo, "init", "--no-ui").exit_code == 0
    assert huginn(repo, "note", "src/main.py", "hello").exit_code == 0

    def badge() -> int:
        conn = sqlite3.connect(str(repo / "__tasks__" / "index.db"))
        try:
            return conn.execute(
                "SELECT has_note FROM files WHERE path = 'src/main.py'"
            ).fetchone()[0]
        finally:
            conn.close()

    assert badge() == 1
    assert huginn(repo, "note", "src/main.py", "--clear").exit_code == 0
    assert badge() == 0


def test_status_device_override_with_null_cached_alias(repo):
    # Regression: --device must invalidate the fast path even when the
    # cached matched_alias is NULL (stale runnable_here flags otherwise).
    import sqlite3

    assert huginn(repo, "init", "--no-ui").exit_code == 0
    assert huginn(repo, "add", "phone-only task", "--device", "@phone").exit_code == 0
    conn = sqlite3.connect(str(repo / "__tasks__" / "index.db"))
    try:
        conn.execute("UPDATE device_cache SET matched_alias = NULL")
        conn.commit()
    finally:
        conn.close()

    result = huginn(repo, "status")
    assert result.exit_code == 0 and "phone-only task" not in result.output
    result = huginn(repo, "--device", "phone", "status")
    assert result.exit_code == 0, result.output
    assert "phone-only task" in result.output


def test_doctor_fix_repairs_exclude(repo):
    assert huginn(repo, "init", "--no-ui").exit_code == 0
    exclude = repo / ".git" / "info" / "exclude"
    exclude.write_text("", encoding="utf-8")
    result = huginn(repo, "doctor")
    assert result.exit_code == 1 and "git exclude" in result.output
    result = huginn(repo, "doctor", "--fix")
    assert result.exit_code == 0, result.output
    assert "__tasks__/" in exclude.read_text(encoding="utf-8")


def test_status_reflects_external_edit(repo):
    # External edits invalidate the SQLite fingerprint; status must fall
    # back to parsing .tasks and show the new title, not stale cache data.
    assert huginn(repo, "init", "--no-ui").exit_code == 0
    assert huginn(repo, "add", "cached title").exit_code == 0
    manifest_path = repo / ".tasks"
    manifest_path.write_text(
        manifest_path.read_text(encoding="utf-8").replace("cached title", "edited title"),
        encoding="utf-8",
    )
    result = huginn(repo, "status", "--all")
    assert result.exit_code == 0, result.output
    assert "edited title" in result.output


def test_invalid_file_and_conflicted_init_are_clean_errors(repo):
    # Regression: invalid --file paths and init on a conflicted manifest
    # must fail with `error: ...` (exit 1), not a Python traceback.
    assert huginn(repo, "init", "--no-ui").exit_code == 0

    result = huginn(repo, "add", "bad path task", "--file", "../escape.py")
    assert result.exit_code == 1
    assert "error:" in result.output and "escape the repo" in result.output
    assert "Traceback" not in result.output
    assert isinstance(result.exception, SystemExit)

    manifest_path = repo / ".tasks"
    manifest_path.write_text(
        manifest_path.read_text(encoding="utf-8")
        + "\n<<<<<<< HEAD\nours\n=======\ntheirs\n>>>>>>> main\n",
        encoding="utf-8",
    )
    result = huginn(repo, "init", "--no-ui")
    assert result.exit_code == 1
    assert "error:" in result.output and "conflict" in result.output.lower()
    assert "Traceback" not in result.output
    assert isinstance(result.exception, SystemExit)


def test_unknown_task_and_uninitialized_errors(repo):
    result = huginn(repo, "status")
    assert result.exit_code == 1 and "huginn init" in result.output
    assert huginn(repo, "init", "--no-ui").exit_code == 0
    result = huginn(repo, "done", "tsk-99")
    assert result.exit_code == 1 and "no such task" in result.output


def test_shadow_init_uses_shadow_paths(repo):
    result = huginn(repo, "init", "--no-ui", "--shadow")
    assert result.exit_code == 0, result.output
    assert (repo / "__tasks__" / "shadow" / ".tasks").is_file()
    assert not (repo / ".tasks").exists()
    result = huginn(repo, "add", "shadow task")
    assert result.exit_code == 0, result.output
    assert "shadow task" in (repo / "__tasks__" / "shadow" / ".tasks").read_text(encoding="utf-8")
