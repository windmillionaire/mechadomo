from __future__ import annotations

import re
from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parents[1] / "app" / "static"


def test_dom_id_parity_between_html_and_app_js() -> None:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")

    html_ids = set(re.findall(r'\bid="([^"]+)"', html))
    js_ids = set(re.findall(r'\$\("([a-zA-Z0-9_-]+)"\)', js))

    missing = sorted(js_ids - html_ids)
    assert not missing, f"app.js references DOM IDs not found in index.html: {missing}"


def test_zero_native_popups_and_zero_manual_theme_toggles() -> None:
    for fname in ("app.js", "charts.js", "index.html", "styles.css"):
        text = (STATIC_DIR / fname).read_text(encoding="utf-8")
        if fname.endswith(".js"):
            assert not re.search(r"\b(?:window\.)?(?:confirm|prompt|alert)\s*\(", text), f"Native popup in {fname}"
        assert "data-theme" not in text, f"Manual data-theme found in {fname}"
        assert "theme-toggle" not in text, f"Manual theme toggle found in {fname}"


def test_zero_manual_cache_bust_versions_and_deleted_duplicates() -> None:
    assert not (STATIC_DIR / "markdown.js").exists()
    assert not (STATIC_DIR / "sw.js").exists()
    for fname in ("index.html", "app.js", "charts.js", "styles.css"):
        text = (STATIC_DIR / fname).read_text(encoding="utf-8")
        assert "?v=" not in text, f"Manual ?v= cache-bust query found in {fname}"


def test_canonical_makita_chassis_topbar_suite_menu_and_layer_app() -> None:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")

    for required in (
        "<!-- TOOLBOX_UI_HEAD -->",
        'class="topbar no-print"',
        'class="btn-icon advisor-toggle-btn"',
        '<tb-icon name="robot"',
        '<tb-suite-menu id="suite-menu"></tb-suite-menu>',
        '<tb-toast-host id="toast-host"></tb-toast-host>',
        'id="shortcuts-dialog"',
        'id="scope-filter-bar"',
        'class="btn btn-ai btn-sm"',
        'class="tb-count tab-badge',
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
        'id="confirm-dialog"',
        'id="toast-region"',
        "suite-mobile-actions",
    ):
        assert removed not in html, f"Stale markup still present: {removed}"

    assert "@layer app {" in css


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
