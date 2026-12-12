"""Handoff / resume / sync state machine (FR-3, Milestone 3.1).

Working-tree mode commits .tasks to the current branch; shadow mode
delegates to the refs/huginn/main plumbing engine (Milestone 3.2).
"""

from __future__ import annotations

from huginn.core.config import WorkspacePaths
from huginn.core.manifest import Manifest
from huginn.core.models import Handoff
from huginn.git import repo as git
from huginn.hardware.matcher import match_device
from huginn.hardware.probe import probe_hardware
from huginn.storage import db as storage_db
from huginn.storage.scanner import refresh_index


class HandoffError(RuntimeError):
    pass


def _source_alias(paths: WorkspacePaths, data) -> str:
    profile = probe_hardware()
    conn_alias = None
    if paths.db_path.is_file():
        conn = storage_db.connect(paths.db_path)
        try:
            loaded = storage_db.load_device_cache(conn)
            conn_alias = loaded[1] if loaded else None
        except Exception:
            conn_alias = None
        finally:
            conn.close()
    return match_device(profile, data.devices) or conn_alias or profile.hostname


def _capture(paths: WorkspacePaths, manifest: Manifest, target: str,
             summary: str, include_dirty: bool) -> Handoff:
    data = manifest.to_data()
    if data.devices and target not in data.devices:
        raise HandoffError(
            f"unknown device: {target} (known: {', '.join(sorted(data.devices))})"
        )
    handoff = Handoff(
        source_device=_source_alias(paths, data),
        target_device=target,
        branch=git.current_branch(paths.repo_root) or "",
        summary=summary,
        dirty_files=git.dirty_files(paths.repo_root) if include_dirty else [],
    )
    return handoff


def _refresh(paths: WorkspacePaths, manifest: Manifest) -> None:
    data = manifest.to_data()
    profile = probe_hardware()
    alias = match_device(profile, data.devices)
    refresh_index(paths, data, profile=profile, matched_alias=alias, devices=data.devices)


def perform_handoff(
    paths: WorkspacePaths,
    *,
    target: str,
    summary: str = "",
    include_dirty: bool = False,
    push: bool = True,
) -> dict:
    if paths.is_shadow:
        from huginn.git.shadow import shadow_handoff

        return shadow_handoff(
            paths, target=target, summary=summary,
            include_dirty=include_dirty, push=push,
        )
    if not git.is_git_repo(paths.repo_root):
        raise HandoffError("not a git repository - handoff needs git to sync through")
    manifest = Manifest.load(paths.manifest_path)
    handoff = _capture(paths, manifest, target, summary, include_dirty)
    manifest.set_handoff(handoff)
    manifest.save()
    git.git_add(paths.repo_root, [".tasks", ".tasks.assets"])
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
    _refresh(paths, Manifest.load(paths.manifest_path))
    return {
        "mode": "working_tree",
        "handoff": {
            "source_device": handoff.source_device,
            "target_device": handoff.target_device,
            "branch": handoff.branch,
            "summary": handoff.summary,
            "dirty_files": list(handoff.dirty_files),
        },
        "committed": committed,
        "pushed": pushed,
    }


def perform_resume(
    paths: WorkspacePaths, *, pull: bool = True, checkout: bool = True
) -> dict:
    if paths.is_shadow:
        from huginn.git.shadow import shadow_resume

        return shadow_resume(paths, pull=pull)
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
    _refresh(paths, manifest)
    return {
        "mode": "working_tree",
        "pulled": pulled,
        "checked_out": checked_out,
        "branch": git.current_branch(paths.repo_root),
        "handoff": (
            {
                "source_device": data.handoff.source_device,
                "target_device": data.handoff.target_device,
                "branch": data.handoff.branch,
                "summary": data.handoff.summary,
                "dirty_files": list(data.handoff.dirty_files),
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
