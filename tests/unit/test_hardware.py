import json

from huginn.hardware.gpu import parse_nvidia_smi, parse_rocm_smi, probe_gpu
from huginn.hardware.probe import detect_headless, detect_ssh, probe_hardware


def test_parse_nvidia_smi():
    info = parse_nvidia_smi("NVIDIA GeForce RTX 5060 Ti, 16311\n")
    assert info is not None
    assert info.vendor == "nvidia" and info.model.startswith("NVIDIA")
    assert info.vram_gb == 15.93


def test_parse_rocm_smi_json():
    card = {"Product Name": "RX 7900 XTX", "VRAM Total Memory (B)": 24 * 1024**3}
    payload = json.dumps({"Card0": card})
    info = parse_rocm_smi(payload)
    assert info is not None and info.vendor == "amd" and info.vram_gb == 24.0


def test_probe_gpu_falls_back_when_tools_absent():
    info = probe_gpu("linux", "x86_64", runner=lambda cmd, timeout=0.5: None)
    assert info.vendor is None and info.vram_gb == 0.0


def test_probe_gpu_apple_silicon():
    def runner(cmd, timeout=0.5):
        if cmd[0] == "sysctl" and any("brand_string" in part for part in cmd):
            return "Apple M3 Max\n"
        return None

    info = probe_gpu("darwin", "arm64", runner=runner)
    assert info.vendor == "apple" and info.model == "Apple M3 Max"


def test_headless_and_ssh_detection():
    assert detect_headless("linux", {}, release="6.1 generic")
    assert not detect_headless("linux", {"DISPLAY": ":0"}, release="6.1")
    assert not detect_headless("linux", {}, release="6.1-Microsoft")  # WSL
    assert not detect_headless("darwin", {}, release="")
    assert detect_ssh({"SSH_CONNECTION": "x"})
    assert not detect_ssh({})


def test_probe_hardware_with_mocked_runner():
    def runner(cmd, timeout=0.5):
        if cmd[0] == "nvidia-smi":
            return "RTX 4090, 24564\n"
        return None

    p = probe_hardware(env={"SSH_CONNECTION": "1.2.3.4"}, runner=runner,
                       hostname="ws", os_name="Linux", arch="x86_64", ram_gb=64.0)
    assert p.os == "linux" and p.gpu_vendor == "nvidia" and p.vram_gb == 23.99
    assert p.has_discrete_gpu and p.is_ssh
