"""Host hardware profile: OS/arch/hostname/RAM/headless-SSH/GPU (FR-2)."""

from __future__ import annotations

import os
import platform
import socket
from collections.abc import Mapping
from dataclasses import dataclass

from huginn.hardware.gpu import GpuInfo, Runner, default_runner, is_discrete_gpu, probe_gpu


@dataclass(frozen=True)
class HardwareProfile:
    hostname: str
    os: str  # "linux" | "darwin" | "windows"
    arch: str  # e.g. "x86_64" | "arm64"
    ram_gb: float
    gpu_vendor: str | None = None
    gpu_model: str = ""
    vram_gb: float = 0.0
    gpu_count: int = 0
    is_headless: bool = False
    is_ssh: bool = False

    @property
    def has_discrete_gpu(self) -> bool:
        return is_discrete_gpu(GpuInfo(self.gpu_vendor, self.gpu_model, self.vram_gb))

    def summary(self) -> str:
        parts = [self.hostname or "unknown-host", self.os]
        if self.gpu_model:
            gpu = self.gpu_model if self.vram_gb == 0 else f"{self.gpu_model} {self.vram_gb:g}GB"
            parts.append(gpu)
        short = "headless" if self.is_headless else "gui"
        return f"{' - '.join(parts)} ({self.ram_gb:.0f}GB RAM, {short})"


def normalize_os(system: str) -> str:
    lowered = system.lower()
    if "darwin" in lowered or "mac" in lowered:
        return "darwin"
    if "win" in lowered:
        return "windows"
    return "linux"


def detect_headless(os_name: str, env: Mapping[str, str], release: str = "") -> bool:
    if os_name != "linux":
        return detect_ssh(env) and not env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY")
    is_wsl = "microsoft" in release.lower() or "WSL_DISTRO_NAME" in env
    if is_wsl:
        return False
    return not env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY")


def detect_ssh(env: Mapping[str, str]) -> bool:
    return bool(env.get("SSH_CONNECTION") or env.get("SSH_TTY"))


def total_ram_gb() -> float:
    try:
        import psutil  # lazy: keeps CLI cold-start light (NFR-1)

        return round(psutil.virtual_memory().total / (1024**3), 2)
    except Exception:
        try:
            pages = os.sysconf("SC_PHYS_PAGES")  # type: ignore[attr-defined]
            page_size = os.sysconf("SC_PAGE_SIZE")  # type: ignore[attr-defined]
            return round(pages * page_size / (1024**3), 2)
        except (ValueError, OSError, AttributeError):
            return 0.0


def probe_hardware(
    env: Mapping[str, str] | None = None,
    runner: Runner = default_runner,
    *,
    hostname: str | None = None,
    os_name: str | None = None,
    arch: str | None = None,
    ram_gb: float | None = None,
    release: str | None = None,
) -> HardwareProfile:
    environ = env if env is not None else os.environ
    resolved_os = normalize_os(os_name or platform.system())
    resolved_arch = (arch or platform.machine() or "unknown").lower()
    gpu = probe_gpu(resolved_os, resolved_arch, runner)
    return HardwareProfile(
        hostname=hostname or socket.gethostname(),
        os=resolved_os,
        arch=resolved_arch,
        ram_gb=ram_gb if ram_gb is not None else total_ram_gb(),
        gpu_vendor=gpu.vendor,
        gpu_model=gpu.model,
        vram_gb=gpu.vram_gb,
        gpu_count=gpu.count,
        is_headless=detect_headless(resolved_os, environ, release or platform.release()),
        is_ssh=detect_ssh(environ),
    )
