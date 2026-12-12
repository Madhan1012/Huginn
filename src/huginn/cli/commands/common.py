"""Shared CLI plumbing: state, paths, manifest load/save, profile cache."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import typer

from huginn.core.config import WorkspacePaths
from huginn.core.conflicts import ManifestConflictError
from huginn.core.fast_status import FastView, filter_tasks, sort_tasks  # noqa: F401
from huginn.core.models import ManifestData
from huginn.core.persist import apply_undo, persist_manifest, undo_journal_path  # noqa: F401
from huginn.core.persist import cached_profile as _core_cached_profile
from huginn.core.persist import write_undo_journal as _write_journal
from huginn.hardware.matcher import match_device
from huginn.hardware.probe import HardwareProfile, probe_hardware

if TYPE_CHECKING:
    from huginn.core.manifest import Manifest


@dataclass
class CliState:
    repo: Path | None = None
    device: str | None = None
    json: bool = False


def state_from_ctx(ctx: typer.Context) -> CliState:
    obj = ctx.find_obj(type(CliState)) if hasattr(ctx, "find_obj") else None
    if obj is None and isinstance(ctx.obj, CliState):
        obj = ctx.obj
    return obj or CliState()


def resolve_paths(state: CliState, storage_mode: str | None = None) -> WorkspacePaths:
    return WorkspacePaths.discover(explicit=state.repo, storage_mode=storage_mode)


def fail(message: str) -> None:
    typer.echo(f"error: {message}", err=True)
    raise typer.Exit(code=1)


def load_manifest(paths: WorkspacePaths):
    from huginn.core.manifest import Manifest, ManifestValidationError

    if not paths.manifest_path.is_file():
        fail(
            f"no .tasks manifest at {paths.manifest_path} - run `huginn init` first"
        )
    try:
        return Manifest.load(paths.manifest_path)
    except ManifestConflictError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except ManifestValidationError as exc:
        fail(str(exc))
        raise  # unreachable; fail() raises


def cached_profile(
    paths: WorkspacePaths,
) -> tuple[HardwareProfile | None, str | None]:
    """(profile, matched_alias) from device_cache, else (None, None). No probing."""
    return _core_cached_profile(paths)


def current_profile(
    paths: WorkspacePaths, state: CliState, data: ManifestData
) -> tuple[HardwareProfile, str | None]:
    profile, cached_alias = cached_profile(paths)
    if profile is None:
        profile = probe_hardware()
        cached_alias = None
    alias = state.device or match_device(profile, data.devices) or cached_alias
    return profile, alias


def _write_undo_journal(paths: WorkspacePaths, manifest: Manifest) -> None:
    _write_journal(paths, manifest)


def persist(
    paths: WorkspacePaths,
    manifest: Manifest,
    state: CliState,
    *,
    profile: HardwareProfile | None = None,
    matched_alias: str | None = None,
) -> ManifestData:
    if profile is None:
        profile, matched_alias = cached_profile(paths)
    if matched_alias is None and profile is not None:
        matched_alias = match_device(profile, manifest.to_data().devices) or state.device
    return persist_manifest(
        paths, manifest, profile=profile, matched_alias=matched_alias
    )


def load_fast_view(paths: WorkspacePaths, state: CliState) -> FastView | None:
    """Compat wrapper: delegate to huginn.core.fast_status (no-Typer core)."""
    from huginn.core.fast_status import load_fast_view as _load

    return _load(paths, state.device)



def emit(state: CliState, payload: dict, text: str) -> None:
    if state.json:
        typer.echo(json.dumps(payload, indent=2, default=str))
    else:
        typer.echo(text)
