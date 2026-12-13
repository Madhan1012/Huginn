"""Global user config at ~/.config/huginn/config.toml (XDG).

Holds user-level preferences only (default device, editor, verb aliases) —
never project data, which stays in each repo's .tasks. Precedence:
CLI flag > environment (HUGINN_DEVICE) > repo detection > global config.
"""

from __future__ import annotations

import os
import shlex
import tomllib
from pathlib import Path


def config_dir() -> Path:
    # XDG_CONFIG_HOME wins on every platform (consistent for WSL/SSH/cmder
    # setups and tests); APPDATA is only the Windows default when unset.
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / "huginn"
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        return base / "huginn"
    return Path.home() / ".config" / "huginn"


def config_path() -> Path:
    return config_dir() / "config.toml"


def load_config() -> dict:
    path = config_path()
    if not path.is_file():
        return {}
    try:
        with path.open("rb") as fh:
            return tomllib.load(fh)
    except Exception:
        return {}


def get_config(key: str, default: str | None = None) -> str | None:
    value = load_config().get(key)
    return str(value) if value is not None else default


def aliases() -> dict[str, str]:
    raw = load_config().get("aliases") or {}
    return {str(k): str(v) for k, v in dict(raw).items()}


def _save(data: dict) -> None:
    import tomlkit

    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = tomlkit.document()
    for key, value in data.items():
        if key == "aliases" and isinstance(value, dict):
            table = tomlkit.table()
            for alias, command in value.items():
                table.add(str(alias), str(command))
            doc.add("aliases", table)
        else:
            doc.add(str(key), str(value))
    path.write_text(tomlkit.dumps(doc), encoding="utf-8", newline="\n")


def set_config(key: str, value: str) -> None:
    data = load_config()
    data[key] = value
    _save(data)


def set_alias(name: str, command: str) -> None:
    data = load_config()
    table = dict(data.get("aliases") or {})
    table[name] = command
    data["aliases"] = table
    _save(data)


def _command_index(argv: list[str]) -> int | None:
    """Index of the subcommand token, skipping global options before it."""
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in ("--repo", "--device"):
            i += 2
            continue
        if tok.startswith(("--repo=", "--device=")) or tok.startswith("-"):
            i += 1
            continue
        return i
    return None


def expand_alias(argv: list[str], alias_map: dict[str, str] | None = None) -> list[str]:
    """Expand a user alias in subcommand position (cycle-safe, max 5 hops).

    Global options may precede the command (`huginn --repo X standup`), so
    the alias is looked up at the first non-option token, not argv[0].
    """
    alias_map = aliases() if alias_map is None else alias_map
    result = list(argv)
    seen: set[str] = set()
    for _ in range(5):
        idx = _command_index(result)
        if idx is None:
            break
        name = result[idx]
        if name not in alias_map or name in seen:
            break
        seen.add(name)
        result = result[:idx] + shlex.split(alias_map[name]) + result[idx + 1:]
    return result
