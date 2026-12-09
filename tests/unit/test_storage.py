import pytest

from huginn.core.models import Task
from huginn.hardware.probe import HardwareProfile
from huginn.storage import db
from huginn.storage.assets import asset_filename, safe_asset_path, save_asset
from huginn.storage.exclude import ensure_excluded, is_excluded


def test_db_wal_and_schema(tmp_path):
    conn = db.connect(tmp_path / "__tasks__" / "index.db")
    try:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert mode.lower() == "wal"
        db.init_schema(conn)
        tables = {
            r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert {"meta", "files", "tasks_index", "device_cache"} <= tables
        assert db.get_meta(conn, "schema_version") == "1"
        assert db.integrity_ok(conn)
    finally:
        conn.close()


def test_device_cache_roundtrip(tmp_path):
    conn = db.connect(tmp_path / "index.db")
    try:
        db.init_schema(conn)
        profile = HardwareProfile(
            hostname="ws", os="linux", arch="x86_64", ram_gb=64.0,
            gpu_vendor="nvidia", gpu_model="RTX", vram_gb=16.0,
            is_headless=True, is_ssh=True,
        )
        db.save_device_cache(conn, profile, "workstation")
        loaded, alias, probed_at = db.load_device_cache(conn)
        assert alias == "workstation" and probed_at > 0
        assert loaded.hostname == "ws" and loaded.vram_gb == 16.0 and loaded.is_headless
    finally:
        conn.close()


def test_tasks_index_rebuild(tmp_path):
    conn = db.connect(tmp_path / "index.db")
    try:
        db.init_schema(conn)
        tasks = [Task(id="tsk-01", title="a", device="@gpu", tags=["x"])]
        db.rebuild_tasks_index(conn, tasks, {"tsk-01": True})
        row = conn.execute("SELECT title, tags_json, runnable_here FROM tasks_index").fetchone()
        assert row["title"] == "a" and '"x"' in row["tags_json"] and row["runnable_here"] == 1
    finally:
        conn.close()


def test_refresh_tasks_only_resets_stale_badges(tmp_path):
    # Regression: paths disappearing from file_notes/task-counts (note
    # cleared, task moved) must have their badges reset, not left stale.
    from huginn.core.config import WorkspacePaths
    from huginn.core.manifest import Manifest
    from huginn.storage.scanner import refresh_tasks_only

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    paths = WorkspacePaths.for_root(tmp_path, "working_tree")
    paths.ensure_dirs()
    conn = db.connect(paths.db_path)
    try:
        db.init_schema(conn)
        conn.execute(
            "INSERT INTO files(path, size, mtime_ns, is_dir, has_note, task_count) "
            "VALUES('src/a.py', 1, 1, 0, 1, 3)"
        )
        conn.commit()
    finally:
        conn.close()

    manifest = Manifest.create(paths.manifest_path, "demo")  # no notes, no tasks
    refresh_tasks_only(paths, manifest.to_data())

    conn = db.connect(paths.db_path)
    try:
        row = conn.execute(
            "SELECT has_note, task_count FROM files WHERE path = 'src/a.py'"
        ).fetchone()
        assert (row[0], row[1]) == (0, 0)
    finally:
        conn.close()


def test_exclude_idempotent(tmp_path):
    (tmp_path / ".git" / "info").mkdir(parents=True)
    assert ensure_excluded(tmp_path) is True
    assert ensure_excluded(tmp_path) is False  # second call is a no-op
    assert is_excluded(tmp_path)
    content = (tmp_path / ".git" / "info" / "exclude").read_text()
    assert content.count("__tasks__/") == 1


def test_asset_filename_and_traversal(tmp_path):
    from datetime import UTC, datetime

    name = asset_filename(b"hello", "PNG", now=datetime(2026, 12, 9, tzinfo=UTC))
    assert name.startswith("20261209-") and name.endswith(".png")
    assert asset_filename(b"hello", "png", now=datetime(2026, 12, 9, tzinfo=UTC)) == name
    assets = tmp_path / ".tasks.assets"
    assert safe_asset_path(assets, name).parent == assets.resolve()
    with pytest.raises(ValueError):
        safe_asset_path(assets, "../secret.png")
    with pytest.raises(ValueError):
        safe_asset_path(assets, "/etc/passwd")
    saved = save_asset(assets, b"hello", "png", now=datetime(2026, 12, 9, tzinfo=UTC))
    assert saved.read_bytes() == b"hello"
