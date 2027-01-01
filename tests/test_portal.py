from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from portal.auth import AuthError
from portal.config import Settings, load_portal_catalog, load_settings
from portal.feedback_store import FeedbackStore
from portal.main import PORTAL_EDGE_SECRET_HEADER, SlidingWindowRateLimiter, create_app
from portal.store import AppConfigStore, ConfigValidationError, ConflictError, _validate_url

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
        strict_settings_contract=False,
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
        csp = resp.headers["Content-Security-Policy"]
        assert f"'sha256-{expected_hash}'" in csp
        assert "object-src 'none'" in csp

        # Modulepreload hints appear after importmap for portal_common.js + toolbox-ui (never self-preloading entry)
        preload_match = re.search(r'<link rel="modulepreload" href="(/static/v/[0-9a-f]{12}/portal_common\.js)">', html_text)
        assert preload_match is not None, f"Missing portal_common.js modulepreload on {route}"
        assert f'<link rel="modulepreload" href="/_toolbox/ui/v/{ui_hash}/ui.js">' in html_text
        assert html_text.index('<script type="importmap">') < html_text.index('<link rel="modulepreload"')
        assert not re.search(rf'<link rel="modulepreload" href="[^"]+/{re.escape(script_name)}">', html_text)

        # GZip compression works on portal shell pages
        gz_resp = client.get(route, headers={"Accept-Encoding": "gzip"})
        assert gz_resp.status_code == 200
        assert gz_resp.headers.get("content-encoding") == "gzip"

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


def test_settings_proxy_mode_loading_and_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PORTAL_TRUSTED_PROXY_MODE", raising=False)
    monkeypatch.delenv("PORTAL_EDGE_SHARED_SECRET", raising=False)
    monkeypatch.setenv("LOCAL_CONFIG_FILE", str(tmp_path / "apps.json"))

    default_cfg = load_settings(tmp_path)
    assert default_cfg.trusted_proxy_mode == "cloud_run"
    assert default_cfg.edge_shared_secret == ""

    monkeypatch.setenv("PORTAL_TRUSTED_PROXY_MODE", "  CloudFlare ")
    monkeypatch.setenv("PORTAL_EDGE_SHARED_SECRET", "  edge-token-999  ")
    cf_cfg = load_settings(tmp_path)
    assert cf_cfg.trusted_proxy_mode == "cloudflare"
    assert cf_cfg.edge_shared_secret == "edge-token-999"

    monkeypatch.setenv("PORTAL_TRUSTED_PROXY_MODE", "direct")
    direct_cfg = load_settings(tmp_path)
    assert direct_cfg.trusted_proxy_mode == "direct"

    monkeypatch.setenv("PORTAL_TRUSTED_PROXY_MODE", "invalid_proxy")
    with pytest.raises(ValueError, match="PORTAL_TRUSTED_PROXY_MODE"):
        load_settings(tmp_path)

    with pytest.raises(ValueError, match="PORTAL_TRUSTED_PROXY_MODE"):
        _make_settings(tmp_path, trusted_proxy_mode="bogus")


def test_openapi_docs_and_redoc_are_disabled(tmp_path: Path) -> None:
    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    assert app.openapi_url is None
    assert app.docs_url is None
    assert app.redoc_url is None

    client = TestClient(app)
    assert client.get("/openapi.json").status_code == 404
    assert client.get("/docs").status_code == 404
    assert client.get("/redoc").status_code == 404


def test_cloud_run_and_direct_modes_block_spoofed_ip_rate_limit_bypass(tmp_path: Path) -> None:
    now = [1000.0]
    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path),  # default trusted_proxy_mode="cloud_run"
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
        rate_limiter=SlidingWindowRateLimiter(clock=lambda: now[0]),
        rate_limits={"auth": (2, 60.0), "auth_global": (100, 60.0)},
    )
    client = TestClient(app)

    # Attacker rotates CF-Connecting-IP and prepends leftmost X-Forwarded-For values,
    # while Google Frontend appends the real TCP peer IP as rightmost X-Forwarded-For.
    r1 = client.post(
        "/api/auth/google",
        json={"credential": "bad"},
        headers={
            **CSRF_HEADERS,
            "CF-Connecting-IP": "198.51.100.1",
            "X-Forwarded-For": "198.51.100.10, 203.0.113.50",
        },
    )
    assert r1.status_code == 403

    r2 = client.post(
        "/api/auth/google",
        json={"credential": "bad"},
        headers={
            **CSRF_HEADERS,
            "CF-Connecting-IP": "198.51.100.2",
            "X-Forwarded-For": "198.51.100.11, 203.0.113.50",
        },
    )
    assert r2.status_code == 403

    # 3rd attempt from same real rightmost XFF IP MUST be rate-limited even with fresh spoofed headers.
    r3 = client.post(
        "/api/auth/google",
        json={"credential": "valid:kid@example.com"},
        headers={
            **CSRF_HEADERS,
            "CF-Connecting-IP": "198.51.100.3",
            "X-Forwarded-For": "198.51.100.12, 203.0.113.50",
        },
    )
    assert r3.status_code == 429
    assert int(r3.headers["Retry-After"]) >= 1

    # A different real rightmost XFF IP is unaffected and succeeds.
    r_other = client.post(
        "/api/auth/google",
        json={"credential": "valid:kid@example.com"},
        headers={
            **CSRF_HEADERS,
            "CF-Connecting-IP": "198.51.100.1",
            "X-Forwarded-For": "198.51.100.10, 203.0.113.99",
        },
    )
    assert r_other.status_code == 200

    # In "direct" mode, all forwarding headers (including rightmost XFF) are ignored.
    direct_app = create_app(
        settings=_make_settings(tmp_path, trusted_proxy_mode="direct"),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
        rate_limiter=SlidingWindowRateLimiter(clock=lambda: now[0]),
        rate_limits={"auth": (1, 60.0), "auth_global": (100, 60.0)},
    )
    direct_client = TestClient(direct_app)
    assert (
        direct_client.post(
            "/api/auth/google",
            json={"credential": "bad"},
            headers={
                **CSRF_HEADERS,
                "CF-Connecting-IP": "198.51.100.1",
                "X-Forwarded-For": "203.0.113.1",
            },
        ).status_code
        == 403
    )
    assert (
        direct_client.post(
            "/api/auth/google",
            json={"credential": "valid:kid@example.com"},
            headers={
                **CSRF_HEADERS,
                "CF-Connecting-IP": "198.51.100.2",
                "X-Forwarded-For": "203.0.113.2",
            },
        ).status_code
        == 429
    )


def test_cloudflare_mode_with_and_without_edge_shared_secret(tmp_path: Path) -> None:
    now = [2000.0]
    store = _seed_store(tmp_path)

    # Without PORTAL_EDGE_SHARED_SECRET, cloudflare mode trusts CF-Connecting-IP directly.
    cf_open_app = create_app(
        settings=_make_settings(tmp_path, trusted_proxy_mode="cloudflare", edge_shared_secret=""),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
        rate_limiter=SlidingWindowRateLimiter(clock=lambda: now[0]),
        rate_limits={"auth": (1, 60.0), "auth_global": (100, 60.0)},
    )
    cf_open = TestClient(cf_open_app)
    assert (
        cf_open.post(
            "/api/auth/google",
            json={"credential": "valid:kid@example.com"},
            headers={
                **CSRF_HEADERS,
                "CF-Connecting-IP": "198.51.100.1",
                "X-Forwarded-For": "203.0.113.5",
            },
        ).status_code
        == 200
    )
    # Same CF-Connecting-IP is throttled.
    assert (
        cf_open.post(
            "/api/auth/google",
            json={"credential": "valid:kid@example.com"},
            headers={
                **CSRF_HEADERS,
                "CF-Connecting-IP": "198.51.100.1",
                "X-Forwarded-For": "203.0.113.5",
            },
        ).status_code
        == 429
    )
    # Different CF-Connecting-IP behind the same Cloudflare proxy XFF succeeds.
    assert (
        cf_open.post(
            "/api/auth/google",
            json={"credential": "valid:kid@example.com"},
            headers={
                **CSRF_HEADERS,
                "CF-Connecting-IP": "198.51.100.2",
                "X-Forwarded-For": "203.0.113.5",
            },
        ).status_code
        == 200
    )

    # With PORTAL_EDGE_SHARED_SECRET set, CF-Connecting-IP is trusted ONLY on constant-time header match.
    cf_secret_app = create_app(
        settings=_make_settings(
            tmp_path,
            trusted_proxy_mode="cloudflare",
            edge_shared_secret="edge-secret-token-42",
        ),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
        rate_limiter=SlidingWindowRateLimiter(clock=lambda: now[0]),
        rate_limits={"auth": (1, 60.0), "auth_global": (100, 60.0)},
    )
    cf_secret = TestClient(cf_secret_app)

    # Missing or wrong secret ignores CF-Connecting-IP and keys by rightmost X-Forwarded-For.
    assert (
        cf_secret.post(
            "/api/auth/google",
            json={"credential": "bad"},
            headers={
                **CSRF_HEADERS,
                "CF-Connecting-IP": "198.51.100.10",
                "X-Forwarded-For": "198.51.100.99, 203.0.113.7",
            },
        ).status_code
        == 403
    )
    assert (
        cf_secret.post(
            "/api/auth/google",
            json={"credential": "valid:kid@example.com"},
            headers={
                **CSRF_HEADERS,
                "CF-Connecting-IP": "198.51.100.11",
                "X-Forwarded-For": "198.51.100.98, 203.0.113.7",
                PORTAL_EDGE_SECRET_HEADER: "wrong-secret",
            },
        ).status_code
        == 429
    )

    # Matching secret honors CF-Connecting-IP (isolated from the untrusted 203.0.113.7 bucket).
    assert (
        cf_secret.post(
            "/api/auth/google",
            json={"credential": "valid:kid@example.com"},
            headers={
                **CSRF_HEADERS,
                "CF-Connecting-IP": "198.51.100.20",
                "X-Forwarded-For": "203.0.113.7",
                PORTAL_EDGE_SECRET_HEADER: "edge-secret-token-42",
            },
        ).status_code
        == 200
    )
    assert (
        cf_secret.post(
            "/api/auth/google",
            json={"credential": "valid:kid@example.com"},
            headers={
                **CSRF_HEADERS,
                "CF-Connecting-IP": "198.51.100.20",
                "X-Forwarded-For": "203.0.113.8",
                PORTAL_EDGE_SECRET_HEADER: "edge-secret-token-42",
            },
        ).status_code
        == 429
    )
    assert (
        cf_secret.post(
            "/api/auth/google",
            json={"credential": "valid:kid@example.com"},
            headers={
                **CSRF_HEADERS,
                "CF-Connecting-IP": "198.51.100.21",
                "X-Forwarded-For": "203.0.113.7",
                PORTAL_EDGE_SECRET_HEADER: "edge-secret-token-42",
            },
        ).status_code
        == 200
    )


def test_auth_google_global_safety_cap_prevents_distributed_eviction(tmp_path: Path) -> None:
    now = [3000.0]
    verifier_calls = 0

    def counting_verifier(credential: str, client_id: str) -> dict[str, str]:
        nonlocal verifier_calls
        verifier_calls += 1
        return _fake_verifier(credential, client_id)

    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=FakeVM(),
        google_verifier=counting_verifier,
        rate_limiter=SlidingWindowRateLimiter(clock=lambda: now[0], max_keys=64),
        rate_limits={"auth": (2, 60.0), "auth_global": (4, 60.0)},
    )
    client = TestClient(app)

    # Single-IP flood stops at per-IP limit (2) and does NOT drain global slots for other IPs.
    for _ in range(2):
        assert (
            client.post(
                "/api/auth/google",
                json={"credential": "valid:kid@example.com"},
                headers={**CSRF_HEADERS, "X-Forwarded-For": "203.0.113.1"},
            ).status_code
            == 200
        )
    for _ in range(5):
        assert (
            client.post(
                "/api/auth/google",
                json={"credential": "valid:kid@example.com"},
                headers={**CSRF_HEADERS, "X-Forwarded-For": "203.0.113.1"},
            ).status_code
            == 429
        )

    # Two more distinct IPs fill the remaining global slots (4/4).
    for ip in ("203.0.113.2", "203.0.113.3"):
        assert (
            client.post(
                "/api/auth/google",
                json={"credential": "valid:kid@example.com"},
                headers={**CSRF_HEADERS, "X-Forwarded-For": ip},
            ).status_code
            == 200
        )
    assert verifier_calls == 4

    # Distributed flood across 80 unique IPs (> max_keys=64) cannot evict or bypass auth_global.
    for i in range(10, 90):
        resp = client.post(
            "/api/auth/google",
            json={"credential": "valid:kid@example.com"},
            headers={**CSRF_HEADERS, "X-Forwarded-For": f"198.51.100.{i}"},
        )
        assert resp.status_code == 429
        assert int(resp.headers["Retry-After"]) >= 1
    assert verifier_calls == 4

    # Window expiry restores access.
    now[0] += 61.0
    assert (
        client.post(
            "/api/auth/google",
            json={"credential": "valid:kid@example.com"},
            headers={**CSRF_HEADERS, "X-Forwarded-For": "203.0.113.200"},
        ).status_code
        == 200
    )

    # Reset clears both per-IP and global lockout state.
    for ip in ("203.0.113.201", "203.0.113.202", "203.0.113.203"):
        assert (
            client.post(
                "/api/auth/google",
                json={"credential": "valid:kid@example.com"},
                headers={**CSRF_HEADERS, "X-Forwarded-For": ip},
            ).status_code
            == 200
        )
    assert (
        client.post(
            "/api/auth/google",
            json={"credential": "valid:kid@example.com"},
            headers={**CSRF_HEADERS, "X-Forwarded-For": "203.0.113.204"},
        ).status_code
        == 429
    )
    app.state.rate_limiter.reset()
    assert (
        client.post(
            "/api/auth/google",
            json={"credential": "valid:kid@example.com"},
            headers={**CSRF_HEADERS, "X-Forwarded-For": "203.0.113.204"},
        ).status_code
        == 200
    )


def test_internal_endpoints_failed_auth_rate_limiting(tmp_path: Path) -> None:
    now = [4000.0]
    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
        rate_limiter=SlidingWindowRateLimiter(clock=lambda: now[0]),
        rate_limits={"internal_auth_fail": (2, 60.0)},
    )
    client = TestClient(app)
    valid_auth = {"Authorization": "Bearer sync-secret-token-123"}

    # Legitimate authenticated calls never consume the failed-auth budget.
    for _ in range(5):
        assert (
            client.get(
                "/internal/allowlists",
                headers={**valid_auth, "X-Forwarded-For": "203.0.113.10"},
            ).status_code
            == 200
        )
        assert (
            client.get(
                "/internal/feedback",
                headers={**valid_auth, "X-Forwarded-For": "203.0.113.10"},
            ).status_code
            == 200
        )

    # Failed attempts across /internal/* endpoints share one per-IP failure bucket (cloud_run rightmost XFF).
    assert (
        client.get(
            "/internal/allowlists",
            headers={
                "Authorization": "Bearer wrong-1",
                "CF-Connecting-IP": "198.51.100.1",
                "X-Forwarded-For": "198.51.100.50, 203.0.113.77",
            },
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/internal/feedback",
            json={"events": []},
            headers={
                "Authorization": "Bearer wrong-2",
                "CF-Connecting-IP": "198.51.100.2",
                "X-Forwarded-For": "198.51.100.51, 203.0.113.77",
            },
        ).status_code
        == 401
    )

    # 3rd failed attempt trips 429 even on another /internal/* route and with rotated spoofed headers.
    throttled = client.patch(
        "/internal/feedback/fb_missing",
        json={"status": "done"},
        headers={
            "Authorization": "Bearer wrong-3",
            "CF-Connecting-IP": "198.51.100.3",
            "X-Forwarded-For": "198.51.100.52, 203.0.113.77",
        },
    )
    assert throttled.status_code == 429
    assert int(throttled.headers["Retry-After"]) >= 1

    # While locked out, even a valid token from the throttled IP is blocked with 429.
    assert (
        client.get(
            "/internal/allowlists",
            headers={**valid_auth, "X-Forwarded-For": "203.0.113.77"},
        ).status_code
        == 429
    )

    # A different IP with valid credentials remains completely unaffected.
    assert (
        client.get(
            "/internal/allowlists",
            headers={**valid_auth, "X-Forwarded-For": "203.0.113.10"},
        ).status_code
        == 200
    )

    # Sliding window expiry lifts the lockout.
    now[0] += 61.0
    assert (
        client.get(
            "/internal/allowlists",
            headers={**valid_auth, "X-Forwarded-For": "203.0.113.77"},
        ).status_code
        == 200
    )


def test_gcs_config_store_releases_lock_during_slow_io_and_coalesces_refresh() -> None:
    import threading
    import time

    from google.api_core.exceptions import PreconditionFailed

    def _payload_bytes(app_name: str) -> bytes:
        return json.dumps(
            {
                "version": 1,
                "updated_at": "2026-12-30T00:00:00Z",
                "updated_by": "super@example.com",
                "apps": {
                    "study": {
                        "name": app_name,
                        "url": "https://study.example.com",
                        "admins": ["super@example.com"],
                        "members": [],
                    }
                },
            }
        ).encode("utf-8")

    class SlowFakeBlob:
        def __init__(self) -> None:
            self.generation = 1
            self.payload = _payload_bytes("Study v1")
            self.download_calls = 0
            self.download_started = threading.Event()
            self.allow_download = threading.Event()
            self.allow_download.set()
            self.upload_started = threading.Event()
            self.allow_upload = threading.Event()
            self.allow_upload.set()
            self.fail_next_upload = False

        def download_as_bytes(self) -> bytes:
            self.download_calls += 1
            self.download_started.set()
            assert self.allow_download.wait(timeout=5.0)
            return self.payload

        def upload_from_string(self, data: bytes, **kwargs: object) -> None:
            self.upload_started.set()
            assert self.allow_upload.wait(timeout=5.0)
            if self.fail_next_upload:
                self.fail_next_upload = False
                raise PreconditionFailed("generation mismatch")
            self.payload = data
            self.generation += 1

    # 1) Cold-cache single-flight coalescing: 5 concurrent callers trigger only 1 GCS download,
    #    and self._lock is NOT held while download_as_bytes() blocks.
    blob = SlowFakeBlob()
    blob.allow_download.clear()
    store = AppConfigStore(gcs_bucket="unit-test-bucket", cache_ttl_sec=30.0)
    store._get_gcs_blob = lambda: blob  # type: ignore[method-assign]

    results: list[str] = []
    errors: list[BaseException] = []
    res_lock = threading.Lock()

    def _cold_reader() -> None:
        try:
            snap = store.load()
            with res_lock:
                results.append(snap.apps["study"]["name"])
        except BaseException as exc:
            with res_lock:
                errors.append(exc)

    threads = [threading.Thread(target=_cold_reader) for _ in range(5)]
    for t in threads:
        t.start()

    assert blob.download_started.wait(timeout=2.0)
    # Give peer threads a moment to join the in-flight refresh
    time.sleep(0.05)
    assert store._lock.acquire(blocking=False), "self._lock must NOT be held during GCS download"
    store._lock.release()

    blob.allow_download.set()
    for t in threads:
        t.join(timeout=2.0)
        assert not t.is_alive()

    assert not errors
    assert results == ["Study v1"] * 5
    assert blob.download_calls == 1

    # 2) Warm reader returns immediately while a slow force_refresh=True download is blocked.
    blob.payload = _payload_bytes("Study v2")
    blob.generation = 2
    blob.download_started.clear()
    blob.allow_download.clear()

    refreshed: list[str] = []

    def _forced_refresh() -> None:
        refreshed.append(store.load(force_refresh=True).apps["study"]["name"])

    refresh_thread = threading.Thread(target=_forced_refresh)
    refresh_thread.start()
    assert blob.download_started.wait(timeout=2.0)

    t0 = time.monotonic()
    warm_snap = store.load(force_refresh=False)
    elapsed = time.monotonic() - t0
    assert warm_snap.apps["study"]["name"] == "Study v1"
    assert elapsed < 0.5, f"Warm load blocked behind slow force_refresh ({elapsed:.2f}s)"

    blob.allow_download.set()
    refresh_thread.join(timeout=2.0)
    assert not refresh_thread.is_alive()
    assert refreshed == ["Study v2"]
    assert store.load().apps["study"]["name"] == "Study v2"

    # 3) Warm reader returns immediately while a slow GCS save() upload is blocked.
    blob.upload_started.clear()
    blob.allow_upload.clear()
    saved_gen: list[str] = []

    def _slow_save() -> None:
        snap = store.save(
            updated_by="super@example.com",
            expected_generation="2",
            apps={
                "study": {
                    "name": "Study v3",
                    "url": "https://study.example.com",
                    "admins": ["super@example.com"],
                    "members": [],
                }
            },
        )
        saved_gen.append(snap.generation)

    save_thread = threading.Thread(target=_slow_save)
    save_thread.start()
    assert blob.upload_started.wait(timeout=2.0)

    assert store._lock.acquire(blocking=False), "self._lock must NOT be held during GCS upload"
    store._lock.release()
    t0 = time.monotonic()
    during_upload_snap = store.load()
    assert during_upload_snap.apps["study"]["name"] == "Study v2"
    assert (time.monotonic() - t0) < 0.5

    blob.allow_upload.set()
    save_thread.join(timeout=2.0)
    assert not save_thread.is_alive()
    assert saved_gen == ["3"]
    assert store.load().apps["study"]["name"] == "Study v3"

    # 4) PreconditionFailed maps cleanly to ConflictError outside lock.
    blob.fail_next_upload = True
    with pytest.raises(ConflictError):
        store.save(
            updated_by="super@example.com",
            expected_generation="3",
            apps={
                "study": {
                    "name": "Study v4",
                    "url": "https://study.example.com",
                    "admins": ["super@example.com"],
                    "members": [],
                }
            },
        )

    # 5) A failing single-flight download wakes all waiters with the error and clears in-flight state.
    err_store = AppConfigStore(gcs_bucket="unit-test-bucket", cache_ttl_sec=30.0)
    err_started = threading.Event()
    err_release = threading.Event()
    err_attempts = 0

    class FlakyBlob:
        generation = 1

        def download_as_bytes(self) -> bytes:
            nonlocal err_attempts
            err_attempts += 1
            if err_attempts == 1:
                err_started.set()
                assert err_release.wait(timeout=5.0)
                raise RuntimeError("transient gcs outage")
            return _payload_bytes("Recovered")

    flaky_blob = FlakyBlob()
    err_store._get_gcs_blob = lambda: flaky_blob  # type: ignore[method-assign]
    err_seen: list[str] = []
    err_lock = threading.Lock()

    def _expect_err() -> None:
        try:
            err_store.load()
        except RuntimeError as exc:
            with err_lock:
                err_seen.append(str(exc))

    err_threads = [threading.Thread(target=_expect_err) for _ in range(3)]
    for t in err_threads:
        t.start()
    assert err_started.wait(timeout=2.0)
    time.sleep(0.05)
    err_release.set()
    for t in err_threads:
        t.join(timeout=2.0)
        assert not t.is_alive()

    assert err_seen == ["transient gcs outage"] * 3
    assert err_store.load().apps["study"]["name"] == "Recovered"


def test_gcs_feedback_store_releases_lock_during_slow_io_coalesces_and_retries() -> None:
    import threading
    import time

    from google.api_core.exceptions import PreconditionFailed

    class SlowFeedbackBlob:
        def __init__(self) -> None:
            self.generation = 1
            self.payload = json.dumps({"version": 1, "updated_at": "", "items": []}).encode("utf-8")
            self.download_calls = 0
            self.upload_calls = 0
            self.download_started = threading.Event()
            self.allow_download = threading.Event()
            self.allow_download.set()
            self.upload_started = threading.Event()
            self.allow_upload = threading.Event()
            self.allow_upload.set()
            self.fail_first_upload = False

        def download_as_bytes(self) -> bytes:
            self.download_calls += 1
            self.download_started.set()
            assert self.allow_download.wait(timeout=5.0)
            return self.payload

        def upload_from_string(self, data: bytes, **kwargs: object) -> None:
            self.upload_calls += 1
            if self.fail_first_upload:
                self.fail_first_upload = False
                self.generation += 1
                raise PreconditionFailed("concurrent write")
            self.upload_started.set()
            assert self.allow_upload.wait(timeout=5.0)
            self.payload = data
            self.generation += 1

    # 1) Cold-cache single-flight coalescing & lock release during slow download.
    blob = SlowFeedbackBlob()
    blob.allow_download.clear()
    fb_store = FeedbackStore(gcs_bucket="unit-test-bucket", cache_ttl_sec=30.0)
    fb_store._get_gcs_blob = lambda: blob  # type: ignore[method-assign]

    gens: list[str] = []
    res_lock = threading.Lock()

    def _cold_reader() -> None:
        snap = fb_store.load()
        with res_lock:
            gens.append(snap.generation)

    threads = [threading.Thread(target=_cold_reader) for _ in range(4)]
    for t in threads:
        t.start()

    assert blob.download_started.wait(timeout=2.0)
    time.sleep(0.05)
    assert fb_store._lock.acquire(blocking=False), "self._lock must NOT be held during GCS download"
    fb_store._lock.release()

    blob.allow_download.set()
    for t in threads:
        t.join(timeout=2.0)
        assert not t.is_alive()

    assert gens == ["1"] * 4
    assert blob.download_calls == 1

    # 2) Warm reader returns immediately while slow force_refresh=True download is blocked.
    blob.download_started.clear()
    blob.allow_download.clear()
    refresh_thread = threading.Thread(target=lambda: fb_store.load(force_refresh=True))
    refresh_thread.start()
    assert blob.download_started.wait(timeout=2.0)

    t0 = time.monotonic()
    warm = fb_store.load(force_refresh=False)
    assert warm.generation == "1"
    assert (time.monotonic() - t0) < 0.5

    blob.allow_download.set()
    refresh_thread.join(timeout=2.0)
    assert not refresh_thread.is_alive()

    # 3) PreconditionFailed triggers retry cleanly AND warm readers are never blocked during slow GCS upload.
    blob.fail_first_upload = True
    blob.upload_started.clear()
    blob.allow_upload.clear()
    ingest_out: list[dict[str, int]] = []
    ingest_err: list[BaseException] = []

    def _ingest() -> None:
        try:
            res = fb_store.ingest_batch(
                [
                    {
                        "event_id": "ev_gcs_lock_001",
                        "app_key": "study",
                        "category": "feature_idea",
                        "title": "Non-blocking GCS feedback save",
                        "detail": "Ensure feedback store releases lock across GCS I/O.",
                    }
                ]
            )
            ingest_out.append(res)
        except BaseException as exc:
            ingest_err.append(exc)

    writer = threading.Thread(target=_ingest)
    writer.start()
    assert blob.upload_started.wait(timeout=2.0)

    assert fb_store._lock.acquire(blocking=False), "self._lock must NOT be held during GCS upload"
    fb_store._lock.release()
    t0 = time.monotonic()
    during_upload = fb_store.load()
    assert during_upload.summary_counts()["total"] == 0
    assert (time.monotonic() - t0) < 0.5

    blob.allow_upload.set()
    writer.join(timeout=2.0)
    assert not writer.is_alive()
    assert not ingest_err
    assert ingest_out == [{"accepted": 1, "merged": 0, "deduped": 0, "rejected": 0}]
    assert blob.upload_calls == 2
    assert fb_store.load().summary_counts()["total"] == 1


def test_portal_sample_launch_ticket_and_super_admins_allowlist_sync(tmp_path: Path) -> None:
    from urllib.parse import parse_qs, urlsplit

    from host.allowlist_sync import derive_sample_launch_key as host_derive
    from toolbox_core.sample_workspace import verify_sample_launch_ticket

    store = _seed_store(tmp_path)
    settings = _make_settings(tmp_path)
    app = create_app(
        settings=settings,
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    client = TestClient(app)

    # /internal/allowlists exposes super_admins for host allowlist_sync
    sync_resp = client.get(
        "/internal/allowlists",
        headers={"Authorization": f"Bearer {settings.sync_token}"},
    )
    assert sync_resp.status_code == 200
    assert sync_resp.json()["super_admins"] == ["super@example.com"]

    # Non-super-admin cannot mint a sample launch ticket
    assert (
        client.post(
            "/api/auth/google",
            json={"credential": "valid:kid@example.com"},
            headers=CSRF_HEADERS,
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/sample-launch",
            json={"app_key": "study", "role": "member"},
            headers=CSRF_HEADERS,
        ).status_code
        == 403
    )

    # Super-admin can mint a short-lived signed launch URL verifiable by host-derived key
    me = client.post(
        "/api/auth/google",
        json={"credential": "valid:super@example.com"},
        headers=CSRF_HEADERS,
    )
    assert me.status_code == 200
    assert me.json()["catalog_apps"]["decisions"]["sample_workspace"] is True
    assert me.json()["catalog_apps"]["habits"]["sample_workspace"] is True
    assert isinstance(me.json()["all_apps"], list)

    # CSRF header is enforced
    assert (
        client.post("/api/sample-launch", json={"app_key": "study", "role": "member"}).status_code
        == 403
    )

    launch = client.post(
        "/api/sample-launch",
        json={"app_key": "study", "role": "member", "scenario": "rich"},
        headers=CSRF_HEADERS,
    )
    assert launch.status_code == 200
    data = launch.json()
    assert data["ok"] is True
    parsed = urlsplit(data["launch_url"])
    assert parsed.path == "/api/auth/sample-launch"
    ticket = parse_qs(parsed.query)["ticket"][0]

    verified = verify_sample_launch_ticket(
        host_derive(settings.sync_token),
        ticket,
        expected_app_key="study",
    )
    assert verified["actor"] == "super@example.com"
    assert verified["role"] == "member"
    assert verified["scenario"] == "rich"


def test_portal_pwa_manifest_service_worker_and_feedback_share_target(tmp_path: Path) -> None:
    import re
    import subprocess

    repo_root = Path(__file__).resolve().parents[1]
    static_dir = repo_root / "portal" / "static"

    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path, hub_title="Mechadomo Hub"),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    client = TestClient(app)

    # 1. All portal HTML pages link to /manifest.json and versioned apple-touch-icon
    for route in ("/", "/admin", "/feedback"):
        page_resp = client.get(route)
        assert page_resp.status_code == 200
        assert '<link rel="manifest" href="/manifest.json">' in page_resp.text
        assert re.search(
            r'<link rel="apple-touch-icon" href="/static/v/[0-9a-f]{12}/icon-192\.png">',
            page_resp.text,
        ), f"Missing versioned apple-touch-icon on {route}"

    # /feedback includes #signin-share-note for unauthenticated share handoff
    fb_html = client.get("/feedback").text
    assert 'id="signin-share-note"' in fb_html
    assert re.search(
        r'<link rel="modulepreload" href="/static/v/[0-9a-f]{12}/share_target\.js">',
        fb_html,
    )

    # 2. /manifest.json honors hub_title, serves hashed icons, and declares Feedback share_target
    m_resp = client.get("/manifest.json")
    assert m_resp.status_code == 200
    assert "application/manifest+json" in m_resp.headers["content-type"]
    assert m_resp.headers["cache-control"] == "no-cache"
    assert m_resp.headers["x-content-type-options"] == "nosniff"
    manifest = m_resp.json()
    assert manifest["name"] == "Mechadomo Hub"
    assert manifest["short_name"] == "Mechadomo Hub"
    assert manifest["start_url"] == "/"
    assert manifest["scope"] == "/"
    assert manifest["display"] == "standalone"

    # All manifest icons & shortcut icons resolve to 200 with valid content
    icon_urls: list[tuple[str, str]] = [
        (icon["src"], icon.get("type", "")) for icon in manifest["icons"]
    ]
    for sc in manifest.get("shortcuts", []):
        for icon in sc.get("icons", []):
            icon_urls.append((icon["src"], icon.get("type", "")))
    assert any(src.endswith("/icon-192.png") for src, _ in icon_urls)
    assert any(src.endswith("/icon-512.png") for src, _ in icon_urls)
    for src, expected_type in icon_urls:
        assert src.startswith("/static/v/"), f"Expected versioned icon URL, got {src}"
        ir = client.get(src)
        assert ir.status_code == 200, f"Manifest icon {src} returned {ir.status_code}"
        assert "immutable" in ir.headers["cache-control"]
        if expected_type == "image/png":
            assert ir.content.startswith(b"\x89PNG\r\n\x1a\n")
        elif expected_type == "image/svg+xml":
            assert b"<svg" in ir.content

    st = manifest.get("share_target")
    assert isinstance(st, dict)
    assert st["action"] == "/share-target"
    assert st["method"] == "POST"
    assert st["enctype"] == "multipart/form-data"
    params = st["params"]
    assert params["title"] == "title"
    assert params["text"] == "text"
    assert params["url"] == "url"
    assert len(params["files"]) == 1
    file_spec = params["files"][0]
    assert file_spec["name"] == "screenshots"
    assert "image/*" in file_spec["accept"]
    assert ".png" in file_spec["accept"]
    assert ".jpg" in file_spec["accept"]
    assert ".svg" not in file_spec["accept"]
    assert "application/pdf" not in file_spec["accept"]

    # 3. Fallback /share-target routes redirect cleanly to /feedback (303) instead of 405/404
    post_fb = client.post("/share-target", follow_redirects=False)
    assert post_fb.status_code == 303
    assert post_fb.headers["location"] == "/feedback?share_error=sw_not_ready"

    get_fb = client.get("/share-target", follow_redirects=False)
    assert get_fb.status_code == 303
    assert get_fb.headers["location"] == "/feedback"

    # 4. /sw.js is valid JS, precaches portal shells & hashed assets, and wires share_target + cleanup
    sw_resp = client.get("/sw.js")
    assert sw_resp.status_code == 200
    assert "application/javascript" in sw_resp.headers["content-type"]
    assert sw_resp.headers.get("service-worker-allowed") == "/"
    assert "no-store" in sw_resp.headers["cache-control"]
    sw_js = sw_resp.text

    sw_tmp = tmp_path / "wake_hub_sw.js"
    sw_tmp.write_text(sw_js, encoding="utf-8")
    syntax_check = subprocess.run(
        ["node", "--check", str(sw_tmp)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert syntax_check.returncode == 0, f"Generated /sw.js failed node --check: {syntax_check.stderr}"

    sw_match = re.search(r"self\.__TOOLBOX_SW__\s*=\s*(\{[\s\S]*?\});", sw_js)
    assert sw_match is not None
    sw_cfg = json.loads(sw_match.group(1))
    assert sw_cfg["appKey"] == "wake-hub"
    extra_precache = sw_cfg["extraPrecache"]
    for shell_path in ("/", "/feedback", "/admin", "/manifest.json"):
        assert shell_path in extra_precache
    assert not any(u.endswith("/sw-extra.js") for u in extra_precache)
    for asset in sorted(static_dir.glob("*")):
        if asset.is_file() and asset.suffix in {".js", ".css", ".svg", ".png"} and asset.name != "sw-extra.js":
            assert any(u.endswith("/" + asset.name) for u in extra_precache), (
                f"{asset.name} missing from /sw.js extraPrecache"
            )
    for url in extra_precache:
        assert client.get(url).status_code == 200, f"Precached asset failed: {url}"

    assert 'const SHARE_CACHE = "wake-hub-share-v1"' in sw_js
    assert "extraKeepCaches = [SHARE_CACHE]" in sw_js
    assert "caches.delete(SHARE_CACHE)" in sw_js
    assert 'req.method === "POST" && url.pathname === "/share-target"' in sw_js
    assert "isCrossSiteShareAttempt" in sw_js
    assert "image/svg+xml" in sw_js

    # 5. Client code registers /sw.js, purges only share/data caches on sign-out, and never auto-submits shares
    common_js = (static_dir / "portal_common.js").read_text(encoding="utf-8")
    fb_js = (static_dir / "feedback.js").read_text(encoding="utf-8")
    assert 'navigator.serviceWorker.register("/sw.js"' in common_js
    assert 'dataCachePrefix: "wake-hub-share-"' in common_js
    drain_src = fb_js[fb_js.index("async function drainPendingShares") :].split("function makeBadge")[0]
    assert "openAddIssueDialog" in drain_src
    assert 'apiFetch("/api/admin/feedback"' not in drain_src

    # 6. Execute /sw.js share-target fetch handler & share_target.js helpers in Node.js
    from toolbox_core.ui import UI_STATIC_DIR

    sw_runtime_path = UI_STATIC_DIR / "sw-runtime.js"
    share_target_mod = static_dir / "share_target.js"
    harness = tmp_path / "test_sw_share.mjs"
    harness.write_text(
        f"""
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
import {{
  SHARE_CACHE_NAME,
  combineSharedText,
  inferAppKeyFromShared,
  listPendingShares,
  loadPendingShare,
  deletePendingShare,
  clearPendingShares,
}} from {json.dumps(share_target_mod.as_uri())};

// Pure helper checks
assert.equal(combineSharedText("Spending", "Chart clips", "https://spending.example.com"), "Spending\\nChart clips\\nhttps://spending.example.com");
assert.equal(combineSharedText("https://radar.example.com", "https://radar.example.com", ""), "https://radar.example.com");
globalThis.window = {{ location: {{ hostname: "wake.example.com" }} }};
const knownApps = [
  {{ key: "spending", url: "https://spending.example.com" }},
  {{ key: "radar", url: "https://radar.example.com" }},
];
assert.equal(inferAppKeyFromShared("https://spending.example.com/chart", "", knownApps), "spending");
assert.equal(inferAppKeyFromShared("", "Look at https://radar.example.com/saved.", knownApps), "radar");
assert.equal(inferAppKeyFromShared("https://wake.example.com/admin", "", knownApps), "wake-hub");
assert.equal(inferAppKeyFromShared("https://other.example.org", "", knownApps), "");

// Mock CacheStorage shared between SW sandbox and client helpers
const cacheMap = new Map();
function makeCache(name) {{
  if (!cacheMap.has(name)) cacheMap.set(name, new Map());
  const store = cacheMap.get(name);
  const norm = (req) => {{
    const raw = typeof req === "string" ? req : req.url;
    return new URL(raw, "https://wake.example.com").href;
  }};
  return {{
    async put(req, resp) {{ store.set(norm(req), resp.clone()); }},
    async match(req) {{
      const hit = store.get(norm(req));
      return hit ? hit.clone() : undefined;
    }},
    async keys() {{ return [...store.keys()].map((u) => new Request(u)); }},
    async delete(req) {{ return store.delete(norm(req)); }},
    async add() {{}},
  }};
}}
const mockCaches = {{
  async open(name) {{ return makeCache(name); }},
  async keys() {{ return [...cacheMap.keys()]; }},
  async delete(name) {{ return cacheMap.delete(name); }},
  async match(req) {{
    for (const name of cacheMap.keys()) {{
      const hit = await makeCache(name).match(req);
      if (hit) return hit;
    }}
    return undefined;
  }},
}};
globalThis.caches = mockCaches;

// Load generated /sw.js inside an isolated VM context
const listeners = new Map();
const swScope = {{
  location: new URL("https://wake.example.com/sw.js"),
  caches: mockCaches,
  URL,
  Request,
  Response,
  Headers,
  FormData,
  File,
  Blob,
  Set,
  Map,
  Date,
  Math,
  Array,
  Object,
  String,
  Number,
  Boolean,
  JSON,
  Promise,
  AbortController,
  setTimeout,
  clearTimeout,
  encodeURIComponent,
  addEventListener(type, fn) {{
    if (!listeners.has(type)) listeners.set(type, []);
    listeners.get(type).push(fn);
  }},
  clients: {{ async claim() {{}}, async matchAll() {{ return []; }} }},
  async skipWaiting() {{}},
  importScripts() {{
    const rtCode = fs.readFileSync({json.dumps(str(sw_runtime_path))}, "utf8");
    vm.runInContext(rtCode, ctx);
  }},
}};
swScope.self = swScope;
const ctx = vm.createContext(swScope);
vm.runInContext(fs.readFileSync({json.dumps(str(sw_tmp))}, "utf8"), ctx);

async function dispatchFetch(req) {{
  let respPromise = null;
  const ev = {{
    request: req,
    respondWith(p) {{ respPromise = p; }},
  }};
  for (const fn of listeners.get("fetch") || []) {{
    fn(ev);
    if (respPromise) break;
  }}
  assert.ok(respPromise, "Expected SW fetch handler to intercept request");
  return await respPromise;
}}

function makeShareReq(formData, {{ mode = "navigate", secFetchSite = "none", referrer = "" }} = {{}}) {{
  const headers = new Headers();
  if (secFetchSite) headers.set("sec-fetch-site", secFetchSite);
  return {{
    url: "https://wake.example.com/share-target",
    method: "POST",
    mode,
    referrer,
    headers,
    async formData() {{ return formData; }},
  }};
}}

// a) Cross-site share attempt is blocked without writing to CacheStorage
const evilFd = new FormData();
evilFd.append("screenshots", new File([new Uint8Array([1, 2, 3])], "evil.png", {{ type: "image/png" }}));
const evilResp = await dispatchFetch(makeShareReq(evilFd, {{ secFetchSite: "cross-site" }}));
assert.equal(evilResp.status, 303);
assert.equal(evilResp.headers.get("location"), "https://wake.example.com/feedback");
assert.equal((await listPendingShares()).length, 0);

// b) SVG share is rejected cleanly
const svgFd = new FormData();
svgFd.append("screenshots", new File(["<svg/>"], "xss.svg", {{ type: "image/svg+xml" }}));
const svgResp = await dispatchFetch(makeShareReq(svgFd));
assert.equal(svgResp.status, 303);
assert.equal(svgResp.headers.get("location"), "https://wake.example.com/feedback?share_error=no_image");
assert.equal((await listPendingShares()).length, 0);

// c) Valid multi-screenshot share (5 images -> capped at 4 + truncated_count=1 + text/url preserved)
const okFd = new FormData();
okFd.append("title", "Mobile spacing");
okFd.append("text", "Header clips on phone");
okFd.append("url", "https://spending.example.com/");
for (let i = 0; i < 5; i += 1) {{
  okFd.append("screenshots", new File([new Uint8Array([137, 80, 78, 71, i])], `shot-${{i + 1}}.png`, {{ type: "image/png" }}));
}}
const okResp = await dispatchFetch(makeShareReq(okFd));
assert.equal(okResp.status, 303);
const loc = new URL(okResp.headers.get("location"));
assert.equal(loc.pathname, "/feedback");
const shareId = loc.searchParams.get("share_id");
assert.ok(shareId && shareId.startsWith("fbshr_"));

const metas = await listPendingShares();
assert.equal(metas.length, 1);
assert.equal(metas[0].file_count, 4);
assert.equal(metas[0].truncated_count, 1);

const loaded = await loadPendingShare(shareId);
assert.equal(loaded.files.length, 4);
assert.equal(loaded.files[0].name, "shot-1.png");
assert.equal(loaded.url, "https://spending.example.com/");
assert.equal(inferAppKeyFromShared(loaded.url, loaded.text, knownApps), "spending");

await deletePendingShare(shareId);
assert.equal((await listPendingShares()).length, 0);

// d) CLEAR_USER_CACHES message wipes SHARE_CACHE
const fd2 = new FormData();
fd2.append("screenshots", new File([new Uint8Array([1, 2, 3, 4])], "later.png", {{ type: "image/png" }}));
await dispatchFetch(makeShareReq(fd2));
assert.equal((await listPendingShares()).length, 1);
const waitPromises = [];
for (const fn of listeners.get("message") || []) {{
  fn({{ data: {{ type: "CLEAR_USER_CACHES" }}, waitUntil(p) {{ waitPromises.push(p); }} }});
}}
await Promise.all(waitPromises);
assert.equal(cacheMap.has(SHARE_CACHE_NAME), false);
await clearPendingShares();
console.log("SW_SHARE_TARGET_OK");
""",
        encoding="utf-8",
    )
    node_res = subprocess.run(
        ["node", str(harness)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert node_res.returncode == 0, f"Node SW share target harness failed:\n{node_res.stdout}\n{node_res.stderr}"
    assert "SW_SHARE_TARGET_OK" in node_res.stdout


def test_portal_google_redirect_callback_and_csrf_guards(tmp_path: Path) -> None:
    store = _seed_store(tmp_path)
    app = create_app(
        settings=_make_settings(tmp_path),
        store=store,
        vm=FakeVM(),
        google_verifier=_fake_verifier,
    )
    client = TestClient(app)

    # Disallowed third-party Origin rejected
    bad_origin = client.post(
        "/api/auth/google/redirect",
        data={"credential": "valid:super@example.com", "g_csrf_token": "tok-1"},
        headers={
            "Origin": "https://evil.example",
            "Sec-Fetch-Site": "cross-site",
            "Cookie": "g_csrf_token=tok-1",
        },
        follow_redirects=False,
    )
    assert bad_origin.status_code == 403

    # Missing g_csrf_token cookie rejected
    no_cookie = client.post(
        "/api/auth/google/redirect",
        data={"credential": "valid:super@example.com", "g_csrf_token": "tok-2"},
        headers={"Origin": "https://accounts.google.com", "Sec-Fetch-Site": "cross-site"},
        follow_redirects=False,
    )
    assert no_cookie.status_code == 403

    # Unauthorized account rejected with HTML error page
    outsider = client.post(
        "/api/auth/google/redirect",
        data={"credential": "valid:stranger@example.com", "g_csrf_token": "tok-3"},
        headers={
            "Origin": "https://accounts.google.com",
            "Sec-Fetch-Site": "cross-site",
            "Cookie": "g_csrf_token=tok-3",
        },
        follow_redirects=False,
    )
    assert outsider.status_code == 403
    assert "not on the allowlist" in outsider.text

    # Valid Google redirect POST sets portal session cookie and redirects 303 to /
    ok = client.post(
        "/api/auth/google/redirect",
        data={"credential": "valid:super@example.com", "g_csrf_token": "tok-ok"},
        headers={
            "Origin": "https://accounts.google.com",
            "Sec-Fetch-Site": "cross-site",
            "Cookie": "g_csrf_token=tok-ok",
        },
        follow_redirects=False,
    )
    assert ok.status_code == 303
    assert ok.headers["location"] == "/"

    me = client.get("/api/me")
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "super@example.com"


