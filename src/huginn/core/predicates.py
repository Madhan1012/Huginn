"""Device capability predicate evaluator (PLAN §5.1).

Grammar (space/comma separated, AND semantics):
  @any | @gpu | @no-gpu | @linux | @macos | @windows | @headless | @gui
  @ram>=<N>g | @ram<=<N>g | @vram>=<N>g | @vram<=<N>g   (g/gb, case-insensitive)
  @<alias>   matched device alias, or a capability of [devices.<alias>]

GPU disambiguation: @gpu matches only discrete/compute GPUs with
vram_gb >= 4.0, unless the matched device's capabilities explicitly list
"@gpu" (e.g. Apple Silicon). Low-VRAM/integrated GPUs evaluate as @no-gpu.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence

from huginn.hardware.probe import HardwareProfile

_RESOURCE_RE = re.compile(
    r"^@(ram|vram)(>=|<=)(\d+(?:\.\d+)?)(g|gb)?$", re.IGNORECASE
)
_ALIAS_RE = re.compile(r"^@[A-Za-z0-9][A-Za-z0-9_-]*$")


class PredicateError(ValueError):
    pass


def _device_capabilities(device) -> list[str]:
    if device is None:
        return []
    if isinstance(device, Mapping):
        return [str(c).lower() for c in device.get("capabilities", [])]
    caps = getattr(device, "capabilities", [])
    return [str(c).lower() for c in caps or []]


def tokenize(expression: str) -> list[str]:
    return [t for t in re.split(r"[\s,]+", expression.strip()) if t]


def has_gpu_capability(
    profile: HardwareProfile,
    capabilities: Iterable[str] = (),
) -> bool:
    if profile.has_discrete_gpu:
        return True
    return "@gpu" in {c.lower() for c in capabilities}


def _eval_resource(
    token: str, kind: str, op: str, amount: float, profile: HardwareProfile,
    capabilities: set[str],
) -> bool:
    if kind == "ram":
        value = profile.ram_gb
    else:
        if token.lower() in capabilities:
            return True
        value = profile.vram_gb
    return value >= amount if op == ">=" else value <= amount


def evaluate_token(
    token: str,
    profile: HardwareProfile,
    *,
    matched_alias: str | None = None,
    devices: Mapping[str, object] | None = None,
    capabilities: Sequence[str] = (),
) -> bool:
    lowered = token.lower()
    caps = {c.lower() for c in capabilities}
    if lowered == "@any":
        return True
    if lowered == "@gpu":
        return has_gpu_capability(profile, caps)
    if lowered == "@no-gpu":
        return not has_gpu_capability(profile, caps)
    if lowered == "@linux":
        return profile.os == "linux"
    if lowered == "@macos":
        return profile.os == "darwin"
    if lowered == "@windows":
        return profile.os == "windows"
    if lowered == "@headless":
        return profile.is_headless
    if lowered == "@gui":
        return not profile.is_headless

    resource = _RESOURCE_RE.match(token)
    if resource:
        kind, op, amount = resource.group(1).lower(), resource.group(2), float(resource.group(3))
        return _eval_resource(token, kind, op, amount, profile, caps)
    if lowered.startswith(("@ram", "@vram")):
        raise PredicateError(f"malformed resource predicate: {token!r} (expected e.g. @ram>=32g)")

    if _ALIAS_RE.match(token):
        alias = token[1:]
        if matched_alias is not None and alias.lower() == matched_alias.lower():
            return True
        # Capability declared by *this* (matched) device, e.g. @fast.
        return lowered in caps
    raise PredicateError(f"malformed predicate: {token!r}")


def evaluate(
    expression: str | None,
    profile: HardwareProfile,
    *,
    matched_alias: str | None = None,
    devices: Mapping[str, object] | None = None,
    capabilities: Sequence[str] = (),
) -> bool:
    """All tokens must pass (AND). Empty expression behaves like @any."""
    if not expression or not expression.strip():
        return True
    if not capabilities and matched_alias and devices is not None:
        capabilities = _device_capabilities(devices.get(matched_alias))
    return all(
        evaluate_token(
            token, profile, matched_alias=matched_alias, devices=devices,
            capabilities=capabilities,
        )
        for token in tokenize(expression)
    )


def runnable_here(
    task_device: str | None,
    profile: HardwareProfile,
    *,
    matched_alias: str | None = None,
    devices: Mapping[str, object] | None = None,
) -> bool:
    caps: list[str] = []
    if matched_alias and devices is not None:
        caps = _device_capabilities(devices.get(matched_alias))
    return evaluate(
        task_device or "@any", profile, matched_alias=matched_alias,
        devices=devices, capabilities=caps,
    )
