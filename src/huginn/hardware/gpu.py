"""GPU probing with strict timeouts and graceful degradation (Risk 4).

Every external command runs with a 0.5s timeout via an injectable runner;
missing binaries, timeouts, and parse failures degrade silently to no-GPU.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from dataclasses import dataclass

Runner = Callable[..., str | None]
GPU_TIMEOUT_S = 0.5
DISCRETE_GPU_MIN_VRAM_GB = 4.0


@dataclass(frozen=True)
class GpuInfo:
    vendor: str | None = None  # "nvidia" | "amd" | "apple" | None
    model: str = ""
    vram_gb: float = 0.0
    count: int = 0


def default_runner(cmd: list[str], timeout: float = GPU_TIMEOUT_S) -> str | None:
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def parse_nvidia_smi(output: str) -> GpuInfo | None:
    """Parse `nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits`.

    On multi-GPU hosts, picks the GPU with the highest VRAM and records gpu count.
    """
    gpus: list[tuple[str, float]] = []
    for line in output.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2 and parts[0]:
            try:
                mib = float(parts[1])
            except ValueError:
                continue
            gpus.append((parts[0], round(mib / 1024.0, 2)))
    if not gpus:
        return None
    best_model, best_vram = max(gpus, key=lambda item: item[1])
    return GpuInfo("nvidia", best_model, best_vram, count=len(gpus))


def parse_rocm_smi(output: str) -> GpuInfo | None:
    """Parse `rocm-smi --showproductname --showmeminfo vram --json` defensively."""
    try:
        data = json.loads(output)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    gpus: list[tuple[str, float]] = []
    for card in data.values():
        if not isinstance(card, dict):
            continue
        vram_gb = 0.0
        model = "AMD GPU"
        for key, value in card.items():
            lowered = key.lower()
            if "vram" in lowered and "total" in lowered:
                try:
                    vram_gb = round(float(value) / (1024**3), 2)
                except (TypeError, ValueError):
                    pass
            if "product" in lowered or "card model" in lowered or "name" in lowered:
                if isinstance(value, str) and value.strip():
                    model = value.strip()
        if vram_gb > 0:
            gpus.append((model, vram_gb))
    if not gpus:
        return None
    best_model, best_vram = max(gpus, key=lambda item: item[1])
    return GpuInfo("amd", best_model, best_vram, count=len(gpus))


def probe_gpu(
    os_name: str, arch: str, runner: Runner = default_runner
) -> GpuInfo:
    nvidia = runner(
        [
            "nvidia-smi", "--query-gpu=name,memory.total",
            "--format=csv,noheader,nounits",
        ]
    )
    if nvidia:
        info = parse_nvidia_smi(nvidia)
        if info:
            return info
    rocm = runner(["rocm-smi", "--showproductname", "--showmeminfo", "vram", "--json"])
    if rocm:
        info = parse_rocm_smi(rocm)
        if info:
            return info
    if os_name == "darwin" and arch in ("arm64", "aarch64"):
        brand = runner(["sysctl", "-n", "machdep.cpu.brand_string"])
        if brand and brand.strip():
            mem_raw = runner(["sysctl", "-n", "hw.memsize"])
            vram_gb = 0.0
            if mem_raw:
                try:
                    vram_gb = round(float(mem_raw.strip()) / (1024**3), 2)
                except ValueError:
                    vram_gb = 0.0
            return GpuInfo("apple", brand.strip(), vram_gb, count=1)
    return GpuInfo()


def is_discrete_gpu(info: GpuInfo) -> bool:
    """GPU rule (PLAN §5.1): only compute discrete GPUs with VRAM >= 4 GiB."""
    return info.vendor in ("nvidia", "amd") and info.vram_gb >= DISCRETE_GPU_MIN_VRAM_GB
