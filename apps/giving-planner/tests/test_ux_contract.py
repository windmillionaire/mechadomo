from __future__ import annotations

import re
from pathlib import Path

from conftest import STATIC_DIR, make_settings, read_all_static_js


def test_dom_id_parity_between_html_and_app_js() -> None:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    js = read_all_static_js()

    html_ids = set(re.findall(r'\bid="([^"]+)"', html))
    js_ids = set(re.findall(r'\$\("([a-zA-Z0-9_-]+)"\)', js))

    missing = sorted(js_ids - html_ids)
    assert not missing, f"static JS references DOM IDs not found in index.html: {missing}"


def test_zero_native_popups_and_zero_manual_theme_toggles() -> None:
    files = [*sorted(STATIC_DIR.rglob("*.js")), STATIC_DIR / "index.html", STATIC_DIR / "styles.css"]
    for path in files:
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(STATIC_DIR)
        if path.suffix == ".js":
            assert not re.search(r"\b(?:window\.)?(?:confirm|prompt|alert)\s*\(", text), f"Native popup in {rel}"
        assert "data-theme" not in text, f"Manual data-theme found in {rel}"
        assert "theme-toggle" not in text, f"Manual theme toggle found in {rel}"


def test_zero_manual_cache_bust_versions_and_deleted_duplicates() -> None:
    assert not (STATIC_DIR / "markdown.js").exists()
    assert not (STATIC_DIR / "sw.js").exists()
    files = [*sorted(STATIC_DIR.rglob("*.js")), STATIC_DIR / "index.html", STATIC_DIR / "styles.css"]
    for path in files:
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(STATIC_DIR)
        assert "?v=" not in text, f"Manual ?v= cache-bust query found in {rel}"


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

    tabs_bar = re.search(r'<div class="tabs-bar"[^>]*>(.*?)</div>', html, re.S)
    assert tabs_bar is not None
    tab_labels = [
        re.sub(
            r"\s+",
            " ",
            re.sub(r"<[^>]+>", "", re.sub(r'<span[^>]*class="[^"]*tb-count[^"]*"[^>]*>.*?</span>\s*</span>', "", m, flags=re.S)),
        ).strip()
        for m in re.findall(r'<button[^>]+role="tab"[^>]*>(.*?)</button>', tabs_bar.group(1), re.S)
    ]
    assert tab_labels == ["Overview", "Organizations", "Grants", "Thesis"]


def test_close_button_svg_and_autofill_modal_contract() -> None:
    from toolbox_core.testing import audit_close_button_glyphs

    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    js = read_all_static_js()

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


def test_sw_precaches_all_split_static_modules_and_serves_200(tmp_path: Path) -> None:
    import json

    from fastapi.testclient import TestClient

    from app.main import create_giving_app

    app = create_giving_app(make_settings(tmp_path))
    static_url = app.state.static_url
    client = TestClient(app)

    sw_resp = client.get("/sw.js")
    assert sw_resp.status_code == 200
    sw_js = sw_resp.text

    expected_assets = sorted(
        static_url(p.relative_to(STATIC_DIR).as_posix())
        for p in STATIC_DIR.rglob("*")
        if p.is_file() and p.suffix in {".js", ".css"} and p.name not in {"sw.js", "sw-extra.js"}
    )
    assert len(expected_assets) >= 16, f"Expected split static JS/CSS modules, got {expected_assets}"
    for url in expected_assets:
        assert f'"{url}"' in sw_js, f"/sw.js missing precached static module: {url}"
        asset_resp = client.get(url)
        assert asset_resp.status_code == 200, f"Precached asset failed to serve 200: {url}"

    # Verify every URL listed in self.__TOOLBOX_SW__ (uiAssets + extraPrecache) returns HTTP 200
    sw_cfg_match = re.search(r"self\.__TOOLBOX_SW__\s*=\s*(\{[\s\S]*?\});", sw_js)
    assert sw_cfg_match is not None, "Missing self.__TOOLBOX_SW__ payload in /sw.js"
    sw_cfg = json.loads(sw_cfg_match.group(1))
    assert not any(u.endswith("/sw-extra.js") for u in sw_cfg.get("extraPrecache", []))
    precache_urls = [*sw_cfg.get("uiAssets", []), *sw_cfg.get("extraPrecache", [])]
    assert len(precache_urls) >= len(expected_assets)
    for url in precache_urls:
        resp = client.get(url)
        assert resp.status_code == 200, f"SW precache entry {url} returned {resp.status_code}"
