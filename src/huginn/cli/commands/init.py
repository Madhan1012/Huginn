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


def detect_stack(root: Path) -> list[str]:
    root = Path(root)
    found = [
        name for name, markers in _STACK_MARKERS.items()
        if any((root / marker).is_file() for marker in markers)
    ]
    # CUDA sources anywhere shallow in the tree (bounded walk).
    for pattern in ("*.cu", "*.cuh"):
        hit = False
        for path in root.rglob(pattern):
            if ".git" in path.parts or "__tasks__" in path.parts:
                continue
            hit = True
            break
        if hit:
            found.append("cuda")
            break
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
            typer.echo("headless/SSH detected: TUI arrives in Milestone 3 (`huginn ui` fallback).")
        else:
            typer.echo("Web Studio arrives in Milestone 2 (`huginn ui`); CLI is fully usable now.")
