"""Auth, allowlist reloading, participant access, shell/PWA routes, and security tests."""

from __future__ import annotations

import dataclasses
import json
import os
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import derive_suite_app_url, get_suite_apps_for_user
from app.main import create_travel_app


def test_healthz_and_pwa_routes_and_runtime_guards(make_settings, fake_runner) -> None:
    cfg = make_settings()
    app = create_travel_app(cfg, runner=fake_runner)
    client = TestClient(app)

    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "app": "travel"}
    assert r.headers.get("access-control-allow-origin") == "https://wake.example.com"
    assert r.headers.get("x-frame-options") == "DENY"
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert r.headers.get("referrer-policy") == "strict-origin-when-cross-origin"

    for doc_path in ("/openapi.json", "/docs", "/redoc"):
        assert client.get(doc_path).status_code == 404

    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers.get("service-worker-allowed") == "/"
    assert '"/static/icon.svg"' in sw.text
    for split_mod in ("js/state.js", "js/layout.js", "js/chat.js", "js/workspace.js", "js/board_actions.js"):
        assert split_mod in sw.text, f"/sw.js should auto-precache {split_mod}"
    sw_js_urls = re.findall(r"/static/v/[0-9a-f]+/js/[a-zA-Z0-9._-]+\.js", sw.text)
    assert len(sw_js_urls) >= 12, f"Expected all split JS modules precached in /sw.js, got {sw_js_urls}"
    for js_url in sw_js_urls[:3]:
        mod_resp = client.get(js_url)
        assert mod_resp.status_code == 200
        assert "immutable" in mod_resp.headers.get("cache-control", "")

    # Root shell enforces Leaflet/OSM CSP, strips Sentry when DSN unset, and excludes plan.js from modulepreload
    idx_resp = client.get("/")
    assert idx_resp.status_code == 200
    assert "browser.sentry-cdn.com" not in idx_resp.text
    assert "/plan.js" not in idx_resp.text
    idx_csp = idx_resp.headers.get("Content-Security-Policy") or ""
    assert "https://cdn.jsdelivr.net" in idx_csp
    assert "https://*.tile.openstreetmap.org" in idx_csp
    assert "browser.sentry-cdn.com" not in idx_csp
    assert "worker-src 'self';" in idx_csp
    assert "'sha256-" in idx_csp

    # With Sentry DSN configured, Sentry tag is deferred and CSP allows CDN + parsed DSN origin + blob worker
    sentry_cfg = dataclasses.replace(cfg, sentry_frontend_dsn="https://key99@sentry.example.com/42")
    sentry_idx = TestClient(create_travel_app(sentry_cfg, runner=fake_runner)).get("/")
    assert "browser.sentry-cdn.com" in sentry_idx.text
    sentry_csp = sentry_idx.headers.get("Content-Security-Policy") or ""
    assert "https://browser.sentry-cdn.com" in sentry_csp
    assert "https://sentry.example.com" in sentry_csp
    assert "key99" not in sentry_csp
    assert "worker-src 'self' blob:;" in sentry_csp

    plan_html = client.get("/plan")
    assert plan_html.status_code == 200
    assert "Pocket Itinerary" in plan_html.text
    assert '<link rel="modulepreload"' in plan_html.text
    assert "/dates.js" in plan_html.text
    assert "/travel_utils.js" in plan_html.text
    plan_csp = plan_html.headers.get("Content-Security-Policy") or ""
    assert "'sha256-" in plan_csp
    assert "https://cdn.jsdelivr.net" in plan_csp

    # Runtime validation refuses HTTPS with weak secret
    bad_https = dataclasses.replace(cfg, origin="https://travel.example.com", app_secret_key="replace-me")
    with pytest.raises(RuntimeError):
        bad_https.validate_runtime()

    bad_bypass = dataclasses.replace(
        cfg,
        origin="https://travel.example.com",
        dev_bypass_email="admin@example.com",
    )
    with pytest.raises(RuntimeError):
        bad_bypass.validate_runtime()


def test_live_allowlist_reload_and_revocation(
    tmp_path: Path, make_settings, sign_in_client, fake_runner
) -> None:
    allow_file = tmp_path / "travel.json"
    allow_file.write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["alice@example.com"]}),
        encoding="utf-8",
    )
    cfg = make_settings(allowlist_path=allow_file)
    app = create_travel_app(cfg, runner=fake_runner)

    alice = sign_in_client(app, cfg, "alice@example.com", "Alice", "member")
    assert alice.get("/api/me").status_code == 200
    assert alice.get("/api/me").json()["user"]["role"] == "member"

    # Remove Alice from synced allowlist file -> immediately rejected
    allow_file.write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["bob@example.com"]}),
        encoding="utf-8",
    )
    st = allow_file.stat()
    os.utime(allow_file, ns=(st.st_atime_ns + 5_000_000, st.st_mtime_ns + 5_000_000))

    assert alice.get("/api/me").status_code == 401


def test_per_trip_participant_access_and_csrf(
    make_settings, sign_in_client, fake_runner, csrf_headers
) -> None:
    cfg = make_settings()
    app = create_travel_app(cfg, runner=fake_runner)
    admin = sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")

    # Negative CSRF checks under install_origin_csrf_middleware
    for bad_headers in (
        {"Origin": "https://evil.example.com"},
        {"Sec-Fetch-Site": "cross-site"},
        {"CF-Connecting-IP": "203.0.113.10"},
    ):
        assert admin.post("/api/trips", json={"title": "Blocked"}, headers=bad_headers).status_code == 403
    assert admin.post("/api/auth/logout", headers={"Origin": "https://evil.example.com"}).status_code == 403
    assert (
        admin.post("/api/auth/google", json={"credential": "x"}, headers={"Sec-Fetch-Site": "cross-site"}).status_code
        == 403
    )

    # Under HTTPS travel_origin, localhost/127.0.0.1 HTTP origins are NOT unconditionally allowed
    https_cfg = dataclasses.replace(cfg, origin="https://travel.example.com")
    https_app = create_travel_app(https_cfg, runner=fake_runner)
    https_admin = sign_in_client(https_app, https_cfg, "admin@example.com", "Chris", "admin")
    assert https_admin.post("/api/trips", json={"title": "Blocked"}, headers={"Origin": "http://127.0.0.1:8090"}).status_code == 403
    assert https_admin.post("/api/trips", json={"title": "Blocked"}, headers={"Origin": "http://localhost:8090"}).status_code == 403

    # Admin sees all allowlisted emails including ones who haven't signed in yet
    allow = admin.get("/api/allowlist").json()["entries"]
    emails = {e["email"] for e in allow}
    assert emails == {"admin@example.com", "alice@example.com", "bob@example.com"}

    # Admin creates Trip A for Alice (before Alice ever signs in!) and Trip B for nobody else
    trip_a = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={"title": "Japan 2026", "home_origin": "NYC", "member_emails": ["alice@example.com"]},
    ).json()["trip"]
    trip_b = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={"title": "Secret Solo Trip", "member_emails": []},
    ).json()["trip"]

    alice = sign_in_client(app, cfg, "alice@example.com", "Alice", "member")
    bob = sign_in_client(app, cfg, "bob@example.com", "Bob", "member")

    # Alice sees ONLY Trip A; Bob sees neither
    assert [t["id"] for t in alice.get("/api/trips").json()["trips"]] == [trip_a["id"]]
    assert bob.get("/api/trips").json()["trips"] == []

    # Alice can access Trip A detail & plan, but gets 404 on Trip B
    assert alice.get(f"/api/trips/{trip_a['id']}").status_code == 200
    assert alice.get(f"/api/trips/{trip_a['id']}/plan").status_code == 200
    assert alice.get(f"/api/trips/{trip_b['id']}").status_code == 404
    assert alice.get(f"/api/trips/{trip_b['id']}/plan").status_code == 404

    # Non-admin cannot create trips, delete trips, or lock decisions
    assert alice.post("/api/trips", headers=csrf_headers, json={"title": "Nope"}).status_code == 403
    assert (
        alice.post(
            f"/api/trips/{trip_a['id']}/decisions",
            headers=csrf_headers,
            json={"stage": "destinations", "title": "Japan"},
        ).status_code
        == 403
    )


def test_derive_suite_app_url_and_get_suite_apps_for_user(
    tmp_path: Path, make_settings, sign_in_client, fake_runner_factory
) -> None:
    assert derive_suite_app_url("https://wake.example.com", "travel") == "https://travel.example.com"
    assert derive_suite_app_url("https://wake.example.com/", "habits") == "https://habits.example.com"
    assert derive_suite_app_url("http://wake.example.com:8443", "study") == "http://study.example.com:8443"
    assert derive_suite_app_url("https://app.example.com", "travel") == ""
    assert derive_suite_app_url("", "travel") == ""
    assert derive_suite_app_url("https://wake.example.com", "../bad") == ""

    allow_dir = tmp_path / "allowlists"
    allow_dir.mkdir()
    (allow_dir / "travel.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["alice@example.com"]}),
        encoding="utf-8",
    )
    (allow_dir / "study.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["alice@example.com"]}),
        encoding="utf-8",
    )
    (allow_dir / "habits.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["bob@example.com"]}),
        encoding="utf-8",
    )
    (allow_dir / ".hidden.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": []}),
        encoding="utf-8",
    )
    (allow_dir / "broken.json").write_text("{not-valid-json", encoding="utf-8")

    # Member Alice sees only study & travel (not focus, not hidden, not broken)
    alice_suite = get_suite_apps_for_user(
        email="Alice@Example.com",
        allowlist_file=allow_dir / "travel.json",
        wake_origin="https://wake.example.com",
        current_app_key="travel",
    )
    assert alice_suite["wake_origin"] == "https://wake.example.com"
    assert alice_suite["is_admin"] is False
    assert [a["key"] for a in alice_suite["suite_apps"]] == ["study", "travel"]
    assert alice_suite["suite_apps"][0]["url"] == "https://study.example.com"
    assert alice_suite["suite_apps"][0]["current"] is False
    assert alice_suite["suite_apps"][1]["current"] is True
    assert alice_suite["suite_apps"][1]["color_light"] == "#a84624"
    assert alice_suite["suite_apps"][1]["color_dark"] == "#f09471"

    # Admin sees study, travel, focus in catalog order
    admin_suite = get_suite_apps_for_user(
        email="admin@example.com",
        allowlist_file=allow_dir / "travel.json",
        wake_origin="https://wake.example.com",
        current_app_key="travel",
    )
    assert admin_suite["is_admin"] is True
    assert [a["key"] for a in admin_suite["suite_apps"]] == ["study", "travel", "habits"]

    # Domain mode without Wake Hub (BASE_DOMAIN set, WAKE_ORIGIN empty) still returns sibling apps
    no_wake_suite = get_suite_apps_for_user(
        email="admin@example.com",
        allowlist_file=allow_dir / "travel.json",
        wake_origin="",
        base_domain="family.example.org",
        current_app_key="travel",
    )
    assert no_wake_suite["wake_origin"] == ""
    assert [a["key"] for a in no_wake_suite["suite_apps"]] == ["study", "travel", "habits"]
    assert no_wake_suite["suite_apps"][1]["url"] == "https://travel.family.example.org"

    # Missing allowlist file returns clean empty suite
    empty_suite = get_suite_apps_for_user(
        email="alice@example.com",
        allowlist_file=None,
        wake_origin="https://wake.example.com",
        current_app_key="travel",
    )
    assert empty_suite == {"suite_apps": [], "wake_origin": "https://wake.example.com", "is_admin": False}

    # Authenticated /api/me exposes allowlist-filtered suite; unauthenticated returns 401
    cfg = make_settings(allowlist_path=allow_dir / "travel.json")
    app = create_travel_app(cfg, runner=fake_runner_factory())
    anon = TestClient(app)
    assert anon.get("/api/me").status_code == 401

    alice_client = sign_in_client(app, cfg, "alice@example.com", "Alice", "member")
    me_alice = alice_client.get("/api/me").json()
    assert [a["key"] for a in me_alice["suite"]["suite_apps"]] == ["study", "travel"]
    assert me_alice["suite"]["is_admin"] is False
    assert me_alice["suite"]["wake_origin"] == "https://wake.example.com"

    admin_client = sign_in_client(app, cfg, "admin@example.com", "Admin", "admin")
    me_admin = admin_client.get("/api/me").json()
    assert [a["key"] for a in me_admin["suite"]["suite_apps"]] == ["study", "travel", "habits"]
    assert me_admin["suite"]["is_admin"] is True
    assert me_admin["has_wake_hub"] is True

    # No-Wake Hub domain mode exposes baseDomain & hasWakeHub=false in boot HTML
    no_wake_cfg = dataclasses.replace(
        cfg,
        wake_origin="",
        base_domain="family.example.org",
    )
    no_wake_app = create_travel_app(no_wake_cfg, runner=fake_runner_factory())
    no_wake_admin = sign_in_client(no_wake_app, no_wake_cfg, "admin@example.com", "Admin", "admin")
    idx_html = no_wake_admin.get("/").text
    assert '"hasWakeHub": false' in idx_html
    assert '"baseDomain": "family.example.org"' in idx_html
    me_no_wake = no_wake_admin.get("/api/me").json()
    assert me_no_wake["has_wake_hub"] is False
    assert me_no_wake["suite"]["wake_origin"] == ""
    assert [a["key"] for a in me_no_wake["suite"]["suite_apps"]] == ["study", "travel", "habits"]


def test_makita_chassis_bootstrap_and_agent_kernel_contract(
    make_settings, sign_in_client, fake_runner
) -> None:
    from app.agent_runner import TravelAgentRunner
    from toolbox_core.agent_runner import ToolboxAgentRunner

    cfg = make_settings()
    app = create_travel_app(cfg, runner=fake_runner)

    # 1. Strict 401 on /api/bootstrap, /api/me, /api/auth/me when unauthenticated
    anon = TestClient(app)
    for endpoint in ("/api/bootstrap", "/api/me", "/api/auth/me"):
        r = anon.get(endpoint)
        assert r.status_code == 401, f"{endpoint} must return strict 401 when unauthenticated"

    # 2. Signed-in bootstrap payload includes canonical suite + Travel extras
    admin = sign_in_client(app, cfg, "admin@example.com", "Admin", "admin")
    for endpoint in ("/api/bootstrap", "/api/me", "/api/auth/me"):
        r = admin.get(endpoint)
        assert r.status_code == 200
        body = r.json()
        assert body["authenticated"] is True
        assert body["user"]["email"] == "admin@example.com"
        assert "suite" in body and isinstance(body["suite"], dict)
        assert "available_models" in body
        assert "templates" in body
        assert "usage" in body and "limits" in body

    # 3. Versioned Makita UI & app static assets return 200 with immutable caching
    index_html = anon.get("/").text
    ui_matches = re.findall(r"/_toolbox/ui/v/[0-9a-f]+/[a-zA-Z0-9._/-]+", index_html)
    static_matches = re.findall(r"/static/v/[0-9a-f]+/[a-zA-Z0-9._/-]+", index_html)
    assert ui_matches, "Expected content-hashed /_toolbox/ui/v/ URLs in index.html"
    assert static_matches, "Expected content-hashed /static/v/ URLs in index.html"
    for asset_url in set(ui_matches + static_matches):
        resp = anon.get(asset_url)
        assert resp.status_code == 200, f"Asset {asset_url} failed with {resp.status_code}"
        assert "immutable" in resp.headers.get("cache-control", "")

    # 4. TravelAgentRunner subclasses ToolboxAgentRunner with shared kernel flags
    runner = TravelAgentRunner(cfg)
    assert isinstance(runner, ToolboxAgentRunner)
    assert runner.app_key == "travel"
    assert runner.proposal_fence_tag == "travel-proposal"
    assert runner.enable_feedback is True
    assert runner.inject_custom_prompt is True
    assert runner.write_manifest is True


def test_phase6_participant_permissions_url_sanitization_and_upload_headers(
    make_settings, sign_in_client, fake_runner, csrf_headers
) -> None:
    from app import uploads as travel_uploads
    from toolbox_core import uploads as core_uploads

    assert travel_uploads.UploadError is core_uploads.UploadError

    cfg = make_settings()
    app = create_travel_app(cfg, runner=fake_runner)
    admin = sign_in_client(app, cfg, "admin@example.com", "Admin", "admin")
    member = sign_in_client(app, cfg, "alice@example.com", "Alice", "member")

    trip = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={"title": "Alpine Trip", "member_emails": ["alice@example.com"]},
    ).json()["trip"]
    tid = trip["id"]

    # Admin creates a board, an unbooked schedule item, and an upload
    admin_board = admin.post(
        f"/api/trips/{tid}/artifacts",
        headers=csrf_headers,
        json={"template_type": "notes_summary", "title": "Admin Notes", "summary": "Top-level plan"},
    ).json()["artifact"]
    admin_item = admin.post(
        f"/api/trips/{tid}/schedule/items",
        headers=csrf_headers,
        json={
            "title": "Admin Museum Visit",
            "day_date": "2026-07-01",
            "booking_status": "idea",
            "booking_url": "javascript:alert(1)",
        },
    ).json()["item"]
    assert admin_item["booking_url"] == ""

    admin_up = admin.post(
        f"/api/trips/{tid}/uploads",
        headers=csrf_headers,
        files={"files": ("admin-ticket.pdf", b"%PDF-1.4 ticket", "application/pdf")},
    ).json()["uploads"][0]

    # 1. Member receives HTTP 403 trying to edit admin's board, edit admin's schedule item, or delete admin's upload
    assert (
        member.patch(
            f"/api/trips/{tid}/artifacts/{admin_board['id']}",
            headers=csrf_headers,
            json={"title": "Hijacked Title"},
        ).status_code
        == 403
    )
    assert (
        member.patch(
            f"/api/trips/{tid}/schedule/items/{admin_item['id']}",
            headers=csrf_headers,
            json={"title": "Hijacked Item"},
        ).status_code
        == 403
    )
    assert member.delete(f"/api/trips/{tid}/uploads/{admin_up['id']}", headers=csrf_headers).status_code == 403

    # Member CAN edit/delete their own board, schedule item, and upload
    member_item = member.post(
        f"/api/trips/{tid}/schedule/items",
        headers=csrf_headers,
        json={
            "title": "Alice Cafe",
            "day_date": "2026-07-01",
            "booking_status": "idea",
            "booking_url": "https://cafe.example.com",
        },
    ).json()["item"]
    assert member_item["booking_url"] == "https://cafe.example.com"
    m_patch = member.patch(
        f"/api/trips/{tid}/schedule/items/{member_item['id']}",
        headers=csrf_headers,
        json={"booking_url": "data:text/html,<script>x</script>"},
    )
    assert m_patch.status_code == 200
    assert m_patch.json()["item"]["booking_url"] == ""

    # 2. apply-proposal with replace_unbooked=True by member clears ONLY member's unbooked item (keeps admin's!)
    prop = member.post(
        f"/api/trips/{tid}/artifacts",
        headers=csrf_headers,
        json={
            "template_type": "day_plan_proposal",
            "stage": "schedule",
            "title": "Member Proposal",
            "data": {
                "days": [
                    {
                        "id": "d1",
                        "day_date": "2026-07-01",
                        "blocks": [
                            {
                                "id": "b1",
                                "title": "River Cruise",
                                "booking_url": "javascript:void(0)",
                            }
                        ],
                    }
                ]
            },
        },
    ).json()["artifact"]
    applied = member.post(
        f"/api/trips/{tid}/schedule/apply-proposal",
        headers=csrf_headers,
        json={"artifact_id": prop["id"], "replace_unbooked": True},
    )
    assert applied.status_code == 200
    titles_on_day = {it["title"]: it for it in applied.json()["schedule_items"] if it["day_date"] == "2026-07-01"}
    assert "Admin Museum Visit" in titles_on_day  # admin's unbooked item preserved!
    assert "Alice Cafe" not in titles_on_day  # member's own unbooked item replaced!
    assert titles_on_day["River Cruise"]["booking_url"] == ""

    # 3. create_decision & patch_decision sanitize booking_url via _clean_url
    dec = admin.post(
        f"/api/trips/{tid}/decisions",
        headers=csrf_headers,
        json={"stage": "stays", "title": "Hotel Peak", "booking_url": "javascript:alert(2)"},
    ).json()["decision"]
    assert dec["booking_url"] == ""
    dec_ok = admin.patch(
        f"/api/trips/{tid}/decisions/{dec['id']}",
        headers=csrf_headers,
        json={"booking_url": "https://hotel.example.com/book"},
    ).json()["decision"]
    assert dec_ok["booking_url"] == "https://hotel.example.com/book"
    dec_bad = admin.patch(
        f"/api/trips/{tid}/decisions/{dec['id']}",
        headers=csrf_headers,
        json={"booking_url": "ftp://evil.example.com"},
    ).json()["decision"]
    assert dec_bad["booking_url"] == ""

    # 4. Upload FileResponse includes X-Content-Type-Options: nosniff
    dl = member.get(f"/api/trips/{tid}/uploads/{admin_up['filename']}")
    assert dl.status_code == 200
    assert dl.headers.get("x-content-type-options") == "nosniff"
