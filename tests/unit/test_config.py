from huginn.core.config import WorkspacePaths, find_repo_root


def test_working_tree_paths(tmp_path):
    paths = WorkspacePaths.for_root(tmp_path, "working_tree")
    assert paths.manifest_path == tmp_path / ".tasks"
    assert paths.assets_dir == tmp_path / ".tasks.assets"
    assert paths.cache_dir == tmp_path / "__tasks__"
    assert paths.db_path == tmp_path / "__tasks__" / "index.db"


def test_shadow_paths(tmp_path):
    paths = WorkspacePaths.for_root(tmp_path, "shadow")
    assert paths.manifest_path == tmp_path / "__tasks__" / "shadow" / ".tasks"
    assert paths.assets_dir == tmp_path / "__tasks__" / "shadow" / ".tasks.assets"
    assert paths.cache_dir == tmp_path / "__tasks__"


def test_find_repo_root_walks_up(tmp_path):
    (tmp_path / ".git").mkdir()
    nested = tmp_path / "a" / "b"
    nested.mkdir(parents=True)
    assert find_repo_root(nested) == tmp_path


def test_detect_shadow_from_existing_manifest(tmp_path):
    shadow = tmp_path / "__tasks__" / "shadow" / ".tasks"
    shadow.parent.mkdir(parents=True)
    shadow.write_text('[project]\nname = "x"\nstorage_mode = "shadow"\n', encoding="utf-8")
    assert WorkspacePaths.for_root(tmp_path).storage_mode == "shadow"
    assert WorkspacePaths.for_root(tmp_path).is_shadow
