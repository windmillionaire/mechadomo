from __future__ import annotations

from pathlib import Path

from toolbox_core.testing import assert_ux_and_autofill_hygiene

APP_DIR = Path(__file__).resolve().parents[1]


def test_ux_and_autofill_hygiene() -> None:
    assert_ux_and_autofill_hygiene(APP_DIR, check_close_buttons=True)
