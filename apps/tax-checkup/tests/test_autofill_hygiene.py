from __future__ import annotations

from pathlib import Path

from toolbox_core.testing import assert_toolbox_app_contract

APP_DIR = Path(__file__).resolve().parents[1]


def test_toolbox_app_13_point_contract() -> None:
    assert_toolbox_app_contract(
        APP_DIR,
        app_key="tax",
        strict_ui_chassis=True,
        require_advisor=True,
        require_pwa=True,
        require_feedback=True,
        allow_manual_v=False,
    )
