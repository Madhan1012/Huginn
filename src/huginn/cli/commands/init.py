"""huginn init: probe hardware, detect stack, create manifest + cache."""

from __future__ import annotations

from pathlib import Path

import typer

from huginn.cli.commands.common import CliState, fail, resolve_paths, state_from_ctx
from huginn.core.conflicts import ManifestConflictError
from huginn.core.manifest import Manifest, ManifestValidationError
from huginn.hardware.matcher import default_capabilities, match_device, slugify_hostname
from huginn.hardware.probe import probe_hardware
from huginn.storage import db as storage_db
from huginn.storage.exclude import ensure_excluded
from huginn.storage.scanner import refresh_index

_STACK_MARKERS: dict[str, tuple[str, ...]] = {
    "python": ("pyproject.toml", "setup.py", "requirements.txt", "Pipfile"),
    "rust": ("Cargo.toml",),
    "node": ("package.json",),
    "go": ("go.mod",),
    "java": ("pom.xml", "build.gradle"),
}


def detect_stack(root: Path, max_depth: int = 5) -> list[str]:
    import os

    from huginn.storage.scanner import ALWAYS_SKIP, _is_ignored, load_ignore_spec

    root = Path(root)
    found = [
        name for name, markers in _STACK_MARKERS.items()
        if any((root / marker).is_file() for marker in markers)
    ]
    # CUDA sources anywhere shallow in the tree (gitignore-pruned, depth-capped).
    spec = load_ignore_spec(root)
    stack: list[tuple[Path, str, int]] = [(root, "", 0)]
    cuda_found = False
    while stack and not cuda_found:
        dir_path, prefix, depth = stack.pop()
        try:
            scandir = os.scandir(dir_path)
        except OSError:
            continue
        with scandir:
            for entry in scandir:
                if entry.name in ALWAYS_SKIP and not prefix:
                    continue
                rel = f"{prefix}{entry.name}"
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                if _is_ignored(spec, rel, is_dir):
                    continue
                if is_dir:
                    if depth < max_depth:
                        stack.append((Path(entry.path), f"{rel}/", depth + 1))
                elif entry.name.endswith((".cu", ".cuh")):
                    cuda_found = True
                    break
    if cuda_found:
        found.append("cuda")
    return found


def init_command(
    ctx: typer.Context,
    shadow: bool = typer.Option(False, "--shadow", help="Use shadow storage paths."),
    no_ui: bool = typer.Option(False, "--no-ui", help="Do not launch any UI."),
    name: str | None = typer.Option(None, "--name", help="Project name (default: repo dir name)."),
) -> None:
    state: CliState = state_from_ctx(ctx)
    mode = "shadow" if shadow else None
    paths = resolve_paths(state, storage_mode=mode)
    paths.ensure_dirs()
    profile = probe_hardware()
    stack = detect_stack(paths.repo_root)

    if paths.manifest_path.is_file():
        try:
            manifest = Manifest.load(paths.manifest_path)
        except (ManifestConflictError, ManifestValidationError) as exc:
            fail(str(exc))
            raise
        data = manifest.to_data()
        alias = state.device or match_device(profile, data.devices) \
            or slugify_hostname(profile.hostname)
        if alias not in data.devices:
            manifest.upsert_device(
                alias, hostname=profile.hostname, os_name=profile.os,
                capabilities=default_capabilities(profile),
            )
        created = False
    else:
        alias = state.device or slugify_hostname(profile.hostname)
        manifest = Manifest.create(
            paths.manifest_path,
            name=name or paths.repo_root.name,
            storage_mode=paths.storage_mode,
            device_alias=alias,
            hostname=profile.hostname,
            os_name=profile.os,
            capabilities=default_capabilities(profile),
        )
        created = True

    manifest.save()
    data = manifest.to_data()
    if alias not in data.devices:  # defensive; create() already added it
        manifest.upsert_device(
            alias, hostname=profile.hostname, os_name=profile.os,
            capabilities=default_capabilities(profile),
        )
        manifest.save()
        data = manifest.to_data()

    excluded = ensure_excluded(paths.repo_root)
    refresh_index(paths, data, profile=profile, matched_alias=alias, devices=data.devices)
    conn = storage_db.connect(paths.db_path)
    try:
        storage_db.init_schema(conn)
        storage_db.save_device_cache(conn, profile, alias)
    finally:
        conn.close()

    caps = data.devices[alias].capabilities if alias in data.devices else []
    if state.json:
        import json

        typer.echo(json.dumps({
            "initialized": str(paths.manifest_path),
            "created": created,
            "project": data.project.name,
            "storage_mode": paths.storage_mode,
            "device": alias,
            "capabilities": caps,
            "stack": stack,
            "excluded_tasks_cache": excluded or paths.cache_dir.exists(),
            "profile": {
                "hostname": profile.hostname, "os": profile.os,
                "arch": profile.arch, "ram_gb": profile.ram_gb,
                "gpu_vendor": profile.gpu_vendor, "gpu_model": profile.gpu_model,
                "vram_gb": profile.vram_gb, "is_headless": profile.is_headless,
            },
        }, indent=2))
        return

    action = "Created" if created else "Updated existing"
    typer.echo(f"{action} {paths.manifest_path}")
    typer.echo(f"project: {data.project.name}  storage: {paths.storage_mode}")
    typer.echo(f"device: {alias} ({', '.join(caps) or 'no capabilities'})")
    typer.echo(f"device profile: {profile.summary()}")
    if stack:
        typer.echo(f"detected stack: {', '.join(stack)}")
    typer.echo(f"cache: {paths.db_path} (__tasks__/ excluded from git: {excluded})")
    if not no_ui:
        if profile.is_headless or profile.is_ssh:
            typer.echo("headless/SSH detected: run `huginn tui` for the terminal UI.")
        else:
            typer.echo("Open the Web Studio anytime with `huginn ui`.")
