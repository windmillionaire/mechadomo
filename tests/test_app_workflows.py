"""Exercise browser handlers with deterministic Node substitutes for network and storage."""

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="Node is required to exercise browser handlers")
def test_app_workflows() -> None:
    subprocess.run(["node", str(Path(__file__).with_name("app_workflows.mjs"))], check=True, timeout=30)
