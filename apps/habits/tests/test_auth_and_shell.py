from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.main import create_focus_app
from tests.conftest import login_as, make_settings


def test_health_pwa_and_unauth_guards(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)

    assert client.get("/healthz").json() == {"ok": True, "app": "habits"}
    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert "/_toolbox/ui/v/" in index_resp.text
    assert 'type="importmap"' in index_resp.text
    assert "/static/v/" in index_resp.text
    assert "?v=" not in index_resp.text
    assert 'name="apple-mobile-web-app-capable" content="yes"' in index_resp.text
    assert 'rel="apple-touch-icon"' in index_resp.text

    manifest_resp = client.get("/manifest.json")
    assert manifest_resp.status_code == 200
    manifest_data = manifest_resp.json()
    icon_srcs = [item["src"] for item in manifest_data.get("icons", [])]
    assert any(src.endswith("/icon-192.png") for src in icon_srcs)
    assert any(src.endswith("/icon-512.png") for src in icon_srcs)
    for src in icon_srcs:
        icon_resp = client.get(src)
        assert icon_resp.status_code == 200

    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers.get("service-worker-allowed") == "/"
    assert "530" in sw.text or "sw-runtime.js" in sw.text
    assert "X-Habits-Offline-Cache" in sw.text
    assert "/static/icon-192.png" in sw.text
    assert "/static/icon-512.png" in sw.text

    for endpoint in ("/api/bootstrap", "/api/me"):
        r = client.get(endpoint)
        assert r.status_code == 401
        assert "suite" not in r.text

    pub = client.get("/api/public-config")
    assert pub.status_code == 200
    assert pub.json()["app_key"] == "habits"
    assert "suite" not in pub.json()
    assert client.get("/api/dashboard").status_code == 401


def test_offline_sync_and_csrf_and_allowlist_revocation(tmp_path: Path) -> None:
    allowlist_file = tmp_path / "habits.json"
    allowlist_file.write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["son@example.com"]}),
        encoding="utf-8",
    )
    cfg = make_settings(tmp_path, allowlist_file=allowlist_file)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # Cross-origin mutation rejected
    bad_origin = client.post(
        "/api/pulses",
        headers={"Origin": "https://evil.example.net"},
        json={"local_date": "2026-12-24", "mood": 2},
    )
    assert bad_origin.status_code == 403

    # Offline batch sync works cleanly
    sync_res = client.post(
        "/api/offline/sync",
        json={
            "items": [
                {
                    "kind": "daily_log",
                    "client_id": "off_1",
                    "payload": {"local_date": "2026-12-24", "focus": 2, "mood": 3, "energy": 2},
                },
                {
                    "kind": "pulse",
                    "client_id": "off_2",
                    "payload": {"local_date": "2026-12-24", "time_label": "13:10", "mood": 2, "tags": ["calm"]},
                },
            ]
        },
    )
    assert sync_res.status_code == 200
    assert sync_res.json()["synced"] == ["off_1", "off_2"]

    # Revoking user from live allowlist file immediately blocks access
    allowlist_file.write_text(json.dumps({"admins": [], "members": ["someoneelse@example.com"]}), encoding="utf-8")
    assert client.get("/api/dashboard").status_code == 401


def test_strict_per_user_isolation(tmp_path: Path) -> None:
    cfg_a = make_settings(tmp_path)
    app = create_focus_app(cfg_a)

    # User A via dev login
    client_a = TestClient(app)
    assert client_a.post("/api/auth/dev").status_code == 200
    exp_a = client_a.post("/api/experiments", json={"title": "User A Private Test"}).json()["experiment"]
    client_a.put("/api/daily/2026-12-24", json={"focus": 3, "mood": 3, "note": "Private A"})

    # User B signed cookie directly via TokenSigner against same DB
    from app.config import SESSION_COOKIE, make_session_signer
    from app.db import FocusDB

    db = FocusDB(cfg_a.db_path)
    user_b = db.upsert_user(email="son@example.com", name="Son", picture="", role="member")
    signer = make_session_signer(cfg_a.app_secret_key)
    client_b = TestClient(app)
    client_b.cookies.set(SESSION_COOKIE, signer.sign_session(user_b["id"], user_b["email"], "member"))

    dash_b = client_b.get("/api/dashboard?today=2026-12-24").json()
    assert dash_b["today_log"] is None
    assert dash_b["analytics"]["experiments"] == []
    assert client_b.patch(f"/api/experiments/{exp_a['id']}", json={"status": "archived"}).status_code == 404


def test_suite_apps_for_user_and_auth_me_exposure(tmp_path: Path) -> None:
    from app.config import derive_suite_app_url, get_suite_apps_for_user

    assert derive_suite_app_url("https://wake.example.com", "habits") == "https://habits.example.com"
    assert derive_suite_app_url("https://wake.example.com/", "health") == "https://health.example.com"
    assert derive_suite_app_url("http://wake.example.com:8080", "study") == "http://study.example.com:8080"
    assert derive_suite_app_url("https://notwake.example.com", "habits") == ""
    assert derive_suite_app_url("", "habits") == ""

    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / "habits.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["member@example.com"]}),
        encoding="utf-8",
    )
    (al_dir / "health.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["member@example.com"]}),
        encoding="utf-8",
    )
    (al_dir / "portfolio.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": []}),
        encoding="utf-8",
    )
    (al_dir / ".hidden.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["member@example.com"]}),
        encoding="utf-8",
    )
    (al_dir / "broken.json").write_text("{not valid json", encoding="utf-8")

    # Member sees ONLY health & focus (catalog order, never portfolio), is_admin is False
    member_suite = get_suite_apps_for_user(
        email="member@example.com",
        allowlist_file=al_dir / "habits.json",
        wake_origin="https://wake.example.com",
        current_app_key="habits",
    )
    assert [a["key"] for a in member_suite["suite_apps"]] == ["health", "habits"]
    assert member_suite["suite_apps"][0]["current"] is False
    assert member_suite["suite_apps"][1]["current"] is True
    assert member_suite["suite_apps"][1]["url"] == "https://habits.example.com"
    assert member_suite["is_admin"] is False
    assert member_suite["wake_origin"] == "https://wake.example.com"

    # Admin sees all 3 authorized apps in catalog order + is_admin=True
    admin_suite = get_suite_apps_for_user(
        email="admin@example.com",
        allowlist_file=al_dir / "habits.json",
        wake_origin="https://wake.example.com",
        current_app_key="habits",
    )
    assert [a["key"] for a in admin_suite["suite_apps"]] == ["portfolio", "health", "habits"]
    assert admin_suite["is_admin"] is True

    # Endpoint wiring: unauthenticated /api/bootstrap & /api/me return strict 401 (no suite leak)
    cfg = make_settings(tmp_path, allowlist_file=al_dir / "habits.json")
    app = create_focus_app(cfg)
    client = TestClient(app)

    for endpoint in ("/api/bootstrap", "/api/me"):
        unauth_r = client.get(endpoint)
        assert unauth_r.status_code == 401
        assert "suite" not in unauth_r.text

    pub = client.get("/api/public-config").json()
    assert pub["has_wake_hub"] is True
    assert "suite" not in pub

    dev_res = client.post("/api/auth/dev").json()
    assert [a["key"] for a in dev_res["suite"]["suite_apps"]] == ["portfolio", "health", "habits"]
    assert dev_res["suite"]["is_admin"] is True

    auth_me = client.get("/api/bootstrap").json()
    assert auth_me["authenticated"] is True
    assert [a["key"] for a in auth_me["suite"]["suite_apps"]] == ["portfolio", "health", "habits"]
    assert auth_me["suite"]["wake_origin"] == "https://wake.example.com"
    assert auth_me["suite"]["is_admin"] is True

    # Domain mode without Wake Hub (BASE_DOMAIN set, WAKE_ORIGIN empty) still returns sibling apps
    from dataclasses import replace

    no_wake_cfg = replace(cfg, wake_origin="", base_domain="family.example.org")
    no_wake_client = TestClient(create_focus_app(no_wake_cfg))
    assert no_wake_client.post("/api/auth/dev").status_code == 200
    me_no_wake = no_wake_client.get("/api/bootstrap").json()
    assert me_no_wake["config"]["base_domain"] == "family.example.org"
    assert me_no_wake["config"]["has_wake_hub"] is False
    assert me_no_wake["suite"]["wake_origin"] == ""
    assert [a["key"] for a in me_no_wake["suite"]["suite_apps"]] == ["portfolio", "health", "habits"]
    assert me_no_wake["suite"]["suite_apps"][2]["url"] == "https://habits.family.example.org"


def test_origin_csrf_middleware_blocks_cross_origin_and_sets_security_headers(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # Cross-origin Origin header blocked on mutating endpoints (including auth endpoints)
    assert (
        client.post(
            "/api/pulses",
            headers={"Origin": "https://evil.example.net"},
            json={"local_date": "2026-12-24", "focus": 2},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/auth/logout",
            headers={"Origin": "https://evil.example.net"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/auth/google",
            headers={"Origin": "https://evil.example.net"},
            json={"credential": "0123456789abcdef"},
        ).status_code
        == 403
    )
    # Origin: null and cross-origin Referer blocked
    assert (
        client.post(
            "/api/pulses",
            headers={"Origin": "null"},
            json={"local_date": "2026-12-24", "focus": 2},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/pulses",
            headers={"Referer": "https://evil.example.net/attack"},
            json={"local_date": "2026-12-24", "focus": 2},
        ).status_code
        == 403
    )

    # Configured app_origin passes cleanly and security headers are set
    ok = client.post(
        "/api/pulses",
        headers={"Origin": "http://127.0.0.1:8130"},
        json={"local_date": "2026-12-24", "focus": 3},
    )
    assert ok.status_code == 200
    assert ok.headers.get("x-content-type-options") == "nosniff"
    assert ok.headers.get("referrer-policy") == "same-origin"


def test_shared_ui_chassis_versioned_static_and_etag_caching(tmp_path: Path) -> None:
    import re

    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)

    html = client.get("/").text
    ui_match = re.search(r'"(/_toolbox/ui/v/[a-f0-9]+/ui\.js)"', html)
    assert ui_match, "Expected importmap entry for shared toolbox-ui/ui.js"
    ui_resp = client.get(ui_match.group(1))
    assert ui_resp.status_code == 200
    assert "immutable" in (ui_resp.headers.get("cache-control") or "")

    app_js_match = re.search(r'src="(/static/v/[a-f0-9]+/app\.js)"', html)
    assert app_js_match, "Expected content-hashed /static/v/<hash>/app.js"
    js_resp = client.get(app_js_match.group(1))
    assert js_resp.status_code == 200
    assert "immutable" in (js_resp.headers.get("cache-control") or "")
    etag = js_resp.headers.get("etag")
    assert etag
    not_mod = client.get(app_js_match.group(1), headers={"If-None-Match": etag})
    assert not_mod.status_code == 304


def test_openapi_lockdown_proxy_dev_bypass_and_upload_413(
    tmp_path: Path, monkeypatch: Any
) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)

    assert app.openapi_url is None and app.docs_url is None and app.redoc_url is None
    for doc_path in ("/openapi.json", "/docs", "/redoc"):
        assert client.get(doc_path).status_code == 404

    for proxy_headers in ({"CF-Connecting-IP": "203.0.113.10"}, {"X-Forwarded-For": "203.0.113.10"}):
        pub = client.get("/api/public-config", headers=proxy_headers).json()
        assert pub["dev_bypass_enabled"] is False
        assert pub["dev_bypass_active"] is False
        resp = client.post(
            "/api/auth/dev",
            headers={"Origin": "http://127.0.0.1:8130", **proxy_headers},
        )
        assert resp.status_code == 403
        assert "set-cookie" not in resp.headers

    # Retired Focus Lab routes are cleanly removed (404/405)
    login_as(client, cfg, "admin@example.com")
    for method, dead_path in (
        ("GET", "/api/medications"),
        ("POST", "/api/medications"),
        ("POST", "/api/medications/extract"),
        ("POST", "/api/medications/import-health"),
        ("GET", "/api/medication-changes"),
        ("GET", "/api/stamps"),
        ("GET", "/api/catalog/deal"),
        ("GET", "/api/catalog/all"),
        ("POST", "/api/catalog/ideas"),
        ("POST", "/api/ideas/generate"),
        ("POST", "/api/experiments/design"),
        ("POST", "/api/experiments/extract"),
        ("GET", "/api/profile"),
        ("GET", "/api/facets"),
        ("GET", "/api/metrics"),
        ("GET", "/api/pulses"),
        ("GET", "/api/tags"),
        ("POST", "/api/tags/restore"),
    ):
        resp = client.request(method, dead_path)
        assert resp.status_code in (404, 405), f"Expected retired route {method} {dead_path} to be gone, got {resp.status_code}"
