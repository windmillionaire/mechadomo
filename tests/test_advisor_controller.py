"""Exercise shared toolbox_core UI SSE reader and advisor controller in Node."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest


def test_advisor_controller_js() -> None:
    if not shutil.which("node"):
        if os.environ.get("TOOLBOX_CI_STRICT", "").strip().lower() in {"1", "true", "yes"}:
            pytest.fail("Node is required to exercise shared UI JS modules under TOOLBOX_CI_STRICT=1")
        pytest.skip("Node is required to exercise shared UI JS modules")
    subprocess.run(
        ["node", "--test", str(Path(__file__).with_name("advisor_controller.mjs"))],
        check=True,
        timeout=30,
    )
