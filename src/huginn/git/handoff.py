"""Handoff / resume / sync state machine (FR-3, Milestone 3.1).

Working-tree mode commits .tasks to the current branch; shadow mode
delegates to the refs/huginn/main plumbing engine (Milestone 3.2).
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from huginn.core.config import WorkspacePaths
from huginn.core.manifest import Manifest
from huginn.core.models import Handoff
from huginn.core.persist import resolve_profile_alias
from huginn.git import repo as git
from huginn.hardware.probe import HardwareProfile
from huginn.storage.scanner import refresh_index


class HandoffError(RuntimeError):
    pass


def _create_wip_snapshot(paths: WorkspacePaths, branch: str) -> str | None:
    """Snapshot uncommitted tracked edits onto refs/huginn/wip/<branch>.

    Uses a temporary GIT_INDEX_FILE so the user's real index and working tree
    are never touched. Returns the WIP ref name, or None if no code changes.
    """
    root = paths.repo_root
    head = (git.run_git(root, ["rev-parse", "--verify", "-q", "HEAD"]) or "").strip()
    if not head:
        return None
    dirty = [
        f for f in git.dirty_files(root)
        if f != ".tasks" and not f.startswith((".tasks.assets/", "__tasks__/"))
    ]
    if not dirty:
        return None
    paths.cache_dir.mkdir(parents=True, exist_ok=True)
    fd, index_name = tempfile.mkstemp(prefix="wip-index-", dir=str(paths.cache_dir))
    os.close(fd)
    Path(index_name).unlink(missing_ok=True)
    env = {"GIT_INDEX_FILE": index_name}
    try:
        if not git.git_ok(root, ["read-tree", head], env=env):
            raise HandoffError("git read-tree failed while creating WIP snapshot")
        for rel in dirty:
            target = root / rel
            if target.is_file():
                blob = git.run_git(root, ["hash-object", "-w", str(target)], timeout=10.0)
                if not blob:
                    raise HandoffError(f"git hash-object failed for {rel}")
                mode = "100755" if os.access(target, os.X_OK) else "100644"
                if not git.git_ok(
                    root,
                    ["update-index", "--add", "--cacheinfo", f"{mode},{blob.strip()},{rel}"],
                    env=env,
                ):
                    raise HandoffError(f"git update-index failed for {rel}")
            elif not target.exists():
                git.git_ok(root, ["update-index", "--force-remove", rel], env=env)
        tree = (git.run_git(root, ["write-tree"], env=env) or "").strip()
        if not tree:
            raise HandoffError("git write-tree failed while creating WIP snapshot")
        head_tree = (git.run_git(root, ["rev-parse", f"{head}^{{tree}}"]) or "").strip()
        if tree == head_tree:
            return None
        sha = (
            git.run_git(
                root,
                ["commit-tree", tree, "-p", head, "-m", f"huginn: wip on {branch or 'HEAD'}"],
                timeout=10.0,
            )
            or ""
        ).strip()
        if not sha:
            raise HandoffError("git commit-tree failed while creating WIP snapshot")
        wip_ref = f"refs/huginn/wip/{branch or 'HEAD'}"
        if not git.git_ok(root, ["update-ref", wip_ref, sha]):
            raise HandoffError(f"git update-ref {wip_ref} failed")
        return wip_ref
    finally:
        for candidate in (index_name, index_name + ".lock"):
            try:
                os.unlink(candidate)
            except OSError:
                pass


def _apply_wip_snapshot(paths: WorkspacePaths, wip_ref: str, *, pull: bool = True) -> bool:
    """Fetch and apply a WIP snapshot onto the clean working tree without committing."""
    root = paths.repo_root
    if git.dirty_files(root):
        raise HandoffError("working tree is dirty - refusing to apply WIP snapshot")
    remote = git.resolve_remote(root)
    local_target = wip_ref
    if pull and git.git_has_remote(root, remote):
        fetched_ref = wip_ref.replace("refs/huginn/wip/", "refs/huginn/wip-remote/", 1)
        if not git.git_ok(root, ["fetch", remote, f"{wip_ref}:{fetched_ref}"], timeout=15.0):
            raise HandoffError(f"failed to fetch WIP ref {wip_ref} from {remote}")
        local_target = fetched_ref
    wip_sha = (git.run_git(root, ["rev-parse", "--verify", "-q", local_target]) or "").strip()
    if not wip_sha:
        raise HandoffError(f"WIP ref not found: {wip_ref}")
    if not git.git_ok(root, ["cherry-pick", "--no-commit", wip_sha], timeout=15.0):
        git.git_ok(root, ["cherry-pick", "--abort"])
        git.git_ok(root, ["reset", "--hard", "HEAD"])
        raise HandoffError(
            f"WIP snapshot ({wip_ref}) conflicts with current HEAD - apply manually"
        )
    git.git_ok(root, ["reset", "-q", "HEAD"])
    return True


def _capture(
    paths: WorkspacePaths,
    manifest: Manifest,
    target: str,
    summary: str,
    include_dirty: bool,
    *,
    profile: HardwareProfile,
    alias: str | None,
    wip_ref: str | None = None,
) -> Handoff:
    data = manifest.to_data()
    if data.devices and target not in data.devices:
        raise HandoffError(
            f"unknown device: {target} (known: {', '.join(sorted(data.devices))})"
        )
    handoff = Handoff(
        source_device=alias or profile.hostname,
        target_device=target,
        branch=git.current_branch(paths.repo_root) or "",
        summary=summary,
        dirty_files=git.dirty_files(paths.repo_root) if (include_dirty or wip_ref) else [],
        wip_ref=wip_ref,
    )
    return handoff


def _refresh(
    paths: WorkspacePaths,
    manifest: Manifest,
    *,
    profile: HardwareProfile | None = None,
    alias: str | None = None,
) -> None:
    from huginn.storage.exclude import ensure_excluded

    ensure_excluded(paths.repo_root)
    data = manifest.to_data()
    if profile is None:
        profile, alias = resolve_profile_alias(paths, data)
    refresh_index(paths, data, profile=profile, matched_alias=alias, devices=data.devices)


def perform_handoff(
    paths: WorkspacePaths,
    *,
    target: str,
    summary: str = "",
    include_dirty: bool = False,
    push: bool = True,
    wip: bool = False,
) -> dict:
    if paths.is_shadow:
        from huginn.git.shadow import shadow_handoff

        return shadow_handoff(
            paths, target=target, summary=summary,
            include_dirty=include_dirty, push=push, wip=wip,
        )
    if not git.is_git_repo(paths.repo_root):
        raise HandoffError("not a git repository - handoff needs git to sync through")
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
    to_stage = [".tasks"]
    if (
        paths.assets_dir.is_dir() and any(paths.assets_dir.rglob("*"))
    ) or git.run_git(paths.repo_root, ["ls-files", ".tasks.assets"]):
        to_stage.append(".tasks.assets")
    git.git_add(paths.repo_root, to_stage)
    committed = False
    if git.git_has_staged_changes(paths.repo_root):
        committed = git.git_commit(paths.repo_root, f"huginn: handoff to {target}")
        if not committed:
            raise HandoffError("git commit failed (user.name/user.email configured?)")
    pushed = False
    if push:
        branch = handoff.branch or "HEAD"
        pushed = git.git_push(paths.repo_root, branch)
        if not pushed and git.git_has_remote(paths.repo_root):
            pushed = git.git_push(paths.repo_root, branch, set_upstream=True)
        if not pushed:
            raise HandoffError(
                "handoff committed locally but push failed - push manually with git push"
            )
        if wip_ref:
            remote = git.resolve_remote(paths.repo_root)
            if not git.git_ok(
                paths.repo_root, ["push", "-f", remote, f"{wip_ref}:{wip_ref}"], timeout=15.0
            ):
                raise HandoffError(f"handoff pushed, but pushing WIP ref {wip_ref} failed")
    _refresh(paths, Manifest.load(paths.manifest_path), profile=profile, alias=alias)
    return {
        "mode": "working_tree",
        "handoff": {
            "source_device": handoff.source_device,
            "target_device": handoff.target_device,
            "branch": handoff.branch,
            "summary": handoff.summary,
            "dirty_files": list(handoff.dirty_files),
            "wip_ref": handoff.wip_ref,
        },
        "committed": committed,
        "pushed": pushed,
    }


def perform_resume(
    paths: WorkspacePaths, *, pull: bool = True, checkout: bool = True, wip: bool = False
) -> dict:
    if paths.is_shadow:
        from huginn.git.shadow import shadow_resume

        return shadow_resume(paths, pull=pull, wip=wip)
    pulled = False
    if pull and git.is_git_repo(paths.repo_root) and git.git_has_remote(paths.repo_root):
        if git.dirty_files(paths.repo_root):
            raise HandoffError(
                "working tree is dirty - commit or stash before resume/pull"
            )
        pulled = git.git_pull_rebase(paths.repo_root)
        if not pulled:
            raise HandoffError("git pull --rebase failed (conflicts or no upstream?)")
    manifest = Manifest.load(paths.manifest_path)
    data = manifest.to_data()
    checked_out = False
    if checkout and data.handoff and data.handoff.branch:
        branch = data.handoff.branch
        if git.current_branch(paths.repo_root) != branch:
            if git.dirty_files(paths.repo_root):
                raise HandoffError(
                    f"working tree is dirty - refusing to check out handoff branch {branch}"
                )
            checked_out = git.git_checkout(paths.repo_root, branch)
            if checked_out:
                manifest = Manifest.load(paths.manifest_path)
                data = manifest.to_data()
    wip_applied = False
    if wip and data.handoff and data.handoff.wip_ref:
        wip_applied = _apply_wip_snapshot(paths, data.handoff.wip_ref, pull=pull)
    _refresh(paths, manifest)
    return {
        "mode": "working_tree",
        "pulled": pulled,
        "checked_out": checked_out,
        "wip_applied": wip_applied,
        "branch": git.current_branch(paths.repo_root),
        "handoff": (
            {
                "source_device": data.handoff.source_device,
                "target_device": data.handoff.target_device,
                "branch": data.handoff.branch,
                "summary": data.handoff.summary,
                "dirty_files": list(data.handoff.dirty_files),
                "wip_ref": data.handoff.wip_ref,
            }
            if data.handoff else None
        ),
    }


def perform_sync(paths: WorkspacePaths) -> dict:
    if paths.is_shadow:
        from huginn.git.shadow import shadow_sync

        return shadow_sync(paths)
    if not git.is_git_repo(paths.repo_root):
        raise HandoffError("not a git repository")
    if git.dirty_files(paths.repo_root):
        raise HandoffError("working tree is dirty - commit or stash before sync")
    pulled = pushed = False
    if git.git_has_remote(paths.repo_root) and git.git_upstream(paths.repo_root):
        pulled = git.git_pull_rebase(paths.repo_root)
        if not pulled:
            raise HandoffError("git pull --rebase failed")
        pushed = git.git_push(paths.repo_root, "HEAD")
    elif git.git_has_remote(paths.repo_root):
        branch = git.current_branch(paths.repo_root) or "HEAD"
        pushed = git.git_push(paths.repo_root, branch, set_upstream=True)
    manifest = Manifest.load(paths.manifest_path)
    _refresh(paths, manifest)
    return {
        "mode": "working_tree",
        "pulled": pulled,
        "pushed": pushed,
        "branch": git.current_branch(paths.repo_root),
    }
