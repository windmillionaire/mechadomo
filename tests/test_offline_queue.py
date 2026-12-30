"""Run the shared queue and Health replay handlers without a browser or external services."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest


def test_offline_queue() -> None:
    if not shutil.which("node"):
        if os.environ.get("TOOLBOX_CI_STRICT", "").strip().lower() in {"1", "true", "yes"}:
            pytest.fail("Node is required to exercise IndexedDB handlers under TOOLBOX_CI_STRICT=1")
        pytest.skip("Node is required to exercise IndexedDB handlers")
    subprocess.run(["node", str(Path(__file__).with_name("offline_queue.mjs"))], check=True, timeout=30)


@pytest.mark.parametrize("app", ["focus-lab", "health-tracker", "language-lab", "schedule", "learn", "spending-tracker"])
def test_queue_session_integration(app: str) -> None:
    directory = Path(__file__).resolve().parents[1] / "apps" / app / "app"
    scripts = "\n".join(
        path.read_text(encoding="utf-8")
        for path in sorted((directory / "static").rglob("*.js"))
        if path.is_file()
    )
    python_sources = "\n".join(
        path.read_text(encoding="utf-8")
        for path in sorted(directory.rglob("*.py"))
        if path.is_file()
    )
    assert ".setUserScope(state.user?.id)" in scripts
    assert '"X-Toolbox-Queue-Owner"' in scripts
    assert (
        'enforce_queue_owner=True' in python_sources
        or 'check_queue_owner(request, user["id"])' in python_sources
    )
