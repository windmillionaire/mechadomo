from __future__ import annotations

from pathlib import Path

from toolbox_core.testing import assert_toolbox_app_contract

APP_DIR = Path(__file__).resolve().parents[1]


def test_language_lab_full_19_point_toolbox_contract() -> None:
    assert_toolbox_app_contract(
        APP_DIR,
        app_key="language",
        strict_ui_chassis=True,
        require_advisor=True,
        require_pwa=True,
        require_feedback=True,
        allow_manual_v=False,
        strict_auth_csrf=True,
        strict_sqlite_chassis=True,
        strict_advisor_chassis=True,
        strict_multipart_uploads=True,
        strict_runtime_security=True,
        strict_settings_contract=True,
        ignored_ids={"reveal-card-btn", "yt-player-inner"},
    )
