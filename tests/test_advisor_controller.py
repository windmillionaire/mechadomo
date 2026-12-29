"""Exercise shared toolbox_core UI SSE reader and advisor controller in Node."""

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="Node is required to exercise shared UI JS modules")
def test_advisor_controller_js() -> None:
    subprocess.run(
        ["node", "--test", str(Path(__file__).with_name("advisor_controller.mjs"))],
        check=True,
        timeout=30,
    )
