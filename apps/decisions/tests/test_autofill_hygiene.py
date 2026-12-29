from __future__ import annotations

from pathlib import Path

from toolbox_core.testing import assert_toolbox_app_contract


def test_decisions_full_13_point_toolbox_contract() -> None:
    assert_toolbox_app_contract(
        Path(__file__).resolve().parents[1],
        app_key="decisions",
        strict_ui_chassis=True,
        require_advisor=True,
        require_pwa=True,
        require_feedback=True,
        allow_manual_v=False,
    )
