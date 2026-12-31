"""Auth, allowlist isolation, shell/PWA, export, timezone, and CSRF tests."""

from __future__ import annotations

import json
from pathlib import Path

from conftest import FakeRunner, _login, make_settings, read_all_static_js
from fastapi.testclient import TestClient

from app.main import create_health_app


def test_healthz_and_pwa_shell(tmp_path: Path) -> None:
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    assert client.get("/healthz").json() == {"ok": True, "app": "health"}
    assert client.get("/manifest.json").status_code == 200
    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers.get("service-worker-allowed") == "/"
    assert client.get("/").status_code == 200


def test_per_user_isolation_and_live_allowlist(tmp_path: Path) -> None:
    allow_file = tmp_path / "allowlist.json"
    allow_file.write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["member@example.com"]}),
        encoding="utf-8",
    )
    app = create_health_app(make_settings(tmp_path, allowlist_path=allow_file), runner=FakeRunner())
    c_admin = TestClient(app)
    c_member = TestClient(app)

    _login(c_admin, "admin@example.com")
    _login(c_member, "member@example.com")

    created = c_admin.post("/api/entries", json={"entry_type": "meal", "title": "Admin French Dip"}).json()
    assert created["title"] == "Admin French Dip"

    # Member must not see or delete Admin's entry
    assert c_member.get("/api/entries").json()["entries"] == []
    assert c_member.delete(f"/api/entries/{created['id']}").status_code == 404

    # Remove member from live allowlist -> immediate 403
    allow_file.write_text(json.dumps({"admins": ["admin@example.com"], "members": []}), encoding="utf-8")
    assert c_member.get("/api/entries").status_code == 403


def test_suite_switcher_allowlist_and_auth_me(tmp_path: Path) -> None:
    from dataclasses import replace

    from app.config import derive_suite_app_url, get_suite_apps_for_user

    assert derive_suite_app_url("https://wake.example.com", "health") == "https://health.example.com"
    assert derive_suite_app_url("https://wake.example.com:8443/", "habits") == "https://habits.example.com:8443"
    assert derive_suite_app_url("", "health", base_domain="example.org") == "https://health.example.org"
    assert derive_suite_app_url("", "health") == "http://127.0.0.1:8120"
    assert derive_suite_app_url("https://wake.example.com", "BAD KEY!") == ""

    allow_dir = tmp_path / "allowlists"
    allow_dir.mkdir()
    (allow_dir / "health.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["member@example.com"]}),
        encoding="utf-8",
    )
    (allow_dir / "habits.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": []}),
        encoding="utf-8",
    )
    (allow_dir / "study.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["member@example.com"]}),
        encoding="utf-8",
    )
    (allow_dir / "travel.json").write_text(
        json.dumps({"admins": ["someone-else@example.com"], "members": []}),
        encoding="utf-8",
    )
    (allow_dir / ".hidden.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": []}),
        encoding="utf-8",
    )
    (allow_dir / "broken.json").write_text("{not valid json", encoding="utf-8")

    admin_suite = get_suite_apps_for_user(
        email="admin@example.com",
        allowlist_file=allow_dir / "health.json",
        wake_origin="https://wake.example.com",
        current_app_key="health",
    )
    assert [a["key"] for a in admin_suite["suite_apps"]] == ["study", "health", "habits"]
    assert admin_suite["is_admin"] is True
    assert admin_suite["wake_origin"] == "https://wake.example.com"
    assert next(a for a in admin_suite["suite_apps"] if a["key"] == "health")["current"] is True
    assert next(a for a in admin_suite["suite_apps"] if a["key"] == "habits")["current"] is False

    # Domain mode without Wake Hub (wake_origin="" + base_domain="example.com") still links sibling apps cleanly
    no_wake_suite = get_suite_apps_for_user(
        email="admin@example.com",
        allowlist_file=allow_dir / "health.json",
        wake_origin="",
        base_domain="example.com",
        current_app_key="health",
    )
    assert no_wake_suite["wake_origin"] == ""
    assert [a["url"] for a in no_wake_suite["suite_apps"]] == [
        "https://study.example.com",
        "https://health.example.com",
        "https://habits.example.com",
    ]

    member_suite = get_suite_apps_for_user(
        email="member@example.com",
        allowlist_file=allow_dir / "health.json",
        wake_origin="https://wake.example.com",
        current_app_key="health",
    )
    assert [a["key"] for a in member_suite["suite_apps"]] == ["study", "health"]
    assert member_suite["is_admin"] is False

    # HTTP /api/auth/me & /api/bootstrap: unauthenticated MUST return strict 401; authenticated MUST expose authorized suite
    app = create_health_app(make_settings(tmp_path, allowlist_path=allow_dir / "health.json"), runner=FakeRunner())
    anon_client = TestClient(app)
    for auth_path in ("/api/auth/me", "/api/bootstrap", "/api/me"):
        assert anon_client.get(auth_path).status_code == 401

    member_client = TestClient(app)
    _login(member_client, "member@example.com")
    mem_me = member_client.get("/api/auth/me").json()
    assert mem_me["authenticated"] is True
    assert [a["key"] for a in mem_me["suite"]["suite_apps"]] == ["study", "health"]
    assert mem_me["suite"]["is_admin"] is False
    assert mem_me["suite"]["wake_origin"] == "https://wake.example.com"

    # Domain + wake_mode="none" via /api/auth/me: empty wake_origin, valid domain URLs
    cfg_no_wake = replace(
        make_settings(tmp_path / "nowake", allowlist_path=allow_dir / "health.json"),
        wake_origin="",
        base_domain="example.org",
    )
    app_no_wake = create_health_app(cfg_no_wake, runner=FakeRunner())
    nw_client = TestClient(app_no_wake)
    _login(nw_client, "member@example.com")
    nw_me = nw_client.get("/api/auth/me").json()
    assert nw_me["suite"]["wake_origin"] == ""
    assert [a["url"] for a in nw_me["suite"]["suite_apps"]] == [
        "https://study.example.org",
        "https://health.example.org",
    ]


def test_export_json_and_csv_per_user_isolation(tmp_path: Path) -> None:
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    anon = TestClient(app)
    assert anon.get("/api/export").status_code == 401
    assert anon.get("/api/export?format=csv").status_code == 401

    c_admin = TestClient(app)
    c_member = TestClient(app)
    _login(c_admin, "admin@example.com")
    _login(c_member, "member@example.com")

    c_admin.post("/api/entries", json={"entry_type": "meal", "title": "Admin Salmon Bowl", "local_date": "2026-02-01"})
    c_admin.post("/api/vitals", json={"vital_type": "weight", "weight_lb": 181.2, "local_date": "2026-02-01"})
    c_admin.post("/api/meds", json={"name": "Admin Magnesium", "dose": "400 mg", "schedule_slot": "bedtime"})
    c_admin.post(
        "/api/labs",
        json={"test_date": "2026-02-01", "biomarker": "Admin ApoB", "value_num": 76, "value_text": "76", "unit": "mg/dL"},
    )
    c_member.post("/api/entries", json={"entry_type": "meal", "title": "Member Secret Meal", "local_date": "2026-02-01"})
    c_member.post("/api/vitals", json={"vital_type": "weight", "weight_lb": 140.0, "local_date": "2026-02-01"})

    # JSON export
    r_json = c_admin.get("/api/export?format=json")
    assert r_json.status_code == 200
    assert r_json.headers.get("cache-control") == "no-store"
    assert r_json.headers.get("x-content-type-options") == "nosniff"
    assert 'attachment; filename="health-export-' in (r_json.headers.get("content-disposition") or "")
    body = r_json.json()
    assert body["schema_version"] == 1
    assert body["app"] == "health"
    assert body["exported_at"].endswith("Z")
    assert body["user"]["email"] == "admin@example.com"
    assert [e["title"] for e in body["data"]["entries"]] == ["Admin Salmon Bowl"]
    assert [v["weight_lb"] for v in body["data"]["vitals"]] == [181.2]
    assert [m["name"] for m in body["data"]["meds"]] == ["Admin Magnesium"]
    assert [lb["biomarker"] for lb in body["data"]["labs"]] == ["Admin ApoB"]
    assert "Member Secret Meal" not in r_json.text

    # CSV export
    r_csv = c_admin.get("/api/export?format=csv")
    assert r_csv.status_code == 200
    assert "text/csv" in (r_csv.headers.get("content-type") or "")
    assert r_csv.headers.get("cache-control") == "no-store"
    assert 'attachment; filename="health-export-' in (r_csv.headers.get("content-disposition") or "")
    assert "record_kind,id,local_date,timestamp,type,title" in r_csv.text
    assert "Admin Salmon Bowl" in r_csv.text
    assert "181.2" in r_csv.text
    assert "Member Secret Meal" not in r_csv.text

    # Invalid format rejected
    assert c_admin.get("/api/export?format=xml").status_code == 400


def test_timezone_header_auto_and_pin_semantics(tmp_path: Path, monkeypatch) -> None:
    """At 01:30 UTC on Dec 25, America/Los_Angeles is still Dec 24 while Asia/Tokyo is Dec 25."""
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    import toolbox_core.tz as tz_mod

    fixed_utc = datetime(2026, 12, 25, 1, 30, 0, tzinfo=UTC)
    monkeypatch.setattr(
        tz_mod,
        "now_in_tz",
        lambda tz_name: fixed_utc.astimezone(ZoneInfo(tz_mod.validate_tz(tz_name) or "UTC")),
    )

    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    # New profile defaults to Auto ("") — not Chicago
    prof = client.get("/api/profile", headers={"X-Timezone": "America/Los_Angeles"}).json()
    assert prof["timezone"] == ""
    assert prof["effective_timezone"] == "America/Los_Angeles"

    # Log a meal on Thu Dec 24 and start a no_alcohol experiment on Dec 24
    client.post(
        "/api/entries",
        headers={"X-Timezone": "America/Los_Angeles"},
        json={"entry_type": "meal", "title": "Salmon bowl", "occurred_at": "2026-12-24T12:30"},
    )
    iv = client.post(
        "/api/interventions",
        headers={"X-Timezone": "America/Los_Angeles"},
        json={
            "title": "Alcohol-free nights",
            "rule_text": "No alcohol",
            "status": "testing",
            "auto_detect_rule": "no_alcohol",
        },
    ).json()
    assert iv["start_date"] == "2026-12-24"

    # Pacific client at 5:30 PM PST still sees Thu Dec 24 as Today ("on_track", NOT rolled to Dec 25!)
    dash_la = client.get("/api/dashboard?days=30", headers={"X-Timezone": "America/Los_Angeles"}).json()
    assert dash_la["today"] == "2026-12-24"
    assert dash_la["effective_timezone"] == "America/Los_Angeles"
    ev_la = next(i for i in dash_la["interventions"] if i["id"] == iv["id"])
    assert ev_la["today_status"] == "on_track"
    assert ev_la["recent_dots"][-1]["date"] == "2026-12-24"

    # Traveling to Tokyo (10:30 AM JST on Dec 25): dashboard follows device header automatically
    dash_tyo = client.get("/api/dashboard?days=30", headers={"X-Timezone": "Asia/Tokyo"}).json()
    assert dash_tyo["today"] == "2026-12-25"
    assert dash_tyo["effective_timezone"] == "Asia/Tokyo"
    ev_tyo = next(i for i in dash_tyo["interventions"] if i["id"] == iv["id"])
    assert ev_tyo["recent_dots"][-2]["date"] == "2026-12-24"
    assert ev_tyo["recent_dots"][-2]["status"] == "done"
    assert ev_tyo["recent_dots"][-1]["date"] == "2026-12-25"

    # Explicit pin overrides X-Timezone; invalid timezone rejected with 400
    bad = client.put("/api/profile", json={"timezone": "Mars/Olympus"})
    assert bad.status_code == 400
    pinned = client.put(
        "/api/profile",
        headers={"X-Timezone": "Asia/Tokyo"},
        json={"timezone": "America/Los_Angeles"},
    ).json()
    assert pinned["timezone"] == "America/Los_Angeles"
    assert pinned["effective_timezone"] == "America/Los_Angeles"
    dash_pinned = client.get("/api/dashboard?days=30", headers={"X-Timezone": "Asia/Tokyo"}).json()
    assert dash_pinned["today"] == "2026-12-24"

    # Clearing pin returns to Auto; cookie fallback works for export downloads
    client.put("/api/profile", json={"timezone": ""})
    exp = client.get("/api/export?format=json", cookies={"toolbox_tz": "America/Los_Angeles"})
    assert exp.status_code == 200
    assert "health-export-2026-12-24.json" in exp.headers.get("Content-Disposition", "")

    # Invalid X-Timezone header degrades safely without 500
    safe = client.get("/api/dashboard?days=30", headers={"X-Timezone": "../etc/passwd"})
    assert safe.status_code == 200
    assert safe.json()["effective_timezone"] == "UTC"


def test_origin_csrf_middleware_blocks_cross_origin_mutations(tmp_path: Path) -> None:
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    # Cross-origin mutating requests are rejected with 403
    bad_origin = client.post(
        "/api/entries",
        json={"entry_type": "meal", "title": "Evil Meal"},
        headers={"Origin": "https://evil.example"},
    )
    assert bad_origin.status_code == 403

    bad_null = client.post(
        "/api/entries",
        json={"entry_type": "meal", "title": "Null Origin Meal"},
        headers={"Origin": "null"},
    )
    assert bad_null.status_code == 403

    bad_referer = client.delete(
        "/api/entries/ent_missing",
        headers={"Referer": "https://evil.example/page"},
    )
    assert bad_referer.status_code == 403

    # Matching configured origin succeeds and includes standard security headers
    ok = client.post(
        "/api/entries",
        json={"entry_type": "meal", "title": "Allowed Meal"},
        headers={"Origin": "http://127.0.0.1:8120"},
    )
    assert ok.status_code == 200
    assert ok.headers.get("x-content-type-options") == "nosniff"
    assert ok.headers.get("referrer-policy") == "same-origin"


def test_android_web_share_target_manifest_sw_and_fallback(tmp_path: Path) -> None:
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)

    # 1. Manifest declares image-only Web Share Target (no text/url params so Android doesn't register text/plain)
    m_resp = client.get("/manifest.json")
    assert m_resp.status_code == 200
    assert m_resp.headers.get("cache-control") == "no-cache"
    manifest = m_resp.json()
    st = manifest.get("share_target")
    assert isinstance(st, dict)
    assert st["action"] == "/share-target"
    assert st["method"] == "POST"
    assert st["enctype"] == "multipart/form-data"
    params = st["params"]
    assert "title" not in params and "text" not in params and "url" not in params
    assert len(params["files"]) == 1
    file_spec = params["files"][0]
    assert file_spec["name"] == "images"
    assert "image/*" in file_spec["accept"]
    assert ".png" in file_spec["accept"]
    assert ".jpg" in file_spec["accept"]
    assert ".pdf" not in file_spec["accept"]
    assert "application/pdf" not in file_spec["accept"]

    # 2. Fallback /share-target routes redirect cleanly (303) instead of 405/404
    post_fb = client.post("/share-target", follow_redirects=False)
    assert post_fb.status_code == 303
    assert post_fb.headers["location"] == "/?share_error=sw_not_ready#tab=today"

    get_fb = client.get("/share-target", follow_redirects=False)
    assert get_fb.status_code == 303
    assert get_fb.headers["location"] == "/#tab=today"

    # 3. Service Worker intercepts POST /share-target, stamps share time, guards CSRF, and cleans cache on logout
    from toolbox_core.ui import UI_STATIC_DIR

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    sw_js = client.get("/sw.js").text
    sw_runtime = (UI_STATIC_DIR / "sw-runtime.js").read_text(encoding="utf-8")
    oq_js = (static_dir / "offline_queue.js").read_text(encoding="utf-8")
    app_js = read_all_static_js(static_dir)
    html = (static_dir / "index.html").read_text(encoding="utf-8")

    assert 'const SHARE_CACHE = "health-tracker-share-v1"' in sw_js
    assert "extraKeepCaches = [SHARE_CACHE]" in sw_js
    assert "cfg.extraKeepCaches" in sw_runtime
    assert "caches.delete(SHARE_CACHE)" in sw_js
    assert 'req.method === "POST" && url.pathname === "/share-target"' in sw_js
    assert "isCrossSiteShareAttempt" in sw_js
    assert 'request.mode !== "navigate"' in sw_js
    assert 'secFetchSite === "cross-site"' in sw_js
    assert "shared_at_ms" in sw_js and "local_date" in sw_js and "occurred_at" in sw_js

    # 4. Frontend share pickup stages shared images in Omni-Log (no auto-submit), preserves timestamp, and notes auth gate
    assert 'export const SHARE_CACHE_NAME = "health-tracker-share-v1"' in oq_js
    assert "export async function listPendingShares" in oq_js
    assert "export async function loadPendingShare" in oq_js
    assert "export async function deletePendingShare" in oq_js
    assert "export async function clearPendingShares" in oq_js
    assert "async function drainPendingShares" in app_js
    omni_js = (static_dir / "js" / "omni.js").read_text(encoding="utf-8")
    drain_src = omni_js[omni_js.index("export async function drainPendingShares") :]
    assert "addAttachedFiles(share.files)" in drain_src
    assert "submitOmniPayload(" not in drain_src
    assert 'id="auth-share-note"' in html
    assert 'drainPendingShares({ mode: "offline" })' in app_js
    assert 'drainPendingShares({ mode: "online" })' in app_js


def test_dev_bypass_blocked_on_proxied_requests_and_logout_cookie_flags(tmp_path: Path) -> None:
    from dataclasses import replace

    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)

    direct_pub = client.get("/api/public-config").json()
    assert direct_pub["dev_bypass_enabled"] is True
    assert direct_pub["dev_bypass_active"] is True

    for proxy_headers in (
        {"CF-Connecting-IP": "203.0.113.10"},
        {"X-Forwarded-For": "203.0.113.10"},
    ):
        pub = client.get("/api/public-config", headers=proxy_headers).json()
        assert pub["dev_bypass_enabled"] is False
        assert pub["dev_bypass_active"] is False

        resp = client.post(
            "/api/auth/dev-login",
            json={"email": "admin@example.com"},
            headers={"Origin": "http://127.0.0.1:8120", **proxy_headers},
        )
        assert resp.status_code == 403
        assert "disabled" in resp.json()["detail"].lower()
        assert "set-cookie" not in resp.headers

    # Logout emits HttpOnly and SameSite=lax (without Secure on HTTP)
    _login(client, "admin@example.com")
    logout_http = client.post("/api/auth/logout", headers={"Origin": "http://127.0.0.1:8120"})
    assert logout_http.status_code == 200
    cookie_http = (logout_http.headers.get("set-cookie") or "").lower()
    assert "health_tracker_session=" in cookie_http
    assert "httponly" in cookie_http
    assert "samesite=lax" in cookie_http
    assert "secure" not in cookie_http

    # On HTTPS (secure_cookies=True), logout also emits Secure
    https_cfg = replace(make_settings(tmp_path / "https"), origin="https://health.example.com")
    assert https_cfg.secure_cookies is True
    https_client = TestClient(create_health_app(https_cfg, runner=FakeRunner()))
    logout_https = https_client.post(
        "/api/auth/logout",
        headers={"Origin": "https://health.example.com"},
    )
    assert logout_https.status_code == 200
    cookie_https = (logout_https.headers.get("set-cookie") or "").lower()
    assert "health_tracker_session=" in cookie_https
    assert "httponly" in cookie_https
    assert "samesite=lax" in cookie_https
    assert "secure" in cookie_https


def test_openapi_lockdown_usage_budget_parity_and_upload_413(tmp_path: Path, monkeypatch) -> None:
    from dataclasses import replace

    import pytest
    from fastapi import HTTPException

    from app.routes.deps import check_usage_limits

    cfg = replace(
        make_settings(tmp_path),
        member_monthly_token_limit=100,
        app_monthly_token_limit=500,
    )
    app = create_health_app(cfg, runner=FakeRunner())
    client = TestClient(app)

    # OpenAPI & interactive docs disabled
    assert app.openapi_url is None and app.docs_url is None and app.redoc_url is None
    for doc_path in ("/openapi.json", "/docs", "/redoc"):
        assert client.get(doc_path).status_code == 404

    # Usage-budget parity: admin api_key bounded by app_monthly_*, not member_monthly_*;
    # member api_key bounded by member_monthly_*; admin subscription bypasses api_key limits.
    db = app.state.db
    admin = db.upsert_user(email="admin@example.com", name="Admin", picture="", role="admin")
    member = db.upsert_user(email="member@example.com", name="Member", picture="", role="member")

    db.record_usage(
        admin["id"], workflow="extract", model="m", auth_mode="api_key", usage={"input_tokens": 150, "output_tokens": 50}
    )
    db.record_usage(
        member["id"], workflow="extract", model="m", auth_mode="api_key", usage={"input_tokens": 150, "output_tokens": 50}
    )

    # Admin has 200 tokens (> member limit 100, < app limit 500) -> allowed!
    check_usage_limits(db, cfg, admin, "api_key")
    # Member has 200 tokens (>= member limit 100) -> blocked!
    with pytest.raises(HTTPException) as exc_mem:
        check_usage_limits(db, cfg, member, "api_key")
    assert exc_mem.value.status_code == 429

    # Push app total to 600 (>= app limit 500) -> admin api_key blocked, admin subscription still allowed!
    db.record_usage(
        admin["id"], workflow="extract", model="m", auth_mode="api_key", usage={"input_tokens": 150, "output_tokens": 50}
    )
    with pytest.raises(HTTPException) as exc_admin:
        check_usage_limits(db, cfg, admin, "api_key")
    assert exc_admin.value.status_code == 429
    check_usage_limits(db, cfg, admin, "subscription")

    # Capped streaming multipart upload rejects oversized file with HTTP 413
    _login(client, "admin@example.com")
    monkeypatch.setattr("app.routes.deps.MAX_UPLOAD_BYTES", 1024)
    resp_413 = client.post(
        "/api/omni-log",
        files={"file": ("huge.png", b"x" * 2048, "image/png")},
    )
    assert resp_413.status_code == 413
