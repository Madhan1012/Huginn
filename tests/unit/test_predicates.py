import pytest

from huginn.core.models import Device
from huginn.core.predicates import PredicateError, evaluate, runnable_here
from huginn.hardware.matcher import default_capabilities, match_device
from huginn.hardware.probe import HardwareProfile


def profile(
    hostname: str = "ws-01",
    os: str = "linux",
    arch: str = "x86_64",
    ram_gb: float = 64.0,
    gpu_vendor: str | None = None,
    gpu_model: str = "",
    vram_gb: float = 0.0,
    is_headless: bool = False,
    is_ssh: bool = False,
) -> HardwareProfile:
    return HardwareProfile(
        hostname=hostname,
        os=os,
        arch=arch,
        ram_gb=ram_gb,
        gpu_vendor=gpu_vendor,
        gpu_model=gpu_model,
        vram_gb=vram_gb,
        is_headless=is_headless,
        is_ssh=is_ssh,
    )


def test_builtin_predicates():
    p = profile(gpu_vendor="nvidia", gpu_model="RTX 5060 Ti", vram_gb=16.0)
    assert evaluate("@any", p)
    assert evaluate("@gpu", p)
    assert not evaluate("@no-gpu", p)
    assert evaluate("@linux", p) and evaluate("@gui", p)
    assert not evaluate("@macos", p) and not evaluate("@headless", p)


def test_low_vram_integrated_gpu_is_no_gpu():
    p = profile(gpu_vendor="nvidia", gpu_model="Integrated", vram_gb=2.0)
    assert not evaluate("@gpu", p)
    assert evaluate("@no-gpu", p)
    assert not evaluate("@vram>=8g", p)
    assert evaluate("@vram<=4g", p)


def test_apple_gpu_via_explicit_capability_only():
    p = profile(
        os="darwin", arch="arm64", gpu_vendor="apple",
        gpu_model="Apple M3 Max", vram_gb=0.0,
    )
    assert not evaluate("@gpu", p)
    assert evaluate("@gpu", p, capabilities=["@gpu"])
    assert evaluate("@macos", p)


def test_resource_and_compound_predicates():
    p = profile(ram_gb=32.0)
    assert evaluate("@ram>=32g", p)
    assert evaluate("@RAM>=16GB", p)
    assert not evaluate("@ram<=16g", p)
    assert evaluate("@linux @ram>=32g", p)
    assert evaluate("@linux, @ram>=32g", p)
    assert not evaluate("@linux @ram>=64g", p)
    assert evaluate("", p)


def test_alias_and_matched_capabilities():
    devices = {
        "workstation": Device(hostname="ws-01", os="linux", capabilities=["@workstation", "@gpu"]),
        "laptop": Device(hostname="lap", os="linux", capabilities=["@laptop"]),
    }
    p = profile()
    assert runnable_here("@workstation", p, matched_alias="workstation", devices=devices)
    assert runnable_here("@gpu", p, matched_alias="workstation", devices=devices)
    assert not runnable_here("@laptop", p, matched_alias="workstation", devices=devices)


def test_malformed_resource_predicate_raises():
    with pytest.raises(PredicateError):
        evaluate("@ram>32g", profile())


def test_match_device_exact_prefix_local_and_override():
    devices = {
        "laptop": Device(hostname="LAP-01.local", os="linux"),
        "workstation": Device(hostname="ws", os="linux"),
    }
    assert match_device(profile(hostname="lap-01"), devices) == "laptop"
    assert match_device(profile(hostname="WS-01"), devices) == "workstation"
    assert match_device(profile(), devices, override="laptop") == "laptop"
    assert match_device(profile(hostname="unknown"), devices) is None


def test_default_capabilities():
    p = profile(gpu_vendor="amd", gpu_model="7900", vram_gb=24.0, ram_gb=64.0, is_headless=True)
    caps = default_capabilities(p)
    assert "@linux" in caps and "@gpu" in caps and "@ram>=32g" in caps and "@headless" in caps
