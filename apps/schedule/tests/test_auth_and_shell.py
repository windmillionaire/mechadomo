"""Auth boundaries, public-config parity, shared UI chassis, hashed assets, and SW precache tests."""

from __future__ import annotations

import json
import re
from pathlib import Path

from conftest import authed_client, make_settings
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_schedule_app
from toolbox_core.config import BaseToolboxSettings
from toolbox_core.ui import get_ui_version_hash


def test_healthz_and_auth_boundary(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    assert isinstance(settings, BaseToolboxSettings)
    assert isinstance(settings, Settings)
    app = create_schedule_app(settings)
    client = TestClient(app, base_url="http://127.0.0.1:8180")

    hz = client.get("/healthz")
    assert hz.status_code == 200
    assert hz.json()["ok"] is True

    # Strict 401 on all canonical bootstrap/session routes when unauthenticated
    for path in ("/api/bootstrap", "/api/me"):
        resp = client.get(path)
        assert resp.status_code == 401
        assert "suite" not in resp.text

    # Public config parity and single deduplicated GET /api/public-config handler
    all_route_paths: list[str] = []
    for route in app.router.routes:
        if getattr(route, "path", None):
            all_route_paths.append(str(route.path))
        elif getattr(route, "original_router", None) is not None:
            all_route_paths.extend(
                str(sr.path) for sr in route.original_router.routes if getattr(sr, "path", None)
            )
    assert all_route_paths.count("/api/public-config") == 1

    pub = client.get("/api/public-config")
    assert pub.status_code == 200
    pub_json = pub.json()
    assert pub_json["app_key"] == "schedule"
    assert pub_json["app_name"] == "Schedule"
    for field in (
        "app_key",
        "app_name",
        "tagline",
        "google_oauth_client_id",
        "google_client_id",
        "dev_bypass_active",
        "sentry_dsn",
        "sentry_environment",
        "sentry_release",
    ):
        assert field in pub_json, f"Missing {field} in /api/public-config"
    assert "suite" not in pub_json
    assert "user" not in pub_json

    assert client.get("/api/board").status_code == 401
    for doc_path in ("/openapi.json", "/docs", "/redoc"):
        assert client.get(doc_path).status_code == 404

    # CSRF origin mismatch rejected
    bad_csrf = client.post("/api/auth/dev", headers={"Origin": "https://evil.example"})
    assert bad_csrf.status_code == 403

    # Proxied dev-login blocked on canonical /api/auth/dev (legacy /api/auth/dev-login removed)
    assert client.post("/api/auth/dev", headers={"CF-Connecting-IP": "203.0.113.10"}).status_code == 403
    assert client.post("/api/auth/dev", headers={"X-Forwarded-For": "203.0.113.10"}).status_code == 403
    assert client.post("/api/auth/dev-login", headers={"Origin": "http://127.0.0.1:8180"}).status_code == 404

    # Canonical /api/auth/dev works locally
    assert client.post("/api/auth/dev", headers={"Origin": "http://127.0.0.1:8180"}).status_code == 200

    # Oversized multipart upload returns 413 cleanly
    oversized = client.post(
        "/api/tasks/extract",
        headers={
            "Origin": "http://127.0.0.1:8180",
            "Content-Type": "multipart/form-data; boundary=----tbcap",
            "Content-Length": str(100 * 1024 * 1024),
        },
        content=b"",
    )
    assert oversized.status_code == 413


def test_shared_ui_chassis_hashed_assets_sw_and_bootstrap(tmp_path: Path) -> None:
    client = authed_client(tmp_path)

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert "no-store" in (index_resp.headers.get("cache-control") or "")
    html_text = index_resp.text
    ui_hash = get_ui_version_hash()

    assert "?v=" not in html_text
    assert f"/_toolbox/ui/v/{ui_hash}/tokens.css" in html_text
    assert f"/_toolbox/ui/v/{ui_hash}/advisor.css" in html_text
    assert '<script type="importmap">' in html_text
    assert "#1d4ed8" in html_text
    assert "#8ab4ff" in html_text

    css_match = re.search(r'href="(/static/v/[0-9a-f]{12}/styles\.css)"', html_text)
    js_match = re.search(r'src="(/static/v/[0-9a-f]{12}/app\.js)"', html_text)
    assert css_match is not None
    assert js_match is not None

    css_resp = client.get(css_match.group(1))
    assert css_resp.status_code == 200
    assert "immutable" in (css_resp.headers.get("cache-control") or "")
    etag = css_resp.headers.get("etag")
    assert etag
    assert client.get(css_match.group(1), headers={"If-None-Match": etag}).status_code == 304

    ui_js = client.get(f"/_toolbox/ui/v/{ui_hash}/ui.js")
    assert ui_js.status_code == 200
    assert "immutable" in (ui_js.headers.get("cache-control") or "")

    sw_resp = client.get("/sw.js")
    assert sw_resp.status_code == 200
    assert sw_resp.headers.get("service-worker-allowed") == "/"
    assert "sw-runtime.js" in sw_resp.text
    assert "schedule-shell-" in sw_resp.text
    assert "schedule-data-v1" in sw_resp.text
    assert '"/api/board"' in sw_resp.text
    assert '"/api/rhythm"' in sw_resp.text
    assert '"/api/profile"' not in sw_resp.text
    assert '"/api/presets"' not in sw_resp.text

    # Every precached URL (uiAssets + extraPrecache, including all split ES modules) must serve HTTP 200
    sw_cfg_match = re.search(r"self\.__TOOLBOX_SW__\s*=\s*(\{[\s\S]*?\});", sw_resp.text)
    assert sw_cfg_match is not None
    sw_cfg = json.loads(sw_cfg_match.group(1))
    precache_urls = list(sw_cfg["uiAssets"]) + list(sw_cfg["extraPrecache"])
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    js_rel_paths = sorted(p.relative_to(static_dir).as_posix() for p in static_dir.rglob("*.js"))
    for rel in js_rel_paths:
        assert any(url.endswith(f"/{rel}") for url in sw_cfg["extraPrecache"]), (
            f"Missing {rel} in /sw.js extraPrecache"
        )
    for url in precache_urls:
        asset_resp = client.get(url)
        assert asset_resp.status_code == 200, f"Precached URL failed: {url} -> {asset_resp.status_code}"

    boot = client.get("/api/bootstrap")
    assert boot.status_code == 200
    assert "no-store" in (boot.headers.get("cache-control") or "")
    bjson = boot.json()
    assert bjson["authenticated"] is True
    assert bjson["ui_version"] == ui_hash
    assert "suite" in bjson
    assert "profile" in bjson
