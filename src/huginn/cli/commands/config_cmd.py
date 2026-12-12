"""huginn config list|get|set|alias (Milestone 4.2 global config)."""

from __future__ import annotations

import typer

from huginn.cli.commands.common import emit, fail, state_from_ctx
from huginn.core import user_config

ValueArgument = typer.Argument(
    [], help="Value (set) or alias command words (alias)."
)


def config_command(
    ctx: typer.Context,
    action: str = typer.Argument("list", help="list | get | set | alias"),
    key: str = typer.Argument("", help="Config key (get/set) or alias name (alias)."),
    value: list[str] = ValueArgument,
) -> None:
    state = state_from_ctx(ctx)
    # Trailing words starting with '-' (alias targets like "status --brief")
    # land in ctx.args thanks to allow_extra_args registration in app.py.
    extra = list(getattr(ctx, "args", []) or [])
    value = [*value, *extra]
    data = user_config.load_config()
    if action == "list":
        lines = []
        flat: dict[str, str] = {}
        for k, v in data.items():
            if k == "aliases" and isinstance(v, dict):
                for alias, command in v.items():
                    flat[f"alias.{alias}"] = str(command)
            else:
                flat[str(k)] = str(v)
        lines = [f"{k} = {v}" for k, v in sorted(flat.items())]
        emit(state, {"config": flat}, "\n".join(lines) or "(no config)")
        return
    if action == "get":
        if not key:
            fail("usage: huginn config get <key>")
        found = user_config.get_config(key)
        emit(state, {"key": key, "value": found}, found or "")
        return
    if action == "set":
        if not key or not value:
            fail("usage: huginn config set <key> <value>")
        user_config.set_config(key, " ".join(value))
        emit(state, {"key": key, "value": " ".join(value)}, f"set {key}")
        return
    if action == "alias":
        if not key or not value:
            fail('usage: huginn config alias <name> <command...>')
        command = " ".join(value)
        user_config.set_alias(key, command)
        emit(state, {"alias": key, "command": command}, f"alias {key} -> {command}")
        return
    fail(f"unknown config action: {action} (list|get|set|alias)")
