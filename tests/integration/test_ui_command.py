import json
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

from huginn.cli.commands.ui import find_free_port


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_find_free_port_prefers_and_falls_back():
    port = _free_port()
    assert find_free_port(port) == port
    # Occupied preferred port falls back to an OS-assigned free port.
    with socket.socket() as blocker:
        blocker.bind(("127.0.0.1", 0))
        blocker.listen()
        taken = blocker.getsockname()[1]
        assert find_free_port(taken) != taken


@pytest.mark.integration
def test_ui_serves_state_over_http(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "huginn.cli.app", "--repo", str(tmp_path),
         "ui", "--port", str(port), "--no-open"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        url = f"http://127.0.0.1:{port}/api/state"
        deadline = time.time() + 30
        payload = None
        while time.time() < deadline:
            if proc.poll() is not None:
                out = proc.stdout.read() if proc.stdout else ""
                pytest.fail(f"ui exited early ({proc.returncode}): {out}")
            try:
                with urllib.request.urlopen(url, timeout=2) as resp:
                    payload = json.loads(resp.read().decode())
                break
            except OSError:
                time.sleep(0.25)
        assert payload is not None, "studio did not come up"
        assert payload["initialized"] is False  # no init yet in this repo

        # Initialize through the API (with CSRF header) and re-check.
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/init",
            data=json.dumps({"name": "demo"}).encode(),
            headers={"Content-Type": "application/json", "X-Huginn-Request": "1"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            created = json.loads(resp.read().decode())
        assert created["project"]["name"] == "demo"
        assert (tmp_path / ".tasks").is_file()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
