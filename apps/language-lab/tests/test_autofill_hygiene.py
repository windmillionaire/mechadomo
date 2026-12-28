from __future__ import annotations

from pathlib import Path

from toolbox_core.testing import assert_ux_and_autofill_hygiene

APP_DIR = Path(__file__).resolve().parents[1]


def test_ux_and_autofill_hygiene() -> None:
    assert_ux_and_autofill_hygiene(
        APP_DIR,
        ignored_ids={"reveal-card-btn", "yt-player-inner"},
        check_close_buttons=True,
    )


def test_dark_mode_google_signin_and_no_manual_theme_toggle() -> None:
    static_dir = APP_DIR / "app" / "static"
    html_text = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    js = (static_dir / "app.js").read_text(encoding="utf-8")
    assert "color-scheme: light;" in css
    assert "background: transparent;" in css
    assert "#google-signin-slot iframe" in css
    assert 'darkSchemeMedia.matches ? "filled_black" : "outline"' in js
    assert 'darkSchemeMedia.addEventListener("change"' in js
    assert 'showAuthGate();\n    $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;\n    initGoogleSignIn();' in js
    assert "data-theme" not in js
    assert "data-theme" not in html_text
