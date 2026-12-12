import subprocess
import sys

import huginn
from huginn.cli.app import app  # noqa: F401  (import must stay light)


def test_version_metadata_only():
    # NOTE: sys.modules assertions live in the subprocess cold-start test
    # below - in-process they would be polluted by the server test suite.
    assert huginn.__version__ == "0.1.0"


def test_cold_start_does_not_load_heavy_subsystems():
    code = (
        "import huginn.cli.app, sys;"
        "heavy=[m for m in ('fastapi','uvicorn','textual','watchfiles') if m in sys.modules];"
        "print(','.join(heavy));"
        "assert not heavy, heavy"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == ""
