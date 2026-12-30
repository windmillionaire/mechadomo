"""Run the Layer 1 Node `--test` + `happy-dom` frontend runtime smoke suite."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SMOKE_DIR = REPO_ROOT / "tests" / "frontend_smoke"
LOADER_SCRIPT = SMOKE_DIR / "register_loader.mjs"


def _is_strict_mode() -> bool:
    return os.environ.get("TOOLBOX_CI_STRICT", "").strip().lower() in {"1", "true", "yes"}


def _has_happy_dom() -> bool:
    return (REPO_ROOT / "node_modules" / "happy-dom" / "package.json").is_file()


def test_frontend_smoke_suite() -> None:
    strict = _is_strict_mode()
    node = shutil.which("node")
    if not node:
        msg = "Node is required to run the Layer 1 frontend runtime smoke suite."
        if strict:
            pytest.fail(f"{msg} (TOOLBOX_CI_STRICT=1)")
        pytest.skip(msg)

    if not _has_happy_dom():
        msg = (
            "happy-dom is not installed in root node_modules/. "
            "Run `npm ci` at the repository root to enable Layer 1 frontend smoke tests."
        )
        if strict:
            pytest.fail(f"{msg} (TOOLBOX_CI_STRICT=1)")
        pytest.skip(msg)

    test_files = sorted(SMOKE_DIR.glob("test_*.mjs"))
    assert test_files, f"No smoke test modules found in {SMOKE_DIR}"

    cmd = [
        node,
        "--test",
        "--import",
        str(LOADER_SCRIPT),
        *(str(p) for p in test_files),
    ]
    proc = subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if proc.returncode != 0:
        combined = "\n".join(part for part in (proc.stdout.strip(), proc.stderr.strip()) if part)
        pytest.fail(f"Layer 1 frontend smoke suite failed (exit {proc.returncode}):\n{combined[-4000:]}")


def test_frontend_smoke_strict_mode_fails_when_happy_dom_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TOOLBOX_CI_STRICT", "1")
    monkeypatch.setitem(globals(), "_has_happy_dom", lambda: False)
    with pytest.raises(pytest.fail.Exception, match="happy-dom is not installed"):
        test_frontend_smoke_suite()
