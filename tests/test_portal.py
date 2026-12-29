from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from portal.auth import AuthError
from portal.config import Settings, load_portal_catalog
from portal.feedback_store import FeedbackStore
from portal.main import SlidingWindowRateLimiter, create_app
from portal.store import AppConfigStore, ConfigValidationError, _validate_url

CSRF_HEADERS = {"X-Requested-With": "WakeHub"}


class FakeVM:
    def __init__(self, status: str = "TERMINATED") -> None:
        self.status = status
        self.start_calls = 0

    def get_status(self) -> str:
        return self.status

    def start(self) -> str:
        self.start_calls += 1
        if self.status not in {"RUNNING", "STAGING", "PROVISIONING"}:
            self.status = "STAGING"
        return self.status


def _make_settings(tmp_path: Path, **overrides) -> Settings:
    defaults = {
        "public_origin": "http://127.0.0.1:8080",
        "hub_title": "Test Hub",
        "google_oauth_client_id": "client-id.apps.googleusercontent.com",
        "app_secret_key": "a" * 64,
        "super_admin_emails": frozenset({"super@example.com"}),
        "sync_token": "sync-secret-token-123",
        "gcs_bucket": "",
        "gcs_object": "apps.json",
        "local_config_file": tmp_path / "apps.json",
        "vm_project": "test-proj",
        "vm_zone": "us-central1-a",
        "vm_instance": "devbox",
        "health_probe_timeout_sec": 1.0,
        "config_cache_ttl_sec": 30.0,
        "dev_bypass_email": "",
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _seed_store(tmp_path: Path) -> AppConfigStore:
    store = AppConfigStore(local_path=tmp_path / "apps.json", cache_ttl_sec=0.0)
    store.save(
        updated_by="super@example.com",
        apps={
            "study": {
                "name": "Study Studio",
                "description": "Homework helper",
                "url": "https://study.example.com",
                "health_url": "https://study.example.com/healthz",
                "admins": ["super@example.com"],
                "members": ["kid@example.com"],
            },
            "notes": {
                "name": "Notes App",
                "description": "Private notes",
                "url": "https://notes.example.com",
                "health_url": "https://notes.example.com/healthz",
                "admins": ["super@example.com"],
                "members": ["colleague@example.com"],
            },
        },
    )
    return store


def _fake_verifier(credential: str, _client_id: str) -> dict[str, str]:
    if credential.startswith("valid:"):
        email = credential.split(":", 1)[1]
        return {"email": email, "name": email.split("@")[0], "picture": ""}
    raise AuthError("Invalid token")


def test_public_endpoints_do_not_leak_apps(tmp_path: Path) -> None:
    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    client = TestClient(app)

    assert client.get("/healthz").json() == {"ok": True}

    pub = client.get("/api/public-config")
    assert pub.status_code == 200
    pub_json = pub.json()
    assert pub_json["hub_title"] == "Test Hub"
    assert pub_json["google_oauth_client_id"] == "client-id.apps.googleusercontent.com"
    assert isinstance(pub_json["catalog_apps"], dict)
    assert pub_json["accents"] == pub_json["catalog_apps"]
    assert "study" in pub_json["accents"]
    # Private apps.json entries & domains must NEVER leak in /api/public-config
    assert "notes" not in pub_json["accents"]
    assert "study.example.com" not in json.dumps(pub_json)
    assert "notes.example.com" not in json.dumps(pub_json)

    home = client.get("/")
    assert home.status_code == 200
    assert home.headers["Cache-Control"] == "no-store"
    assert "X-Content-Type-Options" in home.headers
    assert "study.example.com" not in home.text

    admin_html = client.get("/admin")
    assert admin_html.status_code == 200
    assert admin_html.headers["Cache-Control"] == "no-store"

    assert client.get("/api/me").status_code == 401
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/admin/config").status_code == 401


def test_auth_filters_apps_per_user_and_blocks_strangers(tmp_path: Path) -> None:
    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    client = TestClient(app)

    bad = client.post("/api/auth/google", json={"credential": "bad"}, headers=CSRF_HEADERS)
    assert bad.status_code == 403

    stranger = client.post(
        "/api/auth/google",
        json={"credential": "valid:stranger@example.com"},
        headers=CSRF_HEADERS,
    )
    assert stranger.status_code == 403

    kid = client.post(
        "/api/auth/google",
        json={"credential": "valid:kid@example.com"},
        headers=CSRF_HEADERS,
    )
    assert kid.status_code == 200
    payload = kid.json()
    assert payload["is_super_admin"] is False
    assert [a["key"] for a in payload["apps"]] == ["study"]
    assert payload["apps"][0]["role"] == "member"
    assert "admins" not in payload["apps"][0]
    assert "members" not in payload["apps"][0]

    # Non-super-admin cannot access /api/admin/config
    assert client.get("/api/admin/config").status_code == 403
    assert client.put("/api/admin/config", json={"apps": {}}, headers=CSRF_HEADERS).status_code == 403


def test_status_only_probes_when_running_and_scopes_to_user_apps(tmp_path: Path) -> None:
    store = _seed_store(tmp_path)
    vm = FakeVM(status="TERMINATED")
    probed_batches: list[dict[str, str]] = []

    def fake_probe(urls: dict[str, str], _timeout: float) -> dict[str, bool]:
        probed_batches.append(dict(urls))
        return {k: True for k in urls}

    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=vm,
        health_prober=fake_probe,
        google_verifier=_fake_verifier,
    )
    client = TestClient(app)
    assert (
        client.post(
            "/api/auth/google",
            json={"credential": "valid:kid@example.com"},
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )

    # While VM is asleep, no health URLs should be probed
    st1 = client.get("/api/status").json()
    assert st1 == {"vm_status": "TERMINATED", "apps": {"study": {"healthy": False}}}
    assert probed_batches == []

    # Wake requires CSRF header
    assert client.post("/api/wake").status_code == 403
    assert vm.start_calls == 0

    w = client.post("/api/wake", headers=CSRF_HEADERS)
    assert w.status_code == 200
    assert w.json() == {"vm_status": "STAGING"}
    assert vm.start_calls == 1

    # Once running, probe ONLY the user's allowed app (study, not notes)
    vm.status = "RUNNING"
    st2 = client.get("/api/status").json()
    assert st2 == {"vm_status": "RUNNING", "apps": {"study": {"healthy": True}}}
    assert probed_batches == [{"study": "https://study.example.com/healthz"}]


def test_super_admin_crud_optimistic_lock_and_immediate_revocation(tmp_path: Path) -> None:
    store = _seed_store(tmp_path)
    vm = FakeVM(status="TERMINATED")
    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=vm,
        google_verifier=_fake_verifier,
    )

    admin_client = TestClient(app)
    kid_client = TestClient(app)

    assert (
        admin_client.post(
            "/api/auth/google",
            json={"credential": "valid:super@example.com"},
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    assert (
        kid_client.post(
            "/api/auth/google",
            json={"credential": "valid:kid@example.com"},
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    assert kid_client.get("/api/me").status_code == 200

    cfg = admin_client.get("/api/admin/config").json()
    gen1 = cfg["generation"]
    assert vm.start_calls == 0  # Admin access never wakes VM

    # Remove kid from study and add a new app
    new_apps = dict(cfg["apps"])
    new_apps["study"] = {
        **new_apps["study"],
        "admins": ["SUPER@EXAMPLE.COM"],
        "members": ["SUPER@EXAMPLE.COM", "newkid@example.com"],
    }
    new_apps["lab"] = {
        "name": "Lab",
        "description": "Experiments",
        "url": "https://lab.example.com/",
        "admins": ["super@example.com"],
        "members": [],
    }
    save_resp = admin_client.put(
        "/api/admin/config",
        json={"generation": gen1, "apps": new_apps},
        headers=CSRF_HEADERS,
    )
    assert save_resp.status_code == 200
    saved = save_resp.json()
    # Admin email deduped from members & normalized; default health_url filled
    assert saved["apps"]["study"]["admins"] == ["super@example.com"]
    assert saved["apps"]["study"]["members"] == ["newkid@example.com"]
    assert saved["apps"]["lab"]["health_url"] == "https://lab.example.com/healthz"

    # Stale generation triggers 409 Conflict
    conflict = admin_client.put(
        "/api/admin/config",
        json={"generation": gen1, "apps": new_apps},
        headers=CSRF_HEADERS,
    )
    assert conflict.status_code == 409

    # Removed user is immediately revoked on next request
    assert kid_client.get("/api/me").status_code == 401


def test_admin_config_validation_rejects_bad_inputs(tmp_path: Path) -> None:
    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    client = TestClient(app)
    assert (
        client.post(
            "/api/auth/google",
            json={"credential": "valid:super@example.com"},
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )

    # Reserved app key
    r1 = client.put(
        "/api/admin/config",
        json={"apps": {"admin": {"name": "Bad", "url": "https://a.example.com"}}},
        headers=CSRF_HEADERS,
    )
    assert r1.status_code == 400

    # Non-HTTPS URL (non-localhost)
    r2 = client.put(
        "/api/admin/config",
        json={"apps": {"good": {"name": "Good", "url": "http://evil.example.com"}}},
        headers=CSRF_HEADERS,
    )
    assert r2.status_code == 400

    # Invalid email
    r3 = client.put(
        "/api/admin/config",
        json={
            "apps": {
                "good": {
                    "name": "Good",
                    "url": "https://good.example.com",
                    "admins": ["not-an-email"],
                    "members": [],
                }
            }
        },
        headers=CSRF_HEADERS,
    )
    assert r3.status_code == 400

    # URL containing internal whitespace
    r4 = client.put(
        "/api/admin/config",
        json={"apps": {"focus": {"name": "Focus", "url": "https://focus.example .com"}}},
        headers=CSRF_HEADERS,
    )
    assert r4.status_code == 400

    # Health URL containing internal whitespace
    r5 = client.put(
        "/api/admin/config",
        json={
            "apps": {
                "focus": {
                    "name": "Focus",
                    "url": "https://focus.example.com",
                    "health_url": "https://focus.example.com/health z",
                }
            }
        },
        headers=CSRF_HEADERS,
    )
    assert r5.status_code == 400


def test_validate_url_handles_trims_and_rejects_whitespace() -> None:
    assert _validate_url("  https://focus.example.com/  ", "url") == "https://focus.example.com"
    assert _validate_url("  http://localhost:8080/  ", "url") == "http://localhost:8080"
    assert _validate_url("\thttps://study.example.com/app/\n", "url") == "https://study.example.com/app"

    bad_urls = [
        "",
        "   ",
        "https://focus.example .com",
        "https://focus.example.com /",
        "https://focus.example.com/path with space",
        "https://focus.example.com\t/healthz",
        "https://focus.example.com\n/healthz",
        "https://focus.example\u00a0.com",
        "http://local host:8080",
        "https://",
    ]
    for bad in bad_urls:
        with pytest.raises(ConfigValidationError):
            _validate_url(bad, "url")


def test_internal_allowlists_bearer_auth_and_etag(tmp_path: Path) -> None:
    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    client = TestClient(app)

    assert client.get("/internal/allowlists").status_code == 401
    assert (
        client.get("/internal/allowlists", headers={"Authorization": "Bearer wrong"}).status_code
        == 401
    )

    r1 = client.get("/internal/allowlists", headers={"Authorization": "Bearer sync-secret-token-123"})
    assert r1.status_code == 200
    etag = r1.headers["ETag"]
    body = r1.json()
    assert body["apps"]["study"]["admins"] == ["super@example.com"]
    assert body["apps"]["study"]["members"] == ["kid@example.com"]
    assert body["apps"]["study"]["name"]  # Wake Hub display name is synced to hosts
    assert "url" not in body["apps"]["study"]

    r2 = client.get(
        "/internal/allowlists",
        headers={"Authorization": "Bearer sync-secret-token-123", "If-None-Match": etag},
    )
    assert r2.status_code == 304


def test_https_runtime_validation(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="APP_SECRET_KEY"):
        _make_settings(
            tmp_path,
            public_origin="https://wake.example.com",
            app_secret_key="dev-insecure-change-me",
        ).validate_runtime()

    # Delegated toolbox_core.config.validate_https_runtime enforces 24-char minimum
    with pytest.raises(RuntimeError, match="APP_SECRET_KEY"):
        _make_settings(
            tmp_path,
            public_origin="https://wake.example.com",
            app_secret_key="x" * 20,
        ).validate_runtime()

    _make_settings(
        tmp_path,
        public_origin="https://wake.example.com",
        app_secret_key="z" * 24,
    ).validate_runtime()

    with pytest.raises(RuntimeError, match="WAKE_HUB_DEV_BYPASS_EMAIL"):
        _make_settings(
            tmp_path,
            public_origin="https://wake.example.com",
            dev_bypass_email="super@example.com",
        ).validate_runtime()

    # Fallback catalog includes learn and picks when catalog.json is absent
    empty_root = tmp_path / "no-catalog"
    empty_root.mkdir()
    fallback = load_portal_catalog(empty_root)
    assert fallback["learn"]["accent_light"] == "#7c2d8f"
    assert fallback["learn"]["accent_dark"] == "#df9bf0"
    assert fallback["picks"]["accent_light"] == "#7a4424"
    assert fallback["picks"]["accent_dark"] == "#e8a57d"
    assert fallback["radar"]["accent_light"] == "#9b1c31"
    assert fallback["radar"]["accent_dark"] == "#f27c8e"


def test_limits_and_model_defaults_validation_and_allowlists_sync(tmp_path: Path) -> None:
    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    client = TestClient(app)
    assert (
        client.post(
            "/api/auth/google",
            json={"credential": "valid:super@example.com"},
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )

    cfg = client.get("/api/admin/config").json()
    updated_apps = dict(cfg["apps"])
    updated_apps["study"] = {
        **updated_apps["study"],
        "limits": {
            "member_monthly_usd_limit": 5.5,
            "app_monthly_usd_limit": 20.0,
            "member_monthly_token_limit": 1_500_000,
            "app_monthly_token_limit": 0,
        },
        "model_defaults": {
            "member_chat": "gemini-helium-high",
            "member_heavy": "gemini-4-neon-high",
            "admin_chat": "gemini-4-neon-medium",
            "admin_heavy": "",
        },
    }
    res = client.put(
        "/api/admin/config",
        json={"generation": cfg["generation"], "apps": updated_apps},
        headers=CSRF_HEADERS,
    )
    assert res.status_code == 200
    saved_study = res.json()["apps"]["study"]
    assert saved_study["limits"]["member_monthly_usd_limit"] == 5.5
    assert saved_study["model_defaults"]["member_chat"] == "gemini-helium-high"

    # /internal/allowlists includes non-zero limits and non-empty model_defaults
    sync_resp = client.get(
        "/internal/allowlists",
        headers={"Authorization": "Bearer sync-secret-token-123"},
    )
    assert sync_resp.status_code == 200
    study_sync = sync_resp.json()["apps"]["study"]
    assert study_sync["limits"] == {
        "member_monthly_usd_limit": 5.5,
        "app_monthly_usd_limit": 20.0,
        "member_monthly_token_limit": 1_500_000,
    }
    assert study_sync["model_defaults"] == {
        "member_chat": "gemini-helium-high",
        "member_heavy": "gemini-4-neon-high",
        "admin_chat": "gemini-4-neon-medium",
    }

    # Invalid negative limit or invalid model ID rejected
    bad_apps = dict(updated_apps)
    bad_apps["study"] = {**updated_apps["study"], "limits": {"member_monthly_usd_limit": -5}}
    assert client.put("/api/admin/config", json={"apps": bad_apps}, headers=CSRF_HEADERS).status_code == 400
    bad_apps["study"] = {**updated_apps["study"], "model_defaults": {"member_chat": "bad model!"}}
    assert client.put("/api/admin/config", json={"apps": bad_apps}, headers=CSRF_HEADERS).status_code == 400


def test_legacy_persisted_whitespace_url_loads_cleanly_while_save_stays_strict(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    cfg_path = tmp_path / "apps.json"
    legacy_doc = {
        "version": 1,
        "updated_at": "2026-01-01T00:00:00Z",
        "updated_by": "super@example.com",
        "apps": {
            "focus": {
                "name": "Focus",
                "description": "Focus planner",
                "url": "https://focus.example .com",
                "health_url": "https://focus.example .com/healthz",
                "admins": ["super@example.com"],
                "members": ["kid@example.com"],
            },
            "study": {
                "name": "Study Studio",
                "description": "Homework helper",
                "url": "https://study.example .com /",
                "admins": ["super@example.com"],
                "members": [],
            },
        },
    }
    cfg_path.write_text(json.dumps(legacy_doc), encoding="utf-8")

    store = AppConfigStore(local_path=cfg_path, cache_ttl_sec=0.0)
    with caplog.at_level(logging.WARNING, logger="wake_hub.store"):
        snap = store.load(force_refresh=True)

    assert snap.apps["focus"]["url"] == "https://focus.example.com"
    assert snap.apps["focus"]["health_url"] == "https://focus.example.com/healthz"
    assert snap.apps["study"]["url"] == "https://study.example.com"
    assert snap.apps["study"]["health_url"] == "https://study.example.com/healthz"
    assert any("Stripped legacy whitespace" in rec.message for rec in caplog.records)

    # Strict validation still rejects whitespace on save()
    with pytest.raises(ConfigValidationError, match="must not contain whitespace"):
        store.save(
            updated_by="super@example.com",
            apps={
                "focus": {
                    "name": "Focus",
                    "description": "Focus planner",
                    "url": "https://focus.example .com",
                    "admins": ["super@example.com"],
                    "members": [],
                }
            },
        )

    # Live HTTP endpoints load legacy config cleanly instead of returning HTTP 500
    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    client = TestClient(app)

    assert client.get("/").headers["Cache-Control"] == "no-store"
    assert client.get("/admin").headers["Cache-Control"] == "no-store"
    assert client.get("/api/me").status_code == 401

    login = client.post(
        "/api/auth/google",
        json={"credential": "valid:kid@example.com"},
        headers=CSRF_HEADERS,
    )
    assert login.status_code == 200
    assert login.json()["apps"] == [
        {
            "key": "focus",
            "name": "Focus",
            "description": "Focus planner",
            "url": "https://focus.example.com",
            "role": "member",
        }
    ]

    me = client.get("/api/me")
    assert me.status_code == 200
    assert me.json()["apps"][0]["url"] == "https://focus.example.com"

    allowlists = client.get(
        "/internal/allowlists",
        headers={"Authorization": "Bearer sync-secret-token-123"},
    )
    assert allowlists.status_code == 200
    assert allowlists.json()["apps"]["focus"]["members"] == ["kid@example.com"]


def test_portal_serves_dynamic_catalog_accents_and_local_overlay(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    cat_root = tmp_path / "catroot"
    cat_root.mkdir()
    (cat_root / "catalog.json").write_text(
        (repo_root / "catalog.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (cat_root / "catalog.local.json").write_text(
        json.dumps(
            {
                "apps": {
                    "meals": {
                        "name": "Meal Planner",
                        "tagline": "Weekly family meal planner",
                        "accent": {"name": "Cerulean Cyan", "light": "#0e6478", "dark": "#67d4ec"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path, catalog_root=cat_root),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    client = TestClient(app)

    pub = client.get("/api/public-config").json()
    assert pub["accents"]["meals"] == {
        "name": "Meal Planner",
        "accent_light": "#0e6478",
        "accent_dark": "#67d4ec",
        "tagline": "Weekly family meal planner",
    }
    assert pub["accents"]["study"]["accent_light"] == "#1e4e79"
    assert pub["accents"]["study"]["accent_dark"] == "#6cb2eb"

    login = client.post(
        "/api/auth/google",
        json={"credential": "valid:super@example.com"},
        headers=CSRF_HEADERS,
    )
    assert login.status_code == 200
    assert "meals" in login.json()["accents"]

    me = client.get("/api/me").json()
    assert me["catalog_apps"]["meals"]["accent_light"] == "#0e6478"

    admin_apps = client.get("/api/admin/apps")
    assert admin_apps.status_code == 200
    assert admin_apps.json()["accents"]["meals"]["accent_dark"] == "#67d4ec"
    assert "study" in admin_apps.json()["apps"]

    fb = client.get("/api/admin/feedback")
    assert fb.status_code == 200
    assert fb.json()["accents"]["meals"]["name"] == "Meal Planner"
    assert fb.json()["app_names"]["meals"] == "Meal Planner"

    # Admin JS uses neutral label instead of misleading "Antigravity subscription"
    admin_js = (repo_root / "portal" / "static" / "admin.js").read_text(encoding="utf-8")
    assert "Antigravity subscription" not in admin_js
    assert "Admin OAuth / API key" in admin_js


def test_portal_makita_ui_chassis_versioned_assets_and_contract(tmp_path: Path) -> None:
    import base64
    import hashlib
    import re

    from toolbox_core.testing import assert_toolbox_app_contract
    from toolbox_core.ui import get_ui_version_hash

    repo_root = Path(__file__).resolve().parents[1]
    portal_dir = repo_root / "portal"
    static_dir = portal_dir / "static"

    # Cloud Run Dockerfile bundles toolbox-core cleanly
    dockerfile = (repo_root / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY packages/toolbox-core ./packages/toolbox-core" in dockerfile
    assert "pip install --no-cache-dir ./packages/toolbox-core" in dockerfile

    # Full shared UI chassis contract (zero manual ?v=, zero raw chrome glyphs, iOS anti-zoom, etc.)
    assert_toolbox_app_contract(
        portal_dir,
        app_key="portal",
        strict_ui_chassis=True,
        require_advisor=False,
        require_pwa=False,
        require_feedback=False,
        allow_manual_v=False,
    )

    # Retired BEM classes, divergent token names, and ❌ emojis are completely gone
    for asset in (*sorted(static_dir.glob("*.html")), *sorted(static_dir.glob("*.css")), *sorted(static_dir.glob("*.js"))):
        text = asset.read_text(encoding="utf-8")
        assert "❌" not in text, f"Forbidden emoji ❌ left in {asset.name}"
        for retired in (
            "btn--primary",
            "btn--danger",
            "btn--sm",
            "badge--ok",
            "badge--warn",
            "badge--danger",
            "badge--accent",
            "--surface-muted",
            "--text-muted",
            "--accent-text",
            "--warn:",
        ):
            assert retired not in text, f"Retired BEM/token {retired!r} left in {asset.name}"

    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    client = TestClient(app)
    ui_hash = get_ui_version_hash()

    for route, script_name in (
        ("/", "app.js"),
        ("/admin", "admin.js"),
        ("/feedback", "feedback.js"),
    ):
        resp = client.get(route)
        assert resp.status_code == 200
        html_text = resp.text
        assert f"/_toolbox/ui/v/{ui_hash}/tokens.css" in html_text
        assert f"/_toolbox/ui/v/{ui_hash}/base.css" in html_text
        assert f"/_toolbox/ui/v/{ui_hash}/components.css" in html_text
        assert "advisor.css" not in html_text
        assert "?v=" not in html_text

        # Inline importmap hash is whitelisted in strict Content-Security-Policy
        im_match = re.search(r'<script type="importmap">([\s\S]*?)</script>', html_text)
        assert im_match is not None, f"Missing importmap on {route}"
        expected_hash = base64.b64encode(hashlib.sha256(im_match.group(1).encode("utf-8")).digest()).decode("ascii")
        assert f"'sha256-{expected_hash}'" in resp.headers["Content-Security-Policy"]

        css_match = re.search(r'href="(/static/v/[0-9a-f]{12}/styles\.css)"', html_text)
        icon_match = re.search(r'href="(/static/v/[0-9a-f]{12}/icon\.svg)"', html_text)
        js_match = re.search(rf'src="(/static/v/[0-9a-f]{{12}}/{re.escape(script_name)})"', html_text)
        assert css_match is not None, f"Missing versioned styles.css on {route}"
        assert icon_match is not None, f"Missing versioned icon.svg on {route}"
        assert js_match is not None, f"Missing versioned {script_name} on {route}"

        css_resp = client.get(css_match.group(1))
        assert css_resp.status_code == 200
        assert "immutable" in css_resp.headers["Cache-Control"]

        icon_resp = client.get(icon_match.group(1))
        assert icon_resp.status_code == 200
        assert "image/svg+xml" in icon_resp.headers["content-type"]

        js_resp = client.get(js_match.group(1))
        assert js_resp.status_code == 200
        assert "immutable" in js_resp.headers["Cache-Control"]

    fav_resp = client.get("/favicon.ico")
    assert fav_resp.status_code == 200
    assert "image/svg+xml" in fav_resp.headers["content-type"]

    ui_js_resp = client.get(f"/_toolbox/ui/v/{ui_hash}/ui.js")
    assert ui_js_resp.status_code == 200
    assert "immutable" in ui_js_resp.headers["Cache-Control"]

    common_resp = client.get("/static/portal_common.js")
    assert common_resp.status_code == 200


def test_auth_google_requires_csrf_and_logout_matches_cookie_flags(tmp_path: Path) -> None:
    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path, public_origin="https://wake.example.com"),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    client = TestClient(app, base_url="https://wake.example.com")

    # Missing CSRF header / Origin rejected with 403
    no_csrf = client.post("/api/auth/google", json={"credential": "valid:kid@example.com"})
    assert no_csrf.status_code == 403

    # Foreign Origin rejected with 403
    bad_origin = client.post(
        "/api/auth/google",
        json={"credential": "valid:kid@example.com"},
        headers={"Origin": "https://evil.example.com"},
    )
    assert bad_origin.status_code == 403

    # Matching Origin allowed
    ok_origin = client.post(
        "/api/auth/google",
        json={"credential": "valid:kid@example.com"},
        headers={"Origin": "https://wake.example.com"},
    )
    assert ok_origin.status_code == 200

    # Logout delete_cookie mirrors Secure, HttpOnly, SameSite=lax flags
    logout = client.post("/api/auth/logout", headers=CSRF_HEADERS)
    assert logout.status_code == 200
    set_cookie = logout.headers.get("set-cookie", "").lower()
    assert "wake_hub_session=" in set_cookie
    assert "secure" in set_cookie
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie


def test_https_mode_rejects_loopback_health_url(tmp_path: Path) -> None:
    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path, public_origin="https://wake.example.com"),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    client = TestClient(app, base_url="https://wake.example.com")
    assert (
        client.post(
            "/api/auth/google",
            json={"credential": "valid:super@example.com"},
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )

    for bad_health in (
        "http://127.0.0.1:8080/healthz",
        "http://localhost:8080/healthz",
        "https://127.0.0.1/healthz",
    ):
        resp = client.put(
            "/api/admin/config",
            json={
                "apps": {
                    "study": {
                        "name": "Study Studio",
                        "url": "https://study.example.com",
                        "health_url": bad_health,
                        "admins": ["super@example.com"],
                        "members": [],
                    }
                }
            },
            headers=CSRF_HEADERS,
        )
        assert resp.status_code == 400

    # Implicit default health_url derived from loopback app url also rejected in HTTPS mode
    implicit_loopback = client.put(
        "/api/admin/config",
        json={
            "apps": {
                "study": {
                    "name": "Study Studio",
                    "url": "http://127.0.0.1:8080",
                    "admins": ["super@example.com"],
                    "members": [],
                }
            }
        },
        headers=CSRF_HEADERS,
    )
    assert implicit_loopback.status_code == 400

    # Non-loopback HTTPS health_url succeeds
    ok_resp = client.put(
        "/api/admin/config",
        json={
            "apps": {
                "study": {
                    "name": "Study Studio",
                    "url": "https://study.example.com",
                    "health_url": "https://study.example.com/healthz",
                    "admins": ["super@example.com"],
                    "members": [],
                }
            }
        },
        headers=CSRF_HEADERS,
    )
    assert ok_resp.status_code == 200


def test_invalid_gcs_expected_generation_returns_400(tmp_path: Path) -> None:
    class FakeBlob:
        def __init__(self) -> None:
            self.generation = 7
            self.payload = json.dumps(
                {
                    "version": 1,
                    "updated_at": "",
                    "updated_by": "",
                    "apps": {
                        "study": {
                            "name": "Study Studio",
                            "url": "https://study.example.com",
                            "admins": ["super@example.com"],
                            "members": [],
                        }
                    },
                }
            ).encode("utf-8")
            self.last_kwargs: dict[str, object] = {}

        def download_as_bytes(self) -> bytes:
            return self.payload

        def upload_from_string(self, data: bytes, **kwargs: object) -> None:
            self.last_kwargs = dict(kwargs)
            self.payload = data
            self.generation += 1

    fake_blob = FakeBlob()
    gcs_store = AppConfigStore(gcs_bucket="unit-test-bucket", cache_ttl_sec=0.0)
    gcs_store._get_gcs_blob = lambda: fake_blob  # type: ignore[method-assign]

    app = create_app(
        settings=_make_settings(tmp_path),
        store=gcs_store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    client = TestClient(app)
    assert (
        client.post(
            "/api/auth/google",
            json={"credential": "valid:super@example.com"},
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )

    valid_apps = {
        "study": {
            "name": "Study Studio",
            "url": "https://study.example.com",
            "admins": ["super@example.com"],
            "members": [],
        }
    }
    bad_gen = client.put(
        "/api/admin/config",
        json={"generation": "not-a-number", "apps": valid_apps},
        headers=CSRF_HEADERS,
    )
    assert bad_gen.status_code == 400
    assert "generation" in bad_gen.json()["detail"].lower()

    neg_gen = client.put(
        "/api/admin/config",
        json={"generation": "-3", "apps": valid_apps},
        headers=CSRF_HEADERS,
    )
    assert neg_gen.status_code == 400

    ok_gen = client.put(
        "/api/admin/config",
        json={"generation": "7", "apps": valid_apps},
        headers=CSRF_HEADERS,
    )
    assert ok_gen.status_code == 200
    assert fake_blob.last_kwargs.get("if_generation_match") == 7


def test_rate_limiting_on_auth_wake_and_status(tmp_path: Path) -> None:
    now = [1000.0]
    limiter = SlidingWindowRateLimiter(clock=lambda: now[0])
    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=FakeVM(status="TERMINATED"),
        google_verifier=_fake_verifier,
        rate_limiter=limiter,
        rate_limits={"auth": (2, 60.0), "wake": (2, 60.0), "status": (2, 60.0)},
    )
    client = TestClient(app)

    # /api/auth/google allows 2 calls, 3rd returns 429 with Retry-After
    assert (
        client.post(
            "/api/auth/google",
            json={"credential": "bad"},
            headers=CSRF_HEADERS,
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/auth/google",
            json={"credential": "valid:kid@example.com"},
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    throttled_auth = client.post(
        "/api/auth/google",
        json={"credential": "valid:kid@example.com"},
        headers=CSRF_HEADERS,
    )
    assert throttled_auth.status_code == 429
    assert int(throttled_auth.headers["Retry-After"]) >= 1

    # /api/status allows 2 calls, 3rd returns 429
    assert client.get("/api/status").status_code == 200
    assert client.get("/api/status").status_code == 200
    throttled_status = client.get("/api/status")
    assert throttled_status.status_code == 429
    assert int(throttled_status.headers["Retry-After"]) >= 1

    # /api/wake allows 2 calls, 3rd returns 429
    assert client.post("/api/wake", headers=CSRF_HEADERS).status_code == 200
    assert client.post("/api/wake", headers=CSRF_HEADERS).status_code == 200
    throttled_wake = client.post("/api/wake", headers=CSRF_HEADERS)
    assert throttled_wake.status_code == 429
    assert int(throttled_wake.headers["Retry-After"]) >= 1

    # Sliding window expiry unblocks requests
    now[0] += 61.0
    assert client.get("/api/status").status_code == 200
    assert client.post("/api/wake", headers=CSRF_HEADERS).status_code == 200

    # Manual reset also clears state
    app.state.rate_limiter.reset()
    assert client.get("/api/status").status_code == 200


def test_local_stores_atomic_write_and_temp_cleanup_on_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    apps_path = tmp_path / "apps.json"
    fb_path = tmp_path / "feedback.json"
    app_store = AppConfigStore(local_path=apps_path, cache_ttl_sec=0.0)
    fb_store = FeedbackStore(local_path=fb_path, cache_ttl_sec=0.0)

    def _boom_replace(_src: object, _dst: object) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr(os, "replace", _boom_replace)

    with pytest.raises(OSError, match="simulated replace failure"):
        app_store.save(
            updated_by="super@example.com",
            apps={
                "study": {
                    "name": "Study Studio",
                    "url": "https://study.example.com",
                    "admins": ["super@example.com"],
                    "members": [],
                }
            },
        )
    assert list(tmp_path.glob("*.tmp")) == []

    with pytest.raises(OSError, match="simulated replace failure"):
        fb_store.ingest_batch(
            [
                {
                    "app_key": "study",
                    "category": "bug_or_parser",
                    "title": "Atomic cleanup test",
                    "detail": "Ensure temporary file is removed on replace error.",
                }
            ]
        )
    assert list(tmp_path.glob("*.tmp")) == []
