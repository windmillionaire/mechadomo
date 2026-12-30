"""Exercise browser handlers with deterministic Node substitutes for network and storage."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest


def test_app_workflows() -> None:
    if not shutil.which("node"):
        if os.environ.get("TOOLBOX_CI_STRICT", "").strip().lower() in {"1", "true", "yes"}:
            pytest.fail("Node is required to exercise browser handlers under TOOLBOX_CI_STRICT=1")
        pytest.skip("Node is required to exercise browser handlers")
    subprocess.run(["node", str(Path(__file__).with_name("app_workflows.mjs"))], check=True, timeout=30)
