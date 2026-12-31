"""Unit tests for ``toolbox_core.push`` (WorkerPushClient, PushStoreMixin, dispatcher, and routes)."""

from __future__ import annotations

import hashlib
import hmac
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from toolbox_core.config import BaseToolboxSettings
from toolbox_core.preferences import SuitePrefsDB
from toolbox_core.push import (
    PushBackgroundDispatcher,
    PushClientError,
    PushReminderSlot,
    PushStoreMixin,
    WorkerPushClient,
    build_push_schema_sql,
    build_reminder_rules,
    opaque_user_key,
    register_push_routes,
    resolve_slot_default_time,
    subscription_id_for_endpoint,
)
from toolbox_core.sqlite import SQLiteDatabase


class _DemoPushDB(PushStoreMixin, SQLiteDatabase):
    push_owner_col = "user_email"

    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path)
        with self._connect() as conn:
            conn.executescript(build_push_schema_sql(self.push_owner_col))


def _make_settings(
    tmp_path: Path,
    *,
    app_key: str = "habits",
    origin: str = "https://habits.example.com",
    push_worker_url: str = "",
    push_api_token: str = "tok_test_123",
    vapid_public_key: str = "BTestVapidPublicKey1234567890",
) -> BaseToolboxSettings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return BaseToolboxSettings(
        app_key=app_key,
        app_name="Habits",
        tagline="Focus tracker",
        origin=origin,
        port=8130,
        app_secret_key="a-very-strong-test-secret-key-for-push-hmac",
        google_oauth_client_id="",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"member@example.com"}),
        allowlist_file=None,
        wake_origin="",
        base_domain="example.com",
        dev_bypass_email="",
        data_dir=data_dir,
        db_path=data_dir / f"{app_key}.db",
        activity_file=data_dir / "last-active",
        push_worker_url=push_worker_url,
        push_api_token=push_api_token,
        vapid_public_key=vapid_public_key,
    )


def test_opaque_user_key_health_compat_and_new_app() -> None:
    secret = "test-secret-key"
    expected_health = (
        "u_"
        + hmac.new(secret.encode(), b"health:usr_42", hashlib.sha256).hexdigest()[:24]
    )
    assert opaque_user_key("usr_42", secret, app_key="health") == expected_health

    expected_focus = (
        "u_"
        + hmac.new(secret.encode(), b"habits:alice@example.com", hashlib.sha256).hexdigest()[:24]
    )
    assert opaque_user_key("alice@example.com", secret, app_key="habits") == expected_focus
    assert expected_health != expected_focus

    sid = subscription_id_for_endpoint("https://fcm.googleapis.com/fcm/send/abc")
    assert sid.startswith("sub_")
    assert len(sid) == 32


def test_push_slots_and_suite_time_inheritance() -> None:
    slots = (
        PushReminderSlot(
            id="evening",
            label="Daily Focus Check-In",
            default_enabled=True,
            default_time="@suite.evening",
            title="Daily Focus Check-In",
            body="Log focus and mood.",
            url="/#tab=log",
            icon="/_toolbox/ui/push-icons/habits-evening.png",
            supports_skip_if_done=True,
        ),
        PushReminderSlot(
            id="morning",
            label="Morning Intention",
            default_enabled=False,
            default_time="@suite.morning",
            title="Morning Intention",
            body="Set today's focus.",
            url="/#tab=log",
            supports_skip_if_done=True,
            days_of_week=(1, 2, 3, 4, 5),
        ),
    )
    suite_prefs = {"reminder_morning_time": "07:15", "reminder_evening_time": "21:45"}
    assert resolve_slot_default_time(slots[0], suite_prefs) == "21:45"
    assert resolve_slot_default_time(slots[1], suite_prefs) == "07:15"

    rules = build_reminder_rules(
        slots,
        {"enabled": True, "skip_if_done": True, "slots": {"morning": {"enabled": True}}},
        app_key="habits",
        suite_prefs=suite_prefs,
    )
    assert len(rules) == 2
    assert rules[0]["id"] == "evening"
    assert rules[0]["time"] == "21:45"
    assert rules[0]["tag"] == "habits-evening"
    assert rules[0]["icon"] == "/_toolbox/ui/push-icons/habits-evening.png"
    assert rules[1]["id"] == "morning"
    assert "icon" not in rules[1]
    assert rules[1]["time"] == "07:15"
    assert rules[1]["days_of_week"] == [1, 2, 3, 4, 5]


def test_worker_push_client_origin_default_and_quiet_hours(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # HTTPS origin is used by default (matching Worker host-scoped app_key guard)
    cfg = _make_settings(tmp_path, app_key="habits", origin="https://habits.example.com")
    assert cfg.effective_push_worker_url == "https://habits.example.com"
    assert cfg.push_configured is True

    # HTTP localhost without explicit PUSH_WORKER_URL is NOT configured
    local_cfg = _make_settings(tmp_path, app_key="habits", origin="http://127.0.0.1:8130")
    assert local_cfg.effective_push_worker_url == ""
    assert local_cfg.push_configured is False

    captured: list[dict[str, Any]] = []

    class _FakeResp:
        ok = True
        status_code = 200
        text = "{}"

        def json(self) -> dict[str, Any]:
            return {"ok": True, "sub_id": "sub_123"}

    def _fake_put(url: str, headers: dict[str, str], json: dict[str, Any], timeout: float) -> _FakeResp:
        captured.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        return _FakeResp()

    monkeypatch.setattr("toolbox_core.push.requests.put", _fake_put)
    client = WorkerPushClient(cfg, app_key="habits")
    res = client.sync_subscription(
        user_key_seed="alice@example.com",
        sub={
            "sub_id": "sub_12345678",
            "endpoint": "https://fcm.googleapis.com/fcm/send/xyz",
            "p256dh": "p256",
            "auth": "auth",
            "device_label": "Pixel",
        },
        prefs={"enabled": True},
        timezone="America/Los_Angeles",
        reminders=[{"id": "evening", "enabled": True, "time": "20:30", "title": "Hi", "body": "B", "url": "/"}],
        quiet_hours_start="22:00",
        quiet_hours_end="07:00",
    )
    assert res["ok"] is True
    assert len(captured) == 1
    assert captured[0]["url"] == "https://habits.example.com/_toolbox/push/subscriptions/sub_12345678"
    body = captured[0]["json"]
    assert body["app_key"] == "habits"
    assert body["user_key"] == opaque_user_key("alice@example.com", cfg.app_secret_key, app_key="habits")
    assert body["quiet_hours_start"] == "22:00"
    assert body["quiet_hours_end"] == "07:00"
    assert body["origin"] == "https://habits.example.com"


def test_push_store_mixin_and_register_push_routes_full_flow(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path, app_key="habits", origin="https://habits.example.com")
    store = _DemoPushDB(tmp_path / "focus.db")
    prefs_db = SuitePrefsDB(tmp_path / "suite_prefs.db")
    prefs_db.update_prefs(
        "alice@example.com",
        {
            "reminder_morning_time": "08:00",
            "reminder_evening_time": "20:45",
            "quiet_hours_start": "22:30",
            "quiet_hours_end": "07:00",
        },
    )

    class _FakePushClient:
        configured = True

        def __init__(self) -> None:
            self.synced: list[dict[str, Any]] = []
            self.deleted: list[str] = []
            self.active_ids: set[str] | None = None
            self.test_calls: list[dict[str, Any]] = []

        def sync_subscription(
            self,
            *,
            user_id: str,
            sub: dict[str, Any],
            prefs: dict[str, Any],
            timezone: str,
            reminders: list[dict[str, Any]],
            quiet_hours_start: str = "",
            quiet_hours_end: str = "",
        ) -> dict[str, Any]:
            self.synced.append(
                {
                    "user_id": user_id,
                    "sub": sub,
                    "prefs": prefs,
                    "timezone": timezone,
                    "reminders": reminders,
                    "quiet_hours_start": quiet_hours_start,
                    "quiet_hours_end": quiet_hours_end,
                }
            )
            return {"ok": True}

        def list_active_sub_ids(self, *, user_id: str) -> set[str] | None:
            return self.active_ids

        def delete_subscription(self, *, sub_id: str) -> None:
            self.deleted.append(sub_id)

        def send_test(
            self,
            *,
            user_id: str,
            sub_id: str = "",
            title: str = "",
            body: str = "",
            url: str = "/",
        ) -> dict[str, Any]:
            self.test_calls.append({"user_id": user_id, "sub_id": sub_id, "title": title, "body": body, "url": url})
            return {"ok": True, "sent": 1, "results": [{"sub_id": sub_id or "s1", "ok": True}]}

    slots = (
        PushReminderSlot(
            id="evening",
            label="Daily Focus Check-In",
            default_enabled=True,
            default_time="@suite.evening",
            title="Daily Focus Check-In",
            body="Log today's focus.",
            url="/#tab=log",
        ),
        PushReminderSlot(
            id="morning",
            label="Morning Intention",
            default_enabled=False,
            default_time="@suite.morning",
            title="Morning Intention",
            body="Set focus goals.",
            url="/#tab=log",
        ),
    )

    fake_push = _FakePushClient()
    after_sync_calls: list[str] = []
    app = FastAPI()

    register_push_routes(
        app,
        settings=cfg,
        get_current_user=lambda: {"email": "alice@example.com", "role": "admin"},
        push_client=fake_push,
        store=store,
        slots=slots,
        resolve_tz=lambda req, _u: req.headers.get("x-timezone") or "America/Los_Angeles",
        on_after_sync=lambda user, tz: after_sync_calls.append(f"{user['email']}:{tz}"),
        suite_prefs_db=prefs_db,
    )
    client = TestClient(app)

    # 1. GET /api/push/settings returns both health-compatible flat keys AND generic slots
    r0 = client.get("/api/push/settings", headers={"X-Timezone": "America/New_York"})
    assert r0.status_code == 200
    d0 = r0.json()
    assert d0["supported"] is True
    assert d0["configured"] is True
    assert d0["effective_timezone"] == "America/New_York"
    assert d0["quiet_hours_start"] == "22:30"
    assert d0["quiet_hours_end"] == "07:00"
    assert d0["preferences"]["evening_enabled"] is True
    assert d0["preferences"]["evening_time"] == "20:45"
    assert d0["preferences"]["morning_enabled"] is False
    assert d0["preferences"]["morning_time"] == "08:00"
    assert d0["preferences"]["skip_if_done"] is True
    assert [s["id"] for s in d0["slots"]] == ["evening", "morning"]

    # 2. Non-HTTPS endpoint rejected
    bad_sub = client.post(
        "/api/push/subscribe",
        json={"endpoint": "http://insecure.example/sub", "p256dh": "k", "auth": "a"},
    )
    assert bad_sub.status_code == 400

    # 3. Valid subscribe syncs with quiet hours and fires on_after_sync
    ok_sub = client.post(
        "/api/push/subscribe",
        headers={"X-Timezone": "America/New_York"},
        json={
            "endpoint": "https://fcm.googleapis.com/fcm/send/dev-1",
            "p256dh": "BTestKey",
            "auth": "Auth123",
            "device_label": "Chrome Desktop",
        },
    )
    assert ok_sub.status_code == 200
    sub_id = ok_sub.json()["sub_id"]
    assert ok_sub.json()["synced"] is True
    assert len(fake_push.synced) == 1
    assert fake_push.synced[-1]["quiet_hours_start"] == "22:30"
    assert fake_push.synced[-1]["quiet_hours_end"] == "07:00"
    assert after_sync_calls == ["alice@example.com:America/New_York"]

    # 4. PUT /api/push/preferences accepts both generic slots and flat keys, rejects invalid HH:MM
    bad_pref = client.put("/api/push/preferences", json={"evening_time": "99:99"})
    assert bad_pref.status_code == 400

    ok_pref = client.put(
        "/api/push/preferences",
        json={
            "enabled": True,
            "skip_if_done": False,
            "slots": [{"id": "morning", "enabled": True, "time": "07:30"}],
        },
    )
    assert ok_pref.status_code == 200
    pd = ok_pref.json()
    assert pd["synced_count"] == 1
    assert pd["preferences"]["morning_enabled"] is True
    assert pd["preferences"]["morning_time"] == "07:30"
    assert pd["preferences"]["skip_if_done"] is False

    # 5. POST /api/push/test sends push
    test_resp = client.post("/api/push/test", json={"sub_id": sub_id})
    assert test_resp.status_code == 200
    assert test_resp.json()["ok"] is True
    assert len(fake_push.test_calls) == 1

    # 6. GET /api/push/settings prunes expired subs missing from Worker KV
    fake_push.active_ids = set()
    pruned_resp = client.get("/api/push/settings")
    assert pruned_resp.json()["pruned_expired"] == 1
    assert pruned_resp.json()["subscriptions_count"] == 0

    # 7. Test fails with 400 when no subscribed devices remain
    no_dev = client.post("/api/push/test")
    assert no_dev.status_code == 400

    # 8. Subscribe + DELETE removes locally and remotely
    sub2 = client.post(
        "/api/push/subscribe",
        json={"endpoint": "https://fcm.googleapis.com/fcm/send/dev-2", "p256dh": "k", "auth": "a"},
    ).json()["sub_id"]
    del_resp = client.delete(f"/api/push/subscribe?sub_id={sub2}")
    assert del_resp.status_code == 200
    assert del_resp.json()["removed"] == 1
    assert sub2 in fake_push.deleted


def test_push_background_dispatcher_coalesces_and_shuts_down() -> None:
    disp = PushBackgroundDispatcher(max_workers=1)
    runs: list[int] = []
    started = threading.Event()
    release = threading.Event()

    def _first() -> None:
        runs.append(1)
        started.set()
        release.wait(timeout=2.0)

    assert disp.submit_coalesced(("u", "day"), _first) is True
    assert started.wait(timeout=2.0)
    # Coalesce multiple updates while first is running into a single rerun with latest callback
    assert disp.submit_coalesced(("u", "day"), lambda: runs.append(2)) is True
    assert disp.submit_coalesced(("u", "day"), lambda: runs.append(3)) is True
    release.set()
    disp.flush(timeout=3.0)
    assert runs == [1, 3]

    disp.shutdown(wait=True)
    assert disp.is_shutdown is True
    assert disp.submit_task(lambda: None) is False
    disp.reopen()
    assert disp.is_shutdown is False
    done = threading.Event()
    assert disp.submit_task(done.set) is True
    assert done.wait(timeout=2.0)
    disp.shutdown(wait=True)


def test_worker_push_client_raises_on_unconfigured(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path, origin="http://127.0.0.1:8130", push_api_token="", vapid_public_key="")
    client = WorkerPushClient(cfg, app_key="habits")
    with pytest.raises(PushClientError) as exc_info:
        client.send_test(user_key_seed="alice@example.com")
    assert exc_info.value.status_code == 503
    assert client.mark_done_safe(user_key_seed="alice@example.com", slot="evening", local_date="2026-12-30") is False
    assert (
        client.update_daily_summary_safe(
            user_key_seed="alice@example.com",
            slot="evening",
            local_date="2026-12-30",
            body="Summary",
        )
        is False
    )
    time.sleep(0.0)
