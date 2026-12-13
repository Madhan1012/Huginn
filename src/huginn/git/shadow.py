"""Shadow Ref storage engine: .tasks on refs/huginn/main (FR-8, 3.2).

Manifest/assets are materialized only under __tasks__/shadow/ and committed
with pure plumbing (hash-object / update-index with temp index / write-tree
/ commit-tree / update-ref) so HEAD, the real index, and `git status` on
working branches are never touched.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from huginn.core.config import WorkspacePaths
from huginn.git import repo as git
from huginn.git.handoff import HandoffError

REF = "refs/huginn/main"
REMOTE_REF = "refs/huginn/remote/main"


class ShadowError(HandoffError):
    pass


def _entries(paths: WorkspacePaths) -> list[tuple[Path, str]]:
    entries: list[tuple[Path, str]] = []
    if paths.manifest_path.is_file():
        entries.append((paths.manifest_path, ".tasks"))
    if paths.assets_dir.is_dir():
        for asset in sorted(paths.assets_dir.rglob("*")):
            if asset.is_file():
                arc = ".tasks.assets/" + asset.relative_to(paths.assets_dir).as_posix()
                entries.append((asset, arc))
    return entries


def _resolve(root: Path, ref: str) -> str | None:
    out = git.run_git(root, ["rev-parse", "--verify", "-q", ref])
    return out.strip() if out and out.strip() else None


def _write_tree(paths: WorkspacePaths) -> str:
    root = paths.repo_root
    paths.cache_dir.mkdir(parents=True, exist_ok=True)
    fd, index_name = tempfile.mkstemp(prefix="shadow-index-", dir=str(paths.cache_dir))
    os.close(fd)
    Path(index_name).unlink(missing_ok=True)
    env = {"GIT_INDEX_FILE": index_name}
    try:
        if not git.git_ok(root, ["read-tree", "--empty"], env=env):
            raise ShadowError("git read-tree failed in shadow engine")
        for source, arcpath in _entries(paths):
            blob = git.run_git(root, ["hash-object", "-w", str(source)], timeout=10.0)
            if not blob:
                raise ShadowError(f"git hash-object failed for {source}")
            if not git.git_ok(
                root, ["update-index", "--add", "--cacheinfo", f"100644,{blob.strip()},{arcpath}"],
                env=env,
            ):
                raise ShadowError(f"git update-index failed for {arcpath}")
        tree = git.run_git(root, ["write-tree"], env=env)
        if not tree:
            raise ShadowError("git write-tree failed in shadow engine")
        return tree.strip()
    finally:
        for candidate in (index_name, index_name + ".lock"):
            try:
                os.unlink(candidate)
            except OSError:
                pass


def commit_shadow(
    paths: WorkspacePaths,
    message: str,
    *,
    extra_parents: list[str] | None = None,
) -> str:
    """Commit current shadow files to REF if the tree changed. Returns SHA."""
    root = paths.repo_root
    if not paths.manifest_path.is_file():
        raise ShadowError(f"shadow manifest missing: {paths.manifest_path}")
    tree = _write_tree(paths)
    parent = _resolve(root, REF)
    extras = [p for p in (extra_parents or []) if p and p != parent]
    if parent and not extras:
        parent_tree = git.run_git(root, ["rev-parse", f"{REF}^{{tree}}"])
        if parent_tree and parent_tree.strip() == tree:
            return parent
    args = ["commit-tree", tree]
    if parent:
        args += ["-p", parent]
    for extra in extras:
        args += ["-p", extra]
    args += ["-m", message]
    sha = git.run_git(root, args, timeout=10.0)
    if not sha:
        raise ShadowError(
            "git commit-tree failed (user.name/user.email configured in this repo?)"
        )
    sha = sha.strip()
    if not git.git_ok(root, ["update-ref", REF, sha]):
        raise ShadowError(f"git update-ref {REF} failed")
    return sha


def materialize(paths: WorkspacePaths, ref: str = REF) -> bool:
    """Write ref's .tasks/.tasks.assets into __tasks__/shadow/. False if no ref."""
    root = paths.repo_root
    if _resolve(root, ref) is None:
        return False
    content = git.run_git(root, ["show", f"{ref}:.tasks"])
    if content is None:
        return False
    paths.manifest_path.parent.mkdir(parents=True, exist_ok=True)
    paths.manifest_path.write_text(content, encoding="utf-8", newline="\n")
    _materialize_assets(paths, ref, prune=True)
    return True


def _materialize_assets(paths: WorkspacePaths, ref: str, *, prune: bool = True) -> None:
    root = paths.repo_root
    listing = git.run_git(root, ["ls-tree", "-r", "--name-only", ref]) or ""
    wanted = {
        line.strip() for line in listing.splitlines()
        if line.strip().startswith(".tasks.assets/")
    }
    if prune and paths.assets_dir.is_dir():
        for stale in paths.assets_dir.rglob("*"):
            if stale.is_file():
                arc = ".tasks.assets/" + stale.relative_to(paths.assets_dir).as_posix()
                if arc not in wanted:
                    stale.unlink()
    for arcpath in sorted(wanted):
        blob = git.run_git_bytes(root, ["show", f"{ref}:{arcpath}"], timeout=10.0)
        if blob is None:
            continue
        target = paths.assets_dir / arcpath[len(".tasks.assets/"):]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(blob)


def _push_ref(paths: WorkspacePaths) -> bool:
    remote = git.resolve_remote(paths.repo_root)
    return git.git_ok(
        paths.repo_root, ["push", remote, f"{REF}:{REF}"], timeout=15.0
    )


def _fetch_ref(paths: WorkspacePaths) -> bool:
    remote = git.resolve_remote(paths.repo_root)
    return git.git_ok(
        paths.repo_root, ["fetch", remote, f"{REF}:{REMOTE_REF}"], timeout=15.0
    )


def _is_ancestor(root: Path, a: str, b: str) -> bool:
    return git.git_ok(root, ["merge-base", "--is-ancestor", a, b])


def _refresh(paths: WorkspacePaths) -> None:
    from huginn.core.manifest import Manifest
    from huginn.git.handoff import _refresh as handoff_refresh

    handoff_refresh(paths, Manifest.load(paths.manifest_path))


def shadow_handoff(
    paths: WorkspacePaths,
    *,
    target: str,
    summary: str = "",
    include_dirty: bool = False,
    push: bool = True,
    wip: bool = False,
) -> dict:
    from huginn.core.manifest import Manifest
    from huginn.core.persist import resolve_profile_alias
    from huginn.git.handoff import _capture, _create_wip_snapshot
    from huginn.git.handoff import _refresh as handoff_refresh

    if not paths.manifest_path.is_file():
        raise ShadowError("shadow manifest missing - run `huginn init --shadow` first")
    manifest = Manifest.load(paths.manifest_path)
    profile, alias = resolve_profile_alias(paths, manifest.to_data())
    branch_now = git.current_branch(paths.repo_root) or ""
    wip_ref = _create_wip_snapshot(paths, branch_now) if wip else None
    handoff = _capture(
        paths, manifest, target, summary, include_dirty,
        profile=profile, alias=alias, wip_ref=wip_ref,
    )
    manifest.set_handoff(handoff)
    manifest.save()
    sha = commit_shadow(paths, f"huginn: handoff to {target}")
    pushed = False
    if push:
        remote = git.resolve_remote(paths.repo_root)
        if not git.git_has_remote(paths.repo_root, remote):
            raise ShadowError(
                f"handoff committed to refs/huginn/main locally but no '{remote}' "
                "remote exists to push to - add one or push manually"
            )
        pushed = _push_ref(paths)
        if not pushed:
            raise ShadowError(
                "shadow handoff committed locally but push failed - "
                f"push manually: git push {remote} {REF}:{REF}"
            )
        if wip_ref:
            if not git.git_ok(
                paths.repo_root, ["push", "-f", remote, f"{wip_ref}:{wip_ref}"], timeout=15.0
            ):
                raise ShadowError(f"shadow handoff pushed, but pushing WIP ref {wip_ref} failed")
    handoff_refresh(paths, Manifest.load(paths.manifest_path), profile=profile, alias=alias)
    return {
        "mode": "shadow",
        "ref": REF,
        "commit": sha,
        "handoff": {
            "source_device": handoff.source_device,
            "target_device": handoff.target_device,
            "branch": handoff.branch,
            "summary": handoff.summary,
            "dirty_files": list(handoff.dirty_files),
            "wip_ref": handoff.wip_ref,
        },
        "committed": True,
        "pushed": pushed,
    }


def _fetch_and_materialize(paths: WorkspacePaths) -> dict:
    root = paths.repo_root
    pulled = False
    # Preserve uncommitted shadow edits as a local-ref commit first, so a
    # fast-forward materialize can never silently overwrite them (this is
    # also what turns "both sides edited" into detectable divergence).
    if paths.manifest_path.is_file() and _resolve(root, REF) is not None:
        try:
            commit_shadow(paths, "huginn: shadow sync")
        except ShadowError:
            pass
    if git.git_has_remote(root):
        _fetch_ref(paths)
    local = _resolve(root, REF)
    remote = _resolve(root, REMOTE_REF)
    if remote and not local:
        git.git_ok(root, ["update-ref", REF, remote])
        materialize(paths, REMOTE_REF)
        pulled = True
    elif remote and local and remote != local:
        if _is_ancestor(root, local, remote):
            git.git_ok(root, ["update-ref", REF, remote])
            materialize(paths, REMOTE_REF)
            pulled = True
        elif not _is_ancestor(root, remote, local):
            pulled = _try_shadow_merge(paths, local, remote)
    return {"pulled": pulled, "remote": remote, "local": _resolve(root, REF)}


def _try_shadow_merge(paths: WorkspacePaths, local: str, remote: str) -> bool:
    """Auto-merge diverged shadow refs via the structured merge driver.

    On success the merged manifest is committed locally (caller pushes on
    sync). On genuine conflicts raises ShadowError listing them.
    """
    from huginn.git.merge_driver import merge_manifests

    root = paths.repo_root
    base_out = git.run_git(root, ["merge-base", local, remote])
    if not base_out:
        raise ShadowError(
            "shadow refs diverged with no common ancestor - "
            "resolve manually (delete one side's refs/huginn/main)"
        )
    base = base_out.strip()
    texts: dict[str, str] = {}
    for label, ref in (("ancestor", base), ("other", remote)):
        content = git.run_git(root, ["show", f"{ref}:.tasks"])
        if content is None:
            raise ShadowError(f"shadow merge: cannot read {label} manifest from {ref[:12]}")
        texts[label] = content
    if not paths.manifest_path.is_file():
        raise ShadowError("shadow merge: local manifest missing")
    ok, merged_text, conflicts = merge_manifests(
        texts["ancestor"], paths.manifest_path.read_text(encoding="utf-8"), texts["other"]
    )
    if not ok:
        raise ShadowError(
            "shadow refs diverged with conflicting edits: " + ", ".join(conflicts)
        )
    paths.manifest_path.write_text(merged_text, encoding="utf-8", newline="\n")
    _materialize_assets(paths, REMOTE_REF, prune=False)
    commit_shadow(paths, "huginn: shadow merge", extra_parents=[remote])
    return True


def shadow_resume(paths: WorkspacePaths, *, pull: bool = True, wip: bool = False) -> dict:
    pulled = False
    if pull:
        pulled = bool(_fetch_and_materialize(paths)["pulled"])
    if not paths.manifest_path.is_file():
        raise ShadowError("no shadow manifest yet - run `huginn init --shadow` first")
    from huginn.core.manifest import Manifest
    from huginn.git.handoff import _apply_wip_snapshot

    data = Manifest.load(paths.manifest_path).to_data()
    wip_applied = False
    if wip and data.handoff and data.handoff.wip_ref:
        wip_applied = _apply_wip_snapshot(paths, data.handoff.wip_ref, pull=pull)
    _refresh(paths)
    h = data.handoff
    return {
        "mode": "shadow",
        "pulled": pulled,
        "checked_out": False,  # working branch is untouched in shadow mode
        "wip_applied": wip_applied,
        "branch": git.current_branch(paths.repo_root),
        "handoff": (
            {
                "source_device": h.source_device, "target_device": h.target_device,
                "branch": h.branch, "summary": h.summary,
                "dirty_files": list(h.dirty_files),
                "wip_ref": h.wip_ref,
            }
            if h else None
        ),
    }


def shadow_sync(paths: WorkspacePaths) -> dict:
    root = paths.repo_root
    info = _fetch_and_materialize(paths)
    pulled = bool(info["pulled"])
    pushed = False
    if not pulled:
        commit_shadow(paths, "huginn: shadow sync")
        if git.git_has_remote(root):
            pushed = _push_ref(paths)
            if not pushed:
                raise ShadowError("shadow sync commit failed to push")
    else:
        materialize(paths)
    _refresh(paths)
    return {
        "mode": "shadow", "pulled": pulled, "pushed": pushed,
        "branch": git.current_branch(root),
    }
