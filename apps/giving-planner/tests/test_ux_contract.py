from __future__ import annotations

import re
from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parents[1] / "app" / "static"


def test_dom_id_parity_between_html_and_app_js() -> None:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    html_ids = set(re.findall(r'\bid="([^"]+)"', html))
    js_ids = set(re.findall(r'\$\("([a-zA-Z0-9_-]+)"\)', js))
    js_ids |= set(re.findall(r'wirePopoverPositionFallback\("([^"]+)",\s*"([^"]+)"\)', js)[0] if False else set())
    for m in re.finditer(r'wirePopoverPositionFallback\("([^"]+)",\s*"([^"]+)"\)', js):
        js_ids.add(m.group(1))
        js_ids.add(m.group(2))

    missing = sorted(js_ids - html_ids)
    assert not missing, f"app.js references DOM IDs not found in index.html: {missing}"


def test_zero_native_popups_and_zero_manual_theme_toggles() -> None:
    for fname in ("app.js", "charts.js", "markdown.js", "index.html", "styles.css"):
        text = (STATIC_DIR / fname).read_text(encoding="utf-8")
        if fname.endswith(".js"):
            assert not re.search(r"\b(?:window\.)?(?:confirm|prompt|alert)\s*\(", text), f"Native popup in {fname}"
        assert "data-theme" not in text, f"Manual data-theme found in {fname}"
        assert "theme-toggle" not in text, f"Manual theme toggle found in {fname}"


def test_cache_bust_versions_consistent_across_html_js_and_sw() -> None:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    sw = (STATIC_DIR / "sw.js").read_text(encoding="utf-8")

    versions = set(re.findall(r"\?v=(\d+)", html + "\n" + js + "\n" + sw))
    assert len(versions) == 1, f"Inconsistent ?v= cache-bust versions: {versions}"


def test_google_signin_dark_mode_css_rule_present() -> None:
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    assert "#google-signin-slot iframe" in css
    assert "color-scheme: light;" in css


def test_canonical_topbar_suite_menu_shortcuts_dialog_and_robot_ai() -> None:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")

    for required in (
        'class="topbar no-print"',
        'class="btn-icon advisor-toggle-btn"',
        'class="robot-icon"',
        'id="suite-switcher-btn"',
        'id="suite-shortcuts-btn"',
        'id="suite-account-section"',
        'id="shortcuts-dialog"',
        'id="scope-filter-bar"',
        'class="btn btn-ai btn-sm"',
    ):
        assert required in html, f"Missing canonical markup: {required}"

    for removed in (
        'id="topbar-granted-pill"',
        'id="portfolio-pill"',
        'id="user-pill"',
        'id="logout-btn"',
        'id="shortcuts-btn"',
        'id="shortcuts-popover"',
        'id="suite-advisor-btn"',
        'suite-mobile-actions',
    ):
        assert removed not in html, f"Stale markup still present: {removed}"

    assert "position-area: block-end span-inline-start;" in css
    assert "var(--suite-pop-right, 12px)" in css
    assert ".advisor-toggle-btn[aria-expanded=\"true\"]" in css
    assert "overscroll-behavior: contain;" in css


def test_close_button_svg_and_autofill_modal_contract() -> None:
    from toolbox_core.testing import audit_close_button_glyphs

    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert audit_close_button_glyphs(STATIC_DIR) == []
    for dom_id in (
        'id="grant-mode-toggle"',
        'id="grant-autofill-file-chip"',
        'id="grant-autofill-banner"',
        'id="contrib-mode-toggle"',
        'id="contrib-autofill-file-chip"',
        'id="contrib-autofill-banner"',
        'id="org-mode-toggle"',
        'id="org-autofill-file-chip"',
        'id="org-autofill-banner"',
    ):
        assert dom_id in html, f"Missing autofill modal markup: {dom_id}"

    # Verify eager "New Organization" creation on + Add Org click is gone
    assert '"New Organization"' not in js
