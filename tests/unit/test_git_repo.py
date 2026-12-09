import subprocess

from huginn.git.repo import current_branch, dirty_files, is_git_repo


def test_unborn_branch_and_dirty_files(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    assert is_git_repo(tmp_path)
    expected = (tmp_path / ".git" / "HEAD").read_text().strip().rsplit("/", 1)[-1]
    assert current_branch(tmp_path) == expected  # before any commit
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    assert dirty_files(tmp_path) == ["a.txt"]
