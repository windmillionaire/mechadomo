"""Run the shared queue and Health replay handlers without a browser or external services."""

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="Node is required to exercise IndexedDB handlers")
def test_offline_queue() -> None:
    subprocess.run(["node", str(Path(__file__).with_name("offline_queue.mjs"))], check=True, timeout=30)


@pytest.mark.parametrize("app", ["focus-lab", "health-tracker", "language-lab", "schedule", "learn", "spending-tracker"])
def test_queue_session_integration(app: str) -> None:
    directory = Path(__file__).resolve().parents[1] / "apps" / app / "app"
    script = (directory / "static/app.js").read_text()
    assert ".setUserScope(state.user?.id)" in script
    assert '"X-Toolbox-Queue-Owner"' in script
    assert 'check_queue_owner(request, user["id"])' in (directory / "main.py").read_text()
