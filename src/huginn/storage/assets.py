"""Versioned media directory helpers (.tasks.assets/, PLAN §4.3)."""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from pathlib import Path

_EXT_RE = re.compile(r"[^a-z0-9]")
_MAX_EXT_LEN = 8


def asset_filename(content: bytes, ext: str, now: datetime | None = None) -> str:
    """Deterministic collision-resistant name: YYYYMMDD-<sha256[:8]>.<ext>."""
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%d")
    digest = hashlib.sha256(content).hexdigest()[:8]
    clean_ext = _EXT_RE.sub("", ext.lower().lstrip("."))[:_MAX_EXT_LEN] or "bin"
    return f"{stamp}-{digest}.{clean_ext}"


def safe_asset_path(assets_dir: Path, filename: str) -> Path:
    """Resolve `filename` strictly inside assets_dir (traversal protection)."""
    if not filename or filename.strip() != filename:
        raise ValueError(f"invalid asset filename: {filename!r}")
    candidate = Path(filename)
    if candidate.is_absolute() or ".." in candidate.parts or len(candidate.parts) != 1:
        raise ValueError(f"asset path escapes assets dir: {filename!r}")
    base = Path(assets_dir).resolve()
    resolved = (base / candidate.name).resolve()
    if not resolved.is_relative_to(base):
        raise ValueError(f"asset path escapes assets dir: {filename!r}")
    return resolved


def save_asset(assets_dir: Path, content: bytes, ext: str, now: datetime | None = None) -> Path:
    name = asset_filename(content, ext, now)
    target = safe_asset_path(assets_dir, name)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    return target
