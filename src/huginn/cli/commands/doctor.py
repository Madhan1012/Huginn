"""huginn doctor [--fix]: conflict & workspace health checker (PLAN §5.2)."""

from __future__ import annotations

import typer

from huginn.cli.commands.common import (
    CliState,
    current_profile,
    emit,
    resolve_paths,
    state_from_ctx,
)
from huginn.core.conflicts import scan_file
from huginn.core.manifest import Manifest, ManifestValidationError
from huginn.git.repo import is_git_repo
from huginn.storage import db as storage_db
from huginn.storage.exclude import ensure_excluded, is_excluded
from huginn.storage.scanner import refresh_index


def doctor_command(
    ctx: typer.Context,
    fix: bool = typer.Option(False, "--fix", help="Repair fixable issues (exclude, index)."),
) -> None:
    state: CliState = state_from_ctx(ctx)
    paths = resolve_paths(state)
    checks: list[tuple[str, bool, str]] = []  # (name, ok, detail)
    manifest: Manifest | None = None

    # 1. Manifest presence + conflict markers + schema.
    if not paths.manifest_path.is_file():
        checks.append(("manifest", False,
                       f"missing {paths.manifest_path} - run `huginn init`"))
    else:
        checks.append(("manifest", True, f"found {paths.manifest_path}"))
        conflicts = scan_file(paths.manifest_path)
        if conflicts:
            rendered = "; ".join(d.describe() for d in conflicts)
            checks.append(("conflict markers", False,
                           f"{rendered} - resolve the merge conflict in .tasks "
                           "keeping one side, then re-run `huginn doctor`"))
        else:
            checks.append(("conflict markers", True, "none found"))
            try:
                manifest = Manifest.load(paths.manifest_path)
                checks.append(("schema", True, "manifest validates"))
            except ManifestValidationError as exc:
                checks.append(("schema", False, str(exc)))

    # 2. Storage-mode consistency.
    if manifest is not None:
        mode = manifest.to_data().project.storage_mode
        ok = mode == paths.storage_mode
        checks.append(("storage mode", ok,
                       f"project.storage_mode={mode}, paths={paths.storage_mode}"))
    if paths.is_shadow:
        checks.append(("shadow manifest", paths.manifest_path.is_file(),
                       f"shadow manifest at {paths.manifest_path}"))
        from huginn.git.repo import run_git

        ref_sha = run_git(paths.repo_root, ["rev-parse", "--verify", "-q", "refs/huginn/main"])
        checks.append((
            "shadow ref",
            bool(ref_sha),
            f"refs/huginn/main at {ref_sha.strip()[:12]}" if ref_sha
            else "no refs/huginn/main yet - run `huginn handoff ...` or `huginn sync`",
        ))

    # 3. .git/info/exclude registration.
    in_git = is_git_repo(paths.repo_root)
    if not in_git:
        checks.append(("git exclude", True, "not a git repo - exclude not applicable"))
    elif is_excluded(paths.repo_root):
        checks.append(("git exclude", True, "__tasks__/ registered in .git/info/exclude"))
    elif fix:
        changed = ensure_excluded(paths.repo_root)
        checks.append(("git exclude", changed,
                       "__tasks__/ registered in .git/info/exclude (--fix)" if changed
                       else "__tasks__/ still not excluded"))
    else:
        checks.append(("git exclude", False,
                       "__tasks__/ missing from .git/info/exclude - run `huginn doctor --fix`"))

    # 4. SQLite index health.
    if not paths.db_path.is_file():
        if fix and manifest is not None:
            profile, alias = current_profile(paths, state, manifest.to_data())
            refresh_index(paths, manifest.to_data(), profile=profile,
                          matched_alias=alias, devices=manifest.to_data().devices)
            checks.append(("index db", paths.db_path.is_file(),
                           "rebuilt __tasks__/index.db (--fix)"))
        else:
            checks.append(("index db", False,
                           "missing __tasks__/index.db - run `huginn init` "
                           "or `huginn doctor --fix`"))
    else:
        conn = storage_db.connect(paths.db_path)
        try:
            ok = storage_db.integrity_ok(conn)
            version = storage_db.get_meta(conn, "schema_version")
            detail = f"integrity {'ok' if ok else 'FAILED'}, schema_version={version}"
            checks.append(("index db", ok, detail))
            if fix and manifest is not None:
                profile, alias = current_profile(paths, state, manifest.to_data())
                refresh_index(paths, manifest.to_data(), profile=profile,
                              matched_alias=alias, devices=manifest.to_data().devices)
                checks[-1] = ("index db", True, detail + "; index refreshed (--fix)")
        except Exception as exc:  # corrupt/unreadable db
            checks.append(("index db", False,
                           f"unreadable: {exc} - delete __tasks__/index.db "
                           "and re-run with --fix"))
        finally:
            conn.close()

    all_ok = all(ok for _name, ok, _detail in checks)
    lines = [f"[{'ok' if ok else 'issue'}] {name}: {detail}" for name, ok, detail in checks]
    lines.append("doctor: healthy" if all_ok else "doctor: issues found (see above)")
    emit(state, {
        "healthy": all_ok,
        "checks": [{"name": n, "ok": ok, "detail": d} for n, ok, d in checks],
    }, "\n".join(lines))
    if not all_ok:
        raise typer.Exit(code=1)
