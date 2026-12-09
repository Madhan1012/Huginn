"""Match the current host to a [devices.<alias>] entry (PLAN §5.1)."""

from __future__ import annotations

import os
from collections.abc import Mapping

from huginn.hardware.probe import HardwareProfile


def _device_hostname(device) -> str:
    if device is None:
        return ""
    if isinstance(device, Mapping):
        return str(device.get("hostname", ""))
    return str(getattr(device, "hostname", "") or "")


def _normalize_host(hostname: str) -> str:
    host = hostname.strip().lower()
    if host.endswith(".local"):
        host = host[: -len(".local")]
    return host


def match_device(
    profile: HardwareProfile,
    devices: Mapping[str, object],
    override: str | None = None,
) -> str | None:
    """Exact host match wins; else a device hostname that is a prefix of ours."""
    chosen = override or os.environ.get("HUGINN_DEVICE") or None
    if chosen:
        return chosen if chosen in devices else chosen
    host = _normalize_host(profile.hostname)
    if not host:
        return None
    prefix_match: str | None = None
    for alias, device in devices.items():
        candidate = _normalize_host(_device_hostname(device))
        if not candidate:
            continue
        if candidate == host:
            return alias
        if host.startswith(candidate) and prefix_match is None:
            prefix_match = alias
    return prefix_match


def default_capabilities(profile: HardwareProfile) -> list[str]:
    """Capabilities auto-declared for a newly probed device."""
    caps: list[str] = ["@macos" if profile.os == "darwin" else f"@{profile.os}"]
    if profile.has_discrete_gpu:
        caps.append("@gpu")
    if profile.ram_gb >= 32:
        caps.append("@ram>=32g")
    caps.append("@headless" if profile.is_headless else "@gui")
    return caps


def slugify_hostname(hostname: str) -> str:
    host = _normalize_host(hostname) or "device"
    cleaned = "".join(ch if (ch.isalnum() or ch in "-_") else "-" for ch in host)
    return cleaned.strip("-") or "device"
