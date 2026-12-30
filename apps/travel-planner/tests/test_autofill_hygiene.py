from __future__ import annotations

from pathlib import Path

from toolbox_core.testing import assert_toolbox_app_contract


def test_travel_app_contract_and_ui_chassis() -> None:
    assert_toolbox_app_contract(
        Path(__file__).resolve().parents[1],
        app_key="travel",
        strict_ui_chassis=True,
        require_advisor=False,
        require_pwa=True,
        require_feedback=True,
        allow_manual_v=False,
        strict_auth_csrf=True,
        strict_sqlite_chassis=True,
        strict_advisor_chassis=False,
        strict_multipart_uploads=True,
        strict_runtime_security=True,
        strict_settings_contract=True,
    )
