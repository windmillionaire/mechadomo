"""Tests for virtual +sample workspaces, Wake Hub launch tickets, and safety guards."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_settings_routes,
)
from toolbox_core.auth import TokenSigner
from toolbox_core.config import BaseToolboxSettings
from toolbox_core.preferences import SuitePrefsDB
from toolbox_core.push import PushReminderSlot, PushStoreMixin, build_push_schema_sql, register_push_routes
from toolbox_core.sample_workspace import (
    SAMPLE_LAUNCH_KEY_FILENAME,
    SUPER_ADMINS_FILENAME,
    NonceReplayCache,
    SampleLaunchError,
    SampleScenario,
    SampleWorkspaceProvider,
    clear_sample_caches,
    derive_sample_launch_key,
    is_sample_email,
    is_sample_user,
    load_sample_launch_key,
    load_super_admins,
    make_sample_email,
    sign_sample_launch_ticket,
    verify_sample_launch_ticket,
)


class _DummyPushStore(PushStoreMixin):
    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        conn.executescript(build_push_schema_sql("user_email"))
        conn.commit()
        conn.close()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        return conn


class _DummyPushClient:
    configured = True

    def __init__(self) -> None:
        self.synced = 0

    def sync_subscription(self, **kwargs: Any) -> dict[str, Any]:
        self.synced += 1
        return {"ok": True}

    def delete_subscription(self, **kwargs: Any) -> dict[str, Any]:
        return {"ok": True}


def _make_settings(tmp_path: Path, *, allowlist_file: Path | None = None) -> BaseToolboxSettings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return BaseToolboxSettings(
        app_key="demoapp",
        app_name="Demo App",
        tagline="Demo tagline",
        env_prefix="DEMOAPP",
        origin="http://127.0.0.1:8290",
        port=8290,
        app_secret_key="s" * 48,
        google_oauth_client_id="cid",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"kid@example.com"}),
        allowlist_file=allowlist_file,
        wake_origin="https://wake.example.com",
        base_domain="",
        dev_bypass_email="admin@example.com",
        data_dir=data_dir,
        db_path=data_dir / "demo.db",
        activity_file=tmp_path / "last-active",
        vapid_public_key="BTestVapidKey",
        push_api_token="tok",
        push_worker_url="https://demoapp.example.com",
    )


def _build_demo_app(
    tmp_path: Path,
    *,
    allowlist_file: Path | None = None,
    launch_max_age: int = 60,
) -> tuple[FastAPI, dict[str, list[str]], BaseToolboxSettings]:
    clear_sample_caches()
    cfg = _make_settings(tmp_path, allowlist_file=allowlist_file)
    signer = TokenSigner(cfg.app_secret_key, cookie_name="demo_session")
    users_by_email: dict[str, dict[str, Any]] = {}
    users_by_id: dict[str, dict[str, Any]] = {}
    sample_data_store: dict[str, list[str]] = {}

    def _on_login(profile: dict[str, Any]) -> dict[str, Any]:
        email = profile["email"].strip().lower()
        existing = users_by_email.get(email)
        if existing:
            existing["role"] = profile["role"]
            existing["name"] = profile.get("name") or existing["name"]
            return dict(existing)
        uid = f"u_{len(users_by_email) + 1}"
        row = {
            "id": uid,
            "email": email,
            "name": profile.get("name") or email.split("@")[0],
            "role": profile["role"],
        }
        users_by_email[email] = row
        users_by_id[uid] = row
        return dict(row)

    def _on_auth(claims_user: dict[str, Any]) -> dict[str, Any]:
        uid = str(claims_user.get("uid") or "")
        row = users_by_id.get(uid)
        assert row is not None
        return dict(row)

    def _seed(user: dict[str, Any], scenario: str) -> dict[str, int]:
        sample_data_store[user["id"]] = [f"item:{scenario}:1", f"item:{scenario}:2"]
        return {"items": 2}

    def _reset(user: dict[str, Any]) -> dict[str, int]:
        sample_data_store[user["id"]] = []
        return {"cleared": 1}

    provider = SampleWorkspaceProvider(
        scenarios=(
            SampleScenario("rich", "Rich data", "Populated workspace"),
            SampleScenario("student", "Student preset", "Kid preset"),
        ),
        seed=_seed,
        reset=_reset,
        has_data=lambda user: bool(sample_data_store.get(user["id"])),
        default_scenario="rich",
    )

    app = FastAPI()
    prefs_db = SuitePrefsDB(tmp_path / "suite_prefs.db")
    current_user = make_current_user_dependency(
        cfg,
        signer,
        on_authenticated=_on_auth,
        allow_implicit_dev_bypass=False,
    )
    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=current_user,
        on_login=_on_login,
        suite_prefs_db=prefs_db,
        sample_provider=provider,
        sample_launch_max_age=launch_max_age,
    )

    push_store = _DummyPushStore(tmp_path / "push.db")
    push_client = _DummyPushClient()
    register_push_routes(
        app,
        settings=cfg,
        get_current_user=current_user,
        push_client=push_client,
        store=push_store,
        slots=(PushReminderSlot(id="evening", label="Evening", default_time="19:00"),),
        resolve_tz=lambda _req, _u: "UTC",
        suite_prefs_db=prefs_db,
    )
    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=current_user,
        suite_prefs_db=prefs_db,
        allow_admin_prompt_edit=True,
    )

    user_dep = Depends(current_user)

    @app.get("/api/items")
    def get_items(user: dict[str, Any] = user_dep) -> dict[str, Any]:
        return {
            "user": user,
            "is_sample": is_sample_user(user),
            "items": list(sample_data_store.get(user["id"], [])),
        }

    return app, sample_data_store, cfg


def test_sample_email_and_ticket_crypto_unit() -> None:
    assert make_sample_email("Admin@Example.com") == "admin+sample@example.com"
    assert make_sample_email("admin+tag@example.com") == "admin+tag-sample@example.com"
    assert make_sample_email("admin+sample@example.com") == "admin+sample@example.com"
    assert is_sample_email("admin+sample@example.com") is True
    assert is_sample_email("admin@example.com") is False

    key = derive_sample_launch_key("my-sync-token-123")
    assert len(key) == 64
    assert key == derive_sample_launch_key("my-sync-token-123")
    assert key != derive_sample_launch_key("other-sync-token")

    cache = NonceReplayCache(ttl_sec=60.0)
    ticket = sign_sample_launch_ticket(
        key,
        app_key="decisions",
        actor_email="admin@example.com",
        actor_name="Admin",
        role="member",
        scenario="rich",
    )
    verified = verify_sample_launch_ticket(
        key,
        ticket,
        expected_app_key="decisions",
        replay_cache=cache,
    )
    assert verified["actor"] == "admin@example.com"
    assert verified["role"] == "member"
    assert verified["scenario"] == "rich"

    # Single-use replay rejected
    with pytest.raises(SampleLaunchError, match="already been used"):
        verify_sample_launch_ticket(key, ticket, expected_app_key="decisions", replay_cache=cache)

    # Wrong app audience rejected
    ticket2 = sign_sample_launch_ticket(key, app_key="habits", actor_email="admin@example.com")
    with pytest.raises(SampleLaunchError, match="does not match"):
        verify_sample_launch_ticket(key, ticket2, expected_app_key="decisions", replay_cache=cache)

    # Expired ticket rejected (itsdangerous uses whole-second timestamps)
    ticket3 = sign_sample_launch_ticket(key, app_key="decisions", actor_email="admin@example.com")
    time.sleep(2.1)
    with pytest.raises(SampleLaunchError, match="expired"):
        verify_sample_launch_ticket(key, ticket3, expected_app_key="decisions", max_age_sec=1)


def test_wake_hub_ticket_launch_role_switch_push_and_prompt_guards(tmp_path: Path) -> None:
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / ".wake-hub").write_text("managed\n", encoding="utf-8")
    (al_dir / "demoapp.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["kid@example.com"]}),
        encoding="utf-8",
    )
    (al_dir / "otherapp.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": []}),
        encoding="utf-8",
    )
    (al_dir / SUPER_ADMINS_FILENAME).write_text(
        json.dumps({"super_admins": ["super@example.com"]}),
        encoding="utf-8",
    )
    launch_key = derive_sample_launch_key("shared-sync-secret")
    (al_dir / SAMPLE_LAUNCH_KEY_FILENAME).write_text(launch_key + "\n", encoding="utf-8")

    app, sample_data, cfg = _build_demo_app(tmp_path, allowlist_file=al_dir / "demoapp.json")
    assert load_sample_launch_key(cfg) == launch_key
    assert "super@example.com" in load_super_admins(cfg)

    client = TestClient(app, base_url="http://127.0.0.1:8290", follow_redirects=False)

    # 1. Super-admin NOT on demoapp's allowlist can still launch via Wake Hub ticket!
    ticket = sign_sample_launch_ticket(
        launch_key,
        app_key="demoapp",
        actor_email="super@example.com",
        actor_name="Super",
        role="member",
        scenario="rich",
    )
    resp = client.get(f"/api/auth/sample-launch?ticket={ticket}")
    assert resp.status_code == 303
    assert resp.headers["location"] == "/"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert resp.headers["cache-control"] == "no-store"

    # Replaying the exact same ticket is rejected
    replay = client.get(f"/api/auth/sample-launch?ticket={ticket}")
    assert replay.status_code == 403

    # Bootstrap reflects sample workspace state & simulated member role
    boot = client.get("/api/bootstrap").json()
    assert boot["authenticated"] is True
    assert boot["user"]["email"] == "super+sample@example.com"
    assert boot["user"]["role"] == "member"
    assert boot["user"]["is_admin"] is False
    assert boot["user"]["is_sample_workspace"] is True
    assert boot["user"]["actor_email"] == "super@example.com"
    assert boot["sample_workspace"]["active"] is True
    assert boot["sample_workspace"]["scenario"] == "rich"
    assert boot["suite"]["is_admin"] is False
    assert [s["key"] for s in boot["sample_workspace"]["scenarios"]] == ["rich", "student", "empty"]

    # Data was seeded
    items = client.get("/api/items").json()
    assert items["is_sample"] is True
    assert items["items"] == ["item:rich:1", "item:rich:2"]

    # Push routes are disabled/blocked in sample mode
    push_get = client.get("/api/push/settings").json()
    assert push_get["sample_disabled"] is True
    assert push_get["configured"] is False
    push_sub = client.post(
        "/api/push/subscribe",
        json={"endpoint": "https://push.example/sub", "p256dh": "a", "auth": "b"},
    )
    assert push_sub.status_code == 403

    # Flip role member -> admin (keeps existing workspace data, unlocks admin view, but STILL blocks custom prompt write!)
    sw = client.post("/api/sample-workspace/switch", json={"role": "admin"})
    assert sw.status_code == 200
    assert sw.json()["user"]["role"] == "admin"
    assert sw.json()["user"]["is_admin"] is True
    assert sw.json()["suite"]["is_admin"] is True
    assert client.get("/api/items").json()["items"] == ["item:rich:1", "item:rich:2"]

    settings_res = client.get("/api/suite/settings").json()
    assert settings_res["admin"]["custom_prompt"]["editable"] is False
    prompt_put = client.put("/api/suite/admin/custom-prompt", json={"content": "hacked"})
    assert prompt_put.status_code == 403

    # Switch scenario -> re-seeds cleanly
    sw_sc = client.post("/api/sample-workspace/switch", json={"scenario": "student"})
    assert sw_sc.status_code == 200
    assert sw_sc.json()["sample_workspace"]["scenario"] == "student"
    assert client.get("/api/items").json()["items"] == ["item:student:1", "item:student:2"]

    # Reset to empty -> clears cleanly
    rst = client.post("/api/sample-workspace/reset", json={"scenario": "empty"})
    assert rst.status_code == 200
    assert client.get("/api/items").json()["items"] == []

    # Exit for non-allowlisted super-admin clears cookie and redirects to Wake Hub
    ex = client.post("/api/sample-workspace/exit")
    assert ex.status_code == 200
    assert ex.json()["restored"] is False
    assert ex.json()["redirect"] == "https://wake.example.com"
    assert client.get("/api/bootstrap").status_code == 401


def test_in_app_enter_exit_restore_and_revocation_guard(tmp_path: Path) -> None:
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / ".wake-hub").write_text("managed\n", encoding="utf-8")
    al_file = al_dir / "demoapp.json"
    al_file.write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["kid@example.com"]}),
        encoding="utf-8",
    )
    app, _sample_data, _cfg = _build_demo_app(tmp_path, allowlist_file=al_file)
    client = TestClient(app, base_url="http://127.0.0.1:8290")

    # Member cannot see or enter sample workspace
    kid_login = client.post("/api/auth/dev", json={"email": "kid@example.com"})
    assert kid_login.status_code == 200
    assert kid_login.json().get("sample_workspace") is None
    assert client.post("/api/sample-workspace/enter", json={"role": "member"}).status_code == 403

    # Real app admin sees can_enter=True and can enter/exit back to real session
    admin_login = client.post("/api/auth/dev", json={"email": "admin@example.com"})
    assert admin_login.status_code == 200
    assert admin_login.json()["sample_workspace"]["can_enter"] is True
    assert admin_login.json()["sample_workspace"]["active"] is False

    entered = client.post("/api/sample-workspace/enter", json={"role": "member"})
    assert entered.status_code == 200
    assert entered.json()["user"]["email"] == "admin+sample@example.com"
    assert entered.json()["sample_workspace"]["active"] is True

    # Exit restores real admin session cleanly
    ex = client.post("/api/sample-workspace/exit")
    assert ex.status_code == 200
    assert ex.json()["restored"] is True
    assert ex.json()["redirect"] == "/"
    boot = client.get("/api/bootstrap").json()
    assert boot["user"]["email"] == "admin@example.com"
    assert boot["user"].get("is_sample_workspace") is not True

    # Enter again, then revoke admin from allowlist -> sample session immediately fails closed with 401
    assert client.post("/api/sample-workspace/enter", json={"role": "member"}).status_code == 200
    al_file.write_text(json.dumps({"admins": [], "members": ["kid@example.com"]}), encoding="utf-8")
    assert client.get("/api/bootstrap").status_code == 401


def test_suppress_feedback_scope_context_var() -> None:
    from toolbox_core.agent_runner import _SUPPRESS_FEEDBACK, suppress_feedback_scope

    assert _SUPPRESS_FEEDBACK.get() is False
    with suppress_feedback_scope(True):
        assert _SUPPRESS_FEEDBACK.get() is True
        with suppress_feedback_scope(False):
            assert _SUPPRESS_FEEDBACK.get() is False
        assert _SUPPRESS_FEEDBACK.get() is True
    assert _SUPPRESS_FEEDBACK.get() is False


def test_public_shares_blocked_in_sample_workspace(tmp_path: Path) -> None:
    from toolbox_core.shares import (
        ShareCard,
        SharePreview,
        ShareStoreMixin,
        build_share_schema_sql,
        register_share_routes,
    )
    from toolbox_core.sqlite import SQLiteDatabase

    class _DemoShareStore(ShareStoreMixin, SQLiteDatabase):
        def __init__(self, db_path: Path) -> None:
            super().__init__(db_path)
            with self.transaction() as conn:
                conn.executescript(build_share_schema_sql("user_email"))

    class _FakeShareClient:
        configured = True
        public_origin = "https://public.example.com"

        def __init__(self) -> None:
            self.published = 0
            self.deleted = 0

        def publish_share(self, slug: str, payload: dict[str, Any]) -> dict[str, Any]:
            self.published += 1
            return {"ok": True, "slug": slug}

        def delete_share(self, slug: str) -> bool:
            self.deleted += 1
            return True

    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / ".wake-hub").write_text("managed\n", encoding="utf-8")
    al_file = al_dir / "demoapp.json"
    al_file.write_text(
        json.dumps({"admins": ["admin@example.com"], "members": []}),
        encoding="utf-8",
    )

    app, _sample_data, cfg = _build_demo_app(tmp_path, allowlist_file=al_file)
    share_store = _DemoShareStore(tmp_path / "shares.db")
    share_client = _FakeShareClient()
    signer = TokenSigner(cfg.app_secret_key, cookie_name="demo_session")
    current_user = make_current_user_dependency(cfg, signer, allow_implicit_dev_bypass=False)

    register_share_routes(
        app,
        settings=cfg,
        get_current_user=current_user,
        share_client=share_client,
        store=share_store,
        card_builders={
            "pick": lambda _u, item_id, _opts: ShareCard(
                kind="book",
                badge="Pick",
                title=f"Item {item_id}",
            ),
        },
        preview_builders={
            "pick": lambda _u, item_id: SharePreview(
                item_type="pick",
                item_id=item_id,
                title=f"Item {item_id}",
            ),
        },
        suite_prefs_db=SuitePrefsDB(tmp_path / "suite_prefs.db"),
    )

    client = TestClient(app, base_url="http://127.0.0.1:8290")
    assert client.post("/api/auth/dev", json={"email": "admin@example.com"}).status_code == 200
    assert client.post("/api/sample-workspace/enter", json={"role": "member"}).status_code == 200

    # Settings & item preview report sample_disabled=True, configured=False
    s_resp = client.get("/api/shares/settings")
    assert s_resp.status_code == 200
    assert s_resp.json()["sample_disabled"] is True
    assert s_resp.json()["configured"] is False
    assert s_resp.json()["shares"] == []

    prev_resp = client.get("/api/shares/item/pick/item_1")
    assert prev_resp.status_code == 200
    assert prev_resp.json()["sample_disabled"] is True
    assert prev_resp.json()["configured"] is False
    assert prev_resp.json()["share"] is None

    # Publishing and revoking are rejected with 403 and never touch the share client
    pub_resp = client.post("/api/shares", json={"item_type": "pick", "item_id": "item_1"})
    assert pub_resp.status_code == 403
    del_resp = client.delete("/api/shares/abcd1234ef56")
    assert del_resp.status_code == 403
    assert share_client.published == 0
    assert share_client.deleted == 0


def test_dev_auto_sample_zero_click_bootstrap_logout_exit_and_prod_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    al_file = al_dir / "demoapp.json"
    al_file.write_text(
        json.dumps({"admins": ["admin@example.com"], "members": []}),
        encoding="utf-8",
    )

    monkeypatch.setenv("TOOLBOX_DEV_SAMPLE_SCENARIO", "default")
    monkeypatch.setenv("TOOLBOX_DEV_SAMPLE_ROLE", "member")

    app, sample_data, _cfg = _build_demo_app(tmp_path, allowlist_file=al_file)
    client = TestClient(app, base_url="http://127.0.0.1:8290")

    # 1. Zero-click bootstrap on localhost immediately provisions + seeds sample workspace and sets cookie
    boot_resp = client.get("/api/bootstrap")
    assert boot_resp.status_code == 200
    assert "demo_session" in client.cookies
    boot = boot_resp.json()
    assert boot["authenticated"] is True
    assert boot["user"]["email"] == "admin+sample@example.com"
    assert boot["user"]["role"] == "member"
    assert boot["user"]["is_sample_workspace"] is True
    assert boot["sample_workspace"]["active"] is True
    assert boot["sample_workspace"]["scenario"] == "rich"

    items = client.get("/api/items").json()
    assert items["is_sample"] is True
    assert items["items"] == ["item:rich:1", "item:rich:2"]

    # 2. Switching scenario works normally and exiting restores the real dev admin session without re-entering
    sw = client.post("/api/sample-workspace/switch", json={"scenario": "student"})
    assert sw.status_code == 200
    assert sw.json()["sample_workspace"]["scenario"] == "student"

    ex = client.post("/api/sample-workspace/exit")
    assert ex.status_code == 200
    assert ex.json()["restored"] is True
    post_exit = client.get("/api/bootstrap").json()
    assert post_exit["user"]["email"] == "admin@example.com"
    assert post_exit["user"].get("is_sample_workspace") is not True
    assert post_exit["sample_workspace"]["active"] is False

    # 3. Signing out opts out of auto-sample so the sign-in gate can still be tested, and dev login clears opt-out
    lo = client.post("/api/auth/logout")
    assert lo.status_code == 200
    assert client.get("/api/bootstrap").status_code == 401
    assert client.post("/api/auth/dev", json={"email": "admin@example.com"}).status_code == 200
    assert client.get("/api/bootstrap").status_code == 200

    # 4. Explicit scenario + admin role + unknown scenario fallback
    monkeypatch.setenv("TOOLBOX_DEV_SAMPLE_SCENARIO", "student")
    monkeypatch.setenv("TOOLBOX_DEV_SAMPLE_ROLE", "admin")
    app2, _sd2, _cfg2 = _build_demo_app(tmp_path / "case2", allowlist_file=al_file)
    c2 = TestClient(app2, base_url="http://127.0.0.1:8290")
    b2 = c2.get("/api/bootstrap").json()
    assert b2["user"]["role"] == "admin"
    assert b2["sample_workspace"]["scenario"] == "student"
    assert c2.get("/api/items").json()["items"] == ["item:student:1", "item:student:2"]

    monkeypatch.setenv("TOOLBOX_DEV_SAMPLE_SCENARIO", "nonexistent_preset")
    app3, _sd3, _cfg3 = _build_demo_app(tmp_path / "case3", allowlist_file=al_file)
    c3 = TestClient(app3, base_url="http://127.0.0.1:8290")
    b3 = c3.get("/api/bootstrap").json()
    assert b3["sample_workspace"]["scenario"] == "rich"

    # 5. Production guard: proxied requests, HTTPS/secure_cookies, or unset dev_bypass_email NEVER auto-enter
    monkeypatch.setenv("TOOLBOX_DEV_SAMPLE_SCENARIO", "rich")
    app4, _sd4, cfg4 = _build_demo_app(tmp_path / "case4", allowlist_file=al_file)
    c4 = TestClient(app4, base_url="http://127.0.0.1:8290")
    assert c4.get("/api/bootstrap", headers={"X-Forwarded-For": "203.0.113.9"}).status_code == 401

    object.__setattr__(cfg4, "origin", "https://demo.example.com")
    assert c4.get("/api/bootstrap").status_code == 401

    object.__setattr__(cfg4, "origin", "http://127.0.0.1:8290")
    object.__setattr__(cfg4, "dev_bypass_email", "")
    assert c4.get("/api/bootstrap").status_code == 401


