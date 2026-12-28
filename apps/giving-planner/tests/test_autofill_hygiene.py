from __future__ import annotations

from pathlib import Path

from toolbox_core.testing import assert_ux_and_autofill_hygiene


def test_static_html_disables_autofill_on_non_auth_forms() -> None:
    app_dir = Path(__file__).resolve().parents[1]
    assert_ux_and_autofill_hygiene(app_dir, check_close_buttons=True)
