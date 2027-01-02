"""Shell, UX contract, static asset versioning, service worker, and auth boundary tests for Picks."""

from __future__ import annotations

import json
import re
from pathlib import Path

from conftest import APP_DIR, make_settings
from fastapi.testclient import TestClient
from toolbox_core.testing import assert_toolbox_app_contract
from toolbox_core.ui import get_ui_version_hash

from app.main import create_app, get_app_static_hash


def test_ux_and_autofill_hygiene() -> None:
    assert_toolbox_app_contract(
        APP_DIR,
        app_key="picks",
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
    )
    static_dir = APP_DIR / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    js_files = sorted(static_dir.rglob("*.js"))
    assert len(js_files) >= 5, "Expected split frontend ES modules under app/static/js/"
    js = "\n".join(p.read_text(encoding="utf-8") for p in js_files)
    combined = (html + "\n" + js).lower()
    for banned in ("rabbit hole", "rabbit-hole", "gemini-helium"):
        assert banned not in combined
    for glyph in ("←", "→", "↑", "↓", "↗", "‹", "›", "&larr;", "&rarr;", "&darr;", "&rsaquo;", "\\u2197", "\\u203a"):
        assert glyph not in html.lower() and glyph not in js.lower(), f"Found unaligned Unicode arrow {glyph!r}"
    # PICKS-1 & PICKS-2 structural checks: 2-tab app, External Sync dialog, no duplicate Draw 3 genre bar
    assert 'id="panel-taste"' not in html
    assert 'data-tab="taste"' not in html
    assert 'id="draw-genre-chips"' not in html
    assert 'id="sync-dialog"' in html
    assert 'class="modal-dialog tb-dialog"' in html
    # Playtest hardening checks (X1, X5, X6, X9, 14.79)
    assert 'id="tabs-bar"' in html
    assert 'id="mobile-bottom-nav"' in html
    assert 'class="tb-bnav-label"' in html
    assert 'id="mobile-want-badge"' in html
    assert 'id="csv-dropzone"' in html
    assert '<span>+ New</span>' in html
    assert 'class="advisor-prompts tb-chip-bar"' not in html
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    assert "#tabs-bar .tab-btn[data-tab]" in app_js
    assert "if (!btn.dataset.tab) return" in app_js
    advisor_js = (static_dir / "js" / "advisor.js").read_text(encoding="utf-8")
    assert "hideThreadBarWhenSingle: false" in advisor_js
    library_js = (static_dir / "js" / "views" / "library.js").read_text(encoding="utf-8")
    assert 'icon: "archive"' not in library_js
    assert "Draw 3 or Up Next" not in library_js


def test_healthz_public_config_and_me_auth_boundary(tmp_path: Path) -> None:
    app = create_app(settings=make_settings(tmp_path))
    client = TestClient(app)

    hz = client.get("/healthz")
    assert hz.status_code == 200
    assert hz.json() == {"ok": True, "app": "picks"}

    pub = client.get("/api/public-config")
    assert pub.status_code == 200
    pub_json = pub.json()
    assert set(pub_json.keys()) >= {
        "app_key",
        "app_name",
        "tagline",
        "google_oauth_client_id",
        "dev_bypass_active",
    }
    assert pub_json["app_key"] == "picks"
    assert pub_json["app_name"] == "Picks"
    assert pub_json["tagline"] == "Test workspace"
    assert pub_json["google_oauth_client_id"] == "test-client.apps.googleusercontent.com"
    assert pub_json["dev_bypass_active"] is False

    assert client.get("/api/me").status_code == 401
    for doc_path in ("/openapi.json", "/docs", "/redoc"):
        assert client.get(doc_path).status_code == 404

    # Oversized multipart upload returns 413 cleanly without buffering entire payload
    authed = TestClient(create_app(settings=make_settings(tmp_path / "cap", dev_bypass_email="admin@example.com")))
    oversized = authed.post(
        "/api/library/quick-add",
        headers={
            "Content-Type": "multipart/form-data; boundary=----tbcap",
            "Content-Length": str(100 * 1024 * 1024),
        },
        content=b"",
    )
    assert oversized.status_code == 413


def test_shared_ui_chassis_and_immutable_static_assets(tmp_path: Path) -> None:
    app = create_app(settings=make_settings(tmp_path))
    client = TestClient(app)

    ui_hash = get_ui_version_hash()
    app_hash = get_app_static_hash()

    idx = client.get("/")
    assert idx.status_code == 200
    assert idx.headers.get("cache-control") == "no-store"
    csp = idx.headers.get("Content-Security-Policy") or ""
    assert "img-src 'self' data: blob: https:;" in csp
    assert "object-src 'none'" in csp
    html_text = idx.text
    assert f'href="/static/v/{app_hash}/icon.svg"' in html_text
    assert '<link rel="modulepreload"' in html_text
    assert f'content="/_toolbox/ui/v/{ui_hash}"' in html_text
    assert f"/_toolbox/ui/v/{ui_hash}/tokens.css" in html_text
    assert f"/_toolbox/ui/v/{ui_hash}/advisor.css" in html_text
    assert f"/_toolbox/ui/v/{ui_hash}/ui.js" in html_text
    assert "#7a4424" in html_text and "#e8a57d" in html_text
    assert f"/static/v/{app_hash}/styles.css" in html_text
    assert f"/static/v/{app_hash}/app.js" in html_text
    assert "?v=" not in html_text

    # Shared battery assets serve immutably under /_toolbox/ui/v/<ui_hash>/
    for fname in ("tokens.css", "components.css", "advisor.css", "icons.svg", "ui.js", "sw-runtime.js"):
        r = client.get(f"/_toolbox/ui/v/{ui_hash}/{fname}")
        assert r.status_code == 200, f"Missing shared UI asset {fname}"
        assert "immutable" in (r.headers.get("cache-control") or "")

    # Versioned app assets (including all split ES modules) serve immutably under /static/v/<app_hash>/
    static_dir = APP_DIR / "app" / "static"
    for asset in sorted(list(static_dir.rglob("*.js")) + list(static_dir.rglob("*.css"))):
        rel = asset.relative_to(static_dir).as_posix()
        r = client.get(f"/static/v/{app_hash}/{rel}")
        assert r.status_code == 200, f"Missing versioned static asset {rel}"
        assert "immutable" in (r.headers.get("cache-control") or "")


def test_sw_wake_portal_530_resilience(tmp_path: Path) -> None:
    app = create_app(settings=make_settings(tmp_path))
    client = TestClient(app)

    ui_hash = get_ui_version_hash()
    app_hash = get_app_static_hash()
    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert "no-store" in (sw.headers.get("cache-control") or "")
    assert "SHELL_CACHE" in sw.text
    assert f"/_toolbox/ui/v/{ui_hash}/sw-runtime.js" in sw.text
    assert f"/static/v/{app_hash}/app.js" in sw.text
    assert "self.toolboxSw.init" in sw.text

    # Every split JS/CSS asset is auto-precached in /sw.js and serves HTTP 200
    m = re.search(r"self\.__TOOLBOX_SW__\s*=\s*(\{[\s\S]*?\});", sw.text)
    assert m is not None
    sw_cfg = json.loads(m.group(1))
    extra_precache = sw_cfg["extraPrecache"]
    static_dir = APP_DIR / "app" / "static"
    for asset in sorted(list(static_dir.rglob("*.js")) + list(static_dir.rglob("*.css"))):
        rel = asset.relative_to(static_dir).as_posix()
        expected_url = f"/static/v/{app_hash}/{rel}"
        assert expected_url in extra_precache, f"{expected_url} missing from /sw.js extraPrecache"
        resp = client.get(expected_url)
        assert resp.status_code == 200

    rt = client.get(f"/_toolbox/ui/v/{ui_hash}/sw-runtime.js")
    assert rt.status_code == 200
    assert "530" in rt.text
    assert "opaqueredirect" in rt.text
    assert "/_toolbox/push/" in rt.text
    assert 'startsWith("/_toolbox/")' not in rt.text


def test_bootstrap_strict_401_and_authenticated_payload(tmp_path: Path) -> None:
    anon_client = TestClient(create_app(settings=make_settings(tmp_path / "anon")))
    for path in ("/api/bootstrap", "/api/me"):
        resp = anon_client.get(path)
        assert resp.status_code == 401
        assert "suite" not in resp.text

    authed_client = TestClient(
        create_app(settings=make_settings(tmp_path / "auth", dev_bypass_email="admin@example.com"))
    )
    for path in ("/api/bootstrap", "/api/me"):
        resp = authed_client.get(path)
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "no-store"
        body = resp.json()
        assert body["authenticated"] is True
        assert body["user"]["email"] == "admin@example.com"
        assert body["user"]["is_admin"] is True
        assert body["app"]["key"] == "picks"
        assert "suite_apps" in body["suite"]
        assert body["ui_version"] == get_ui_version_hash()
        assert "sync" in body
        assert "suite_prefs" in body
        assert body["suite_prefs"]["timezone_mode"] == "auto"
