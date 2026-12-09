"""WorkspacePaths: single source of truth for manifest/assets/cache locations.

Invariant (PLAN §5.3): every subsystem resolves paths through here and never
hardcodes ``<repo_root>/.tasks``.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from huginn.core.models import STORAGE_MODES


def find_repo_root(start: Path | None = None, explicit: Path | None = None) -> Path:
    """Discover repo root by walking up to a ``.git`` entry (dir or file)."""
    if explicit is not None:
        root = explicit.expanduser().resolve()
        return root.parent if root.is_file() else root
    current = (start or Path.cwd()).expanduser().resolve()
    if current.is_file():
        current = current.parent
    for candidate in (current, *current.parents):
        if (candidate / ".git").exists():
            return candidate
    return current


def _detect_storage_mode(root: Path) -> str:
    shadow_manifest = root / "__tasks__" / "shadow" / ".tasks"
    if shadow_manifest.is_file():
        return "shadow"
    manifest = root / ".tasks"
    if manifest.is_file():
        try:
            with manifest.open("rb") as fh:
                data = tomllib.load(fh)
            mode = str(data.get("project", {}).get("storage_mode", "working_tree"))
            if mode in STORAGE_MODES:
                return mode
        except Exception:
            pass
    return "working_tree"


@dataclass(frozen=True)
class WorkspacePaths:
    repo_root: Path
    storage_mode: str = "working_tree"

    def __post_init__(self) -> None:
        if self.storage_mode not in STORAGE_MODES:
            raise ValueError(
                f"storage_mode must be one of {STORAGE_MODES}, got {self.storage_mode!r}"
            )
        object.__setattr__(self, "repo_root", Path(self.repo_root).expanduser().resolve())

    @classmethod
    def for_root(
        cls, root: Path, storage_mode: str | None = None
    ) -> WorkspacePaths:
        return cls(
            repo_root=root,
            storage_mode=storage_mode or _detect_storage_mode(Path(root)),
        )

    @classmethod
    def discover(
        cls,
        start: Path | None = None,
        explicit: Path | None = None,
        storage_mode: str | None = None,
    ) -> WorkspacePaths:
        return cls.for_root(find_repo_root(start, explicit), storage_mode)

    @property
    def is_shadow(self) -> bool:
        return self.storage_mode == "shadow"

    @property
    def cache_dir(self) -> Path:
        return self.repo_root / "__tasks__"

    @property
    def db_path(self) -> Path:
        return self.cache_dir / "index.db"

    @property
    def manifest_path(self) -> Path:
        if self.is_shadow:
            return self.cache_dir / "shadow" / ".tasks"
        return self.repo_root / ".tasks"

    @property
    def assets_dir(self) -> Path:
        if self.is_shadow:
            return self.cache_dir / "shadow" / ".tasks.assets"
        return self.repo_root / ".tasks.assets"

    def ensure_dirs(self) -> None:
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        if self.is_shadow:
            self.manifest_path.parent.mkdir(parents=True, exist_ok=True)
