"""Authentication, allowlist policy reload, bootstrap, suite switcher, and PWA shell tests."""

from __future__ import annotations

import json
import re
import time
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import CSRF_HEADERS, FakeAgentRunner, auth_cookie, make_settings
from fastapi.testclient import TestClient

from app.artifact_server import create_artifact_app
from app.config import derive_suite_app_url, get_suite_apps_for_user
from app.db import Database
from app.main import MEMBER_MODELS, create_studio_app


def test_auth_allowlist_and_csrf(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    app = create_studio_app(settings, runner=FakeAgentRunner())
    client = TestClient(app)

    hz = client.get("/healthz")
    assert hz.json() == {"ok": True, "app": "study"}
    assert hz.headers.get("x-frame-options") == "DENY"
    assert hz.headers.get("x-content-type-options") == "nosniff"
    assert hz.headers.get("referrer-policy") == "strict-origin-when-cross-origin"

    # Enforcing CSP + conditional non-blocking Sentry (stripped when DSN unset, enabled when DSN set)
    idx = client.get("/")
    assert idx.status_code == 200
    assert "browser.sentry-cdn.com" not in idx.text
    study_csp = idx.headers.get("Content-Security-Policy") or ""
    assert "https://cdn.jsdelivr.net" in study_csp
    assert "browser.sentry-cdn.com" not in study_csp
    assert "worker-src 'self';" in study_csp
    assert "'sha256-" in study_csp

    sentry_settings = replace(
        settings,
        artifact_origin="http://127.0.0.1:8081",
        sentry_frontend_dsn="https://pub123@sentry.example.com/123",
    )
    sentry_idx = TestClient(create_studio_app(sentry_settings, runner=FakeAgentRunner())).get("/")
    assert "browser.sentry-cdn.com" in sentry_idx.text
    assert 'defer' in sentry_idx.text and 'referrerpolicy="no-referrer"' in sentry_idx.text
    sentry_csp = sentry_idx.headers.get("Content-Security-Policy") or ""
    assert "https://browser.sentry-cdn.com" in sentry_csp
    assert "https://sentry.example.com" in sentry_csp
    assert "pub123" not in sentry_csp
    assert "worker-src 'self' blob:;" in sentry_csp
    assert "http://127.0.0.1:8081" in sentry_csp
    assert "http://localhost:8081" in sentry_csp

    # OpenAPI / Swagger / ReDoc locked down on both Studio app and Artifact server
    artifact_client = TestClient(create_artifact_app(settings))
    for doc_path in ("/openapi.json", "/docs", "/redoc"):
        assert client.get(doc_path).status_code == 404
        assert artifact_client.get(doc_path).status_code == 404

    pub = client.get("/api/public-config")
    assert pub.status_code == 200
    pub_json = pub.json()
    assert pub_json["app_key"] == "study"
    assert pub_json["app_name"] == "Study Studio"
    assert pub_json["google_oauth_client_id"] == settings.google_oauth_client_id
    assert pub_json["dev_bypass_active"] is False

    assert client.get("/api/me").status_code == 401
    assert settings.role_for_email("ADMIN@EXAMPLE.COM") == "admin"
    assert settings.role_for_email("son@example.com") == "member"
    assert settings.role_for_email("stranger@example.com") is None

    db = Database(settings.db_path)
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    cookies = auth_cookie(settings, son)

    assert client.get("/api/me", cookies=cookies).status_code == 200

    # Negative CSRF checks under install_origin_csrf_middleware (HTTPS origin)
    for bad_headers in (
        {"Origin": "https://evil.example.com"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Origin": "http://127.0.0.1:8080"},
        {"Origin": "http://localhost:8080"},
        {"CF-Connecting-IP": "203.0.113.10"},
    ):
        assert (
            client.post("/api/topics", json={"title": "Calc"}, cookies=cookies, headers=bad_headers).status_code
            == 403
        )
    # /api/auth/* routes are also CSRF-protected
    assert (
        client.post("/api/auth/logout", cookies=cookies, headers={"Origin": "https://evil.example.com"}).status_code
        == 403
    )
    assert (
        client.post(
            "/api/auth/google",
            json={"credential": "x"},
            headers={"Sec-Fetch-Site": "cross-site"},
        ).status_code
        == 403
    )

    res = client.post(
        "/api/topics",
        json={"title": "Calc"},
        cookies=cookies,
        headers={"Origin": settings.study_origin},
    )
    assert res.status_code == 200
    assert res.json()["topic"]["title"] == "Calc"


def test_runtime_secret_guard_and_admin_api_key_mode(tmp_path: Path) -> None:
    insecure_https = make_settings(tmp_path, app_secret_key="dev-insecure-change-me")
    with pytest.raises(RuntimeError, match="APP_SECRET_KEY"):
        insecure_https.validate_runtime()

    local_http = make_settings(
        tmp_path,
        app_secret_key="dev-insecure-change-me",
        study_origin="http://127.0.0.1:8080",
    )
    local_http.validate_runtime()

    api_key_settings = make_settings(tmp_path, admin_auth_mode="api_key")
    api_key_settings.validate_runtime()
    client = TestClient(create_studio_app(api_key_settings, runner=FakeAgentRunner()))
    db = Database(api_key_settings.db_path)
    admin = db.upsert_user(email="admin@example.com", name="Admin", role="admin")

    me = client.get("/api/me", cookies=auth_cookie(api_key_settings, admin)).json()
    assert [m["id"] for m in me["available_models"]] == [mid for mid, _ in MEMBER_MODELS]
    assert me["default_model"] == "neon"

    # HTTPS + dev bypass email must be rejected by validate_runtime()
    bypass_https = make_settings(tmp_path, dev_bypass_email="admin@example.com")
    with pytest.raises(RuntimeError, match="STUDY_DEV_BYPASS_EMAIL"):
        bypass_https.validate_runtime()

    # create_topic inherits the same fallback default model in api_key mode
    created = client.post(
        "/api/topics",
        json={"title": "Chemistry"},
        cookies=auth_cookie(api_key_settings, admin),
        headers=CSRF_HEADERS,
    ).json()["topic"]
    assert created["model"] == "neon"

    # Concurrent turn guard on /turns and cancel-on-delete
    class _BusyRunner(FakeAgentRunner):
        def __init__(self) -> None:
            super().__init__()
            self.canceled_topics: list[str] = []

        def is_running(self, topic_id: str) -> bool:
            return True

        async def cancel(self, topic_id: str) -> bool:
            self.canceled_topics.append(topic_id)
            return True

    busy_runner = _BusyRunner()
    busy_client = TestClient(create_studio_app(api_key_settings, runner=busy_runner))
    conflict = busy_client.post(
        f"/api/topics/{created['id']}/turns",
        json={"prompt": "Concurrent message"},
        cookies=auth_cookie(api_key_settings, admin),
        headers=CSRF_HEADERS,
    )
    assert conflict.status_code == 409

    deleted = busy_client.delete(
        f"/api/topics/{created['id']}",
        cookies=auth_cookie(api_key_settings, admin),
        headers=CSRF_HEADERS,
    )
    assert deleted.status_code == 200
    assert busy_runner.canceled_topics == [created["id"]]


def test_allowlist_file_live_reload_role_update_and_fallback(tmp_path: Path) -> None:
    allowlist_path = tmp_path / "study-allowlist.json"
    allowlist_path.write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["student@example.com"]}),
        encoding="utf-8",
    )

    base = make_settings(tmp_path)
    missing_cfg = replace(
        base,
        admin_emails=frozenset({"fallback-admin@example.com"}),
        member_emails=frozenset(),
        allowlist_file=tmp_path / "does-not-exist.json",
    )
    assert missing_cfg.role_for_email("fallback-admin@example.com") == "admin"

    cfg = replace(
        base,
        admin_emails=frozenset({"fallback-admin@example.com"}),
        member_emails=frozenset(),
        allowlist_file=allowlist_path,
    )

    assert cfg.role_for_email("admin@example.com") == "admin"
    assert cfg.role_for_email("student@example.com") == "member"
    assert cfg.role_for_email("fallback-admin@example.com") is None

    client = TestClient(create_studio_app(cfg, runner=FakeAgentRunner()))
    db = Database(cfg.db_path)
    student = db.upsert_user(email="student@example.com", name="Student", role="member")
    cookie = auth_cookie(cfg, student)

    me1 = client.get("/api/me", cookies=cookie)
    assert me1.status_code == 200
    assert me1.json()["user"]["role"] == "member"

    # Live-promote student to admin without restarting app
    time.sleep(0.02)
    allowlist_path.write_text(
        json.dumps({"admins": ["admin@example.com", "student@example.com"], "members": []}),
        encoding="utf-8",
    )
    me2 = client.get("/api/me", cookies=cookie)
    assert me2.status_code == 200
    assert me2.json()["user"]["role"] == "admin"

    # Corrupt JSON retains last-known-good allowlist instead of locking everyone out
    time.sleep(0.02)
    allowlist_path.write_text("{not valid json", encoding="utf-8")
    assert cfg.role_for_email("student@example.com") == "admin"

    # Removing student immediately invalidates their active session
    time.sleep(0.02)
    allowlist_path.write_text(
        json.dumps({"admins": ["admin@example.com"], "members": []}),
        encoding="utf-8",
    )
    assert client.get("/api/me", cookies=cookie).status_code == 401


def test_suite_switcher_allowlist_filtering_and_me_payload(tmp_path: Path) -> None:
    assert derive_suite_app_url("https://wake.example.com", "study") == "https://study.example.com"
    assert derive_suite_app_url("https://wake.example.com/", "habits") == "https://habits.example.com"
    assert derive_suite_app_url("https://example.com", "study") == ""
    assert derive_suite_app_url("", "study") == ""

    allow_dir = tmp_path / "allowlists"
    allow_dir.mkdir(parents=True, exist_ok=True)
    study_allow = allow_dir / "study.json"
    study_allow.write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["student@example.com"]}),
        encoding="utf-8",
    )
    (allow_dir / "habits.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": []}),
        encoding="utf-8",
    )
    (allow_dir / "travel.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["student@example.com"]}),
        encoding="utf-8",
    )
    (allow_dir / "broken.json").write_text("{not-json", encoding="utf-8")
    (allow_dir / ".hidden.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["student@example.com"]}),
        encoding="utf-8",
    )

    admin_suite = get_suite_apps_for_user(
        email="admin@example.com",
        allowlist_file=study_allow,
        wake_origin="https://wake.example.com",
        current_app_key="study",
    )
    assert [a["key"] for a in admin_suite["suite_apps"]] == ["study", "travel", "habits"]
    assert admin_suite["is_admin"] is True
    assert admin_suite["wake_origin"] == "https://wake.example.com"
    assert [a["current"] for a in admin_suite["suite_apps"]] == [True, False, False]

    student_suite = get_suite_apps_for_user(
        email="student@example.com",
        allowlist_file=study_allow,
        wake_origin="https://wake.example.com",
        current_app_key="study",
    )
    assert [a["key"] for a in student_suite["suite_apps"]] == ["study", "travel"]
    assert student_suite["is_admin"] is False

    settings = replace(make_settings(tmp_path), allowlist_file=study_allow)
    app = create_studio_app(settings, runner=FakeAgentRunner())
    client = TestClient(app)

    # Index HTML exposes wakeOrigin in boot JSON (never hardcoded domain)
    idx = client.get("/")
    assert idx.status_code == 200
    assert '"wakeOrigin": "https://wake.example.com"' in idx.text

    # Unauthenticated /api/me must not leak suite apps
    assert client.get("/api/me").status_code == 401

    db = Database(settings.db_path)
    admin = db.upsert_user(email="admin@example.com", name="Admin", role="admin")
    student = db.upsert_user(email="student@example.com", name="Student", role="member")

    me_admin = client.get("/api/me", cookies=auth_cookie(settings, admin)).json()
    assert [a["key"] for a in me_admin["suite_apps"]] == ["study", "travel", "habits"]
    assert me_admin["suite"]["is_admin"] is True
    assert me_admin["wake_origin"] == "https://wake.example.com"
    assert me_admin["has_wake_hub"] is True
    assert me_admin["is_admin"] is True

    # Domain mode without Wake Hub (BASE_DOMAIN set, WAKE_ORIGIN empty) still returns sibling apps
    no_wake_settings = replace(
        make_settings(tmp_path),
        allowlist_file=study_allow,
        wake_origin="",
        base_domain="family.example.org",
    )
    no_wake_client = TestClient(create_studio_app(no_wake_settings, runner=FakeAgentRunner()))
    no_wake_idx = no_wake_client.get("/")
    assert '"hasWakeHub": false' in no_wake_idx.text
    assert '"baseDomain": "family.example.org"' in no_wake_idx.text
    me_no_wake = no_wake_client.get("/api/me", cookies=auth_cookie(no_wake_settings, admin)).json()
    assert [a["key"] for a in me_no_wake["suite_apps"]] == ["study", "travel", "habits"]
    assert me_no_wake["suite_apps"][0]["url"] == "https://study.family.example.org"
    assert me_no_wake["wake_origin"] == ""
    assert me_no_wake["has_wake_hub"] is False

    me_student = client.get("/api/me", cookies=auth_cookie(settings, student)).json()
    assert [a["key"] for a in me_student["suite_apps"]] == ["study", "travel"]
    assert me_student["suite"]["is_admin"] is False
    assert me_student["is_admin"] is False


def test_bootstrap_routes_and_strict_401_contract(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    client = TestClient(create_studio_app(settings, runner=FakeAgentRunner()))

    # Strict 401 when unauthenticated across all canonical bootstrap/session routes
    for path in ("/api/bootstrap", "/api/me", "/api/auth/me"):
        resp = client.get(path)
        assert resp.status_code == 401, f"Expected 401 for unauthenticated {path}"
        assert "suite" not in resp.text

    db = Database(settings.db_path)
    admin = db.upsert_user(email="admin@example.com", name="Admin", role="admin")
    cookies = auth_cookie(settings, admin)

    for path in ("/api/bootstrap", "/api/me", "/api/auth/me"):
        resp = client.get(path, cookies=cookies)
        assert resp.status_code == 200
        assert "no-store" in (resp.headers.get("cache-control") or "")
        body = resp.json()
        assert body["authenticated"] is True
        assert body["user"]["email"] == "admin@example.com"
        assert body["user"]["is_admin"] is True
        assert body["app"]["key"] == "study"
        assert body["app"]["accent"]["light"] == "#1e4e79"
        assert body["capabilities"]["dual_port_artifacts"] is True
        assert body["capabilities"]["admin_subscription_active"] is True
        assert body["ui_version"]
        assert isinstance(body["suite"]["suite_apps"], list)
        assert isinstance(body["available_models"], list) and len(body["available_models"]) > 0
        assert isinstance(body["available_levels"], list) and len(body["available_levels"]) == 5


def test_pwa_manifest_sw_and_versioned_static_assets(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    client = TestClient(create_studio_app(settings, runner=FakeAgentRunner()))

    manifest = client.get("/manifest.json")
    assert manifest.status_code == 200
    mdata = manifest.json()
    assert mdata["name"] == "Study Studio"
    assert mdata["start_url"] == "/"
    assert mdata["theme_color"] == "#1e4e79"

    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers.get("service-worker-allowed") == "/"
    assert "/_toolbox/ui/v/" in sw.text
    assert "sw-runtime.js" in sw.text
    assert '"/api/topics"' in sw.text
    for split_mod in (
        "js/state.js",
        "js/api.js",
        "js/dom.js",
        "js/markdown.js",
        "js/auth.js",
        "js/artifacts.js",
        "js/mistakes.js",
        "js/study_sheet.js",
        "js/uploads.js",
        "js/chat.js",
        "js/practice_tests.js",
        "js/topics.js",
        "js/events.js",
    ):
        assert split_mod in sw.text, f"/sw.js should auto-precache {split_mod}"
    sw_js_urls = re.findall(r"/static/v/[0-9a-f]+/js/[a-zA-Z0-9._-]+\.js", sw.text)
    assert len(sw_js_urls) >= 13, f"Expected all split JS modules precached in /sw.js, got {sw_js_urls}"
    for js_url in sw_js_urls:
        mod_resp = client.get(js_url)
        assert mod_resp.status_code == 200
        assert "immutable" in (mod_resp.headers.get("cache-control") or "")

    idx = client.get("/")
    assert idx.status_code == 200
    m_css = re.search(r'href="(/static/v/[0-9a-f]+/styles\.css)"', idx.text)
    assert m_css is not None
    css_url = m_css.group(1)
    r_css = client.get(css_url)
    assert r_css.status_code == 200
    assert "immutable" in (r_css.headers.get("cache-control") or "")
    etag = r_css.headers.get("etag")
    assert etag
    assert client.get(css_url, headers={"If-None-Match": etag}).status_code == 304

    # Path traversal blocked
    assert client.get("/static/v/deadbeef/..%2Fmain.py").status_code in {400, 404}

    # Shared UI chassis asset served immutable
    m_ui = re.search(r'"toolbox-ui":"(/_toolbox/ui/v/[0-9a-f]+/ui\.js)"', idx.text)
    assert m_ui is not None
    r_ui = client.get(m_ui.group(1))
    assert r_ui.status_code == 200
    assert "immutable" in (r_ui.headers.get("cache-control") or "")


def test_unified_settings_suite_prefs_ai_tier_and_clean_model_labels(tmp_path: Path) -> None:
    settings = replace(
        make_settings(tmp_path),
        admin_default_model="auto",
        member_default_model="auto",
    )
    runner = FakeAgentRunner()
    client = TestClient(create_studio_app(settings, runner=runner))
    db = Database(settings.db_path)
    admin = db.upsert_user(email="admin@example.com", name="Admin", role="admin")
    son = db.upsert_user(email="son@example.com", name="Son", role="member")
    admin_cookies = auth_cookie(settings, admin)
    son_cookies = auth_cookie(settings, son)

    # Display labels never leak internal codenames
    me_admin = client.get("/api/bootstrap", cookies=admin_cookies).json()
    for m in me_admin["available_models"]:
        assert "neon" not in m["label"].lower()
        assert "helium" not in m["label"].lower()
    assert "suite_prefs" in me_admin

    # GET /api/suite/settings for member hides admin block and exposes default_level + JSON export
    member_settings = client.get("/api/suite/settings", cookies=son_cookies)
    assert member_settings.status_code == 200
    ms = member_settings.json()
    assert ms["admin"] is None
    assert ms["app"]["key"] == "study"
    assert ms["app"]["values"]["default_level"] == "college"
    assert any(e["url"] == "/api/export?format=json" for e in ms["data_actions"]["exports"])
    assert ms["data_actions"]["print"] is True
    assert ms["usage"]["supported"] is True

    # PATCH /api/suite/app-settings persists default_level to users.default_level
    patched_app = client.patch(
        "/api/suite/app-settings",
        json={"values": {"default_level": "high_school"}, "ai_notes": "Show intermediate algebra steps."},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert patched_app.status_code == 200
    assert patched_app.json()["values"]["default_level"] == "high_school"
    assert patched_app.json()["ai_notes"] == "Show intermediate algebra steps."
    assert client.get("/api/bootstrap", cookies=son_cookies).json()["default_level"] == "high_school"

    # PATCH /api/suite/settings persists ai_tier + pinned timezone and affects turn routing
    patched_suite = client.patch(
        "/api/suite/settings",
        json={
            "timezone_mode": "pinned",
            "timezone": "America/Los_Angeles",
            "ai_tier": "fast",
            "suite_ai_notes": "Keep explanations concise.",
        },
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert patched_suite.status_code == 200
    assert patched_suite.json()["suite_prefs"]["timezone"] == "America/Los_Angeles"
    assert patched_suite.json()["suite_prefs"]["ai_tier"] == "fast"

    topic = client.post(
        "/api/topics",
        json={"title": "Kinematics"},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    ).json()["topic"]
    assert topic["level"] == "high_school"
    turn = client.post(
        f"/api/topics/{topic['id']}/turns",
        json={"prompt": "Explain acceleration"},
        cookies=son_cookies,
        headers=CSRF_HEADERS,
    )
    assert turn.status_code == 200
    assert runner.calls[-1]["model"] == "gemini-helium-low"

    # Admin custom prompt edit is admin-only
    assert (
        client.put(
            "/api/suite/admin/custom-prompt",
            json={"content": "Nope"},
            cookies=son_cookies,
            headers=CSRF_HEADERS,
        ).status_code
        == 403
    )
    admin_settings = client.get("/api/suite/settings", cookies=admin_cookies).json()
    assert admin_settings["admin"] is not None
    assert admin_settings["admin"]["custom_prompt"]["editable"] is True
    saved_prompt = client.put(
        "/api/suite/admin/custom-prompt",
        json={"content": "Verify units on all physics answers."},
        cookies=admin_cookies,
        headers=CSRF_HEADERS,
    )
    assert saved_prompt.status_code == 200
    assert saved_prompt.json()["exists"] is True
    assert (settings.data_dir / "custom_prompt.md").read_text(encoding="utf-8") == "Verify units on all physics answers."
