"""Tests for Focus Lab scheduled reminders, Worker push rule sync, AI manage_reminders proposal, and Habits/Experiments UI."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.main import FOCUS_PUSH_SLOTS, build_focus_push_rules, create_focus_app
from tests.conftest import FakeCoachRunner, login_as, make_settings, make_user_client


class _FakePushClient:
    def __init__(self) -> None:
        self.configured = True
        self.slots = FOCUS_PUSH_SLOTS
        self.synced: list[dict[str, Any]] = []
        self.marked_done: list[dict[str, Any]] = []
        self.deleted: list[str] = []

    def sync_subscription(
        self,
        *,
        user_id: str | None = None,
        user_key_seed: str | None = None,
        sub: dict[str, Any],
        prefs: dict[str, Any],
        timezone: str,
        reminders: list[dict[str, Any]] | None = None,
        quiet_hours_start: str = "",
        quiet_hours_end: str = "",
    ) -> dict[str, Any]:
        self.synced.append(
            {
                "owner": user_id or user_key_seed,
                "sub": dict(sub),
                "timezone": timezone,
                "reminders": list(reminders or []),
            }
        )
        return {"ok": True}

    def delete_subscription(
        self,
        *,
        sub_id: str,
        user_id: str | None = None,
        user_key_seed: str | None = None,
    ) -> None:
        self.deleted.append(sub_id)

    def list_active_sub_ids(self, **_kwargs: Any) -> set[str] | None:
        return None

    def mark_done_safe(
        self,
        *,
        user_id: str | None = None,
        user_key_seed: str | None = None,
        slot: str,
        local_date: str,
    ) -> bool:
        self.marked_done.append(
            {
                "owner": user_id or user_key_seed,
                "slot": slot,
                "local_date": local_date,
            }
        )
        return True

    def send_test(self, **_kwargs: Any) -> dict[str, Any]:
        return {"ok": True}


def test_reminders_crud_worker_sync_and_habit_lifecycle(tmp_path: Path) -> None:
    fake_push = _FakePushClient()
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg, push_client=fake_push)

    # Unauthenticated rejected
    anon = TestClient(app)
    assert anon.get("/api/reminders").status_code == 401

    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # Subscribe a device so resyncs push merged rules to the fake Worker client
    sub_resp = client.post(
        "/api/push/subscribe",
        json={
            "endpoint": "https://push.example.com/sub/device-1",
            "p256dh": "p256dh-key",
            "auth": "auth-secret",
            "device_label": "Phone",
        },
    )
    assert sub_resp.status_code == 200, sub_resp.text
    assert len(fake_push.synced) == 1

    # Create a habit
    exp_resp = client.post(
        "/api/experiments",
        json={
            "title": "2 minutes of daylight",
            "rule_text": "Step outside or by an open window after waking up.",
            "goal": "mood",
            "effort": "low",
            "status": "playbook",
            "start_date": "2026-12-20",
        },
    )
    assert exp_resp.status_code == 200
    habit_id = exp_resp.json()["experiment"]["id"]

    # Invalid HH:MM rejected
    bad_time = client.post(
        "/api/reminders",
        json={"title": "Bad", "time_hhmm": "25:99"},
    )
    assert bad_time.status_code == 400

    # Create weekday reminder linked to the habit
    create_resp = client.post(
        "/api/reminders",
        json={
            "target_type": "habit",
            "target_id": habit_id,
            "title": "2 minutes of daylight",
            "body": "Open window or step outside right after waking.",
            "time_hhmm": "07:30",
            "days_of_week": [5, 1, 3, 2, 4],
            "skip_if_done": True,
            "upsert_by_target": True,
        },
    )
    assert create_resp.status_code == 200, create_resp.text
    rem = create_resp.json()["reminder"]
    assert rem["days_of_week"] == [1, 2, 3, 4, 5]
    assert rem["url"] == "/#tab=habits"
    assert create_resp.json()["push_synced"] is True

    # Worker sync received merged built-in evening slot + habit reminder with done_slot = habit_id
    latest_rules = fake_push.synced[-1]["reminders"]
    habit_rule = next((r for r in latest_rules if r["id"] == rem["id"].lower()), None)
    assert habit_rule is not None
    assert habit_rule["time"] == "07:30"
    assert habit_rule["days_of_week"] == [1, 2, 3, 4, 5]
    assert habit_rule["done_slot"] == habit_id.lower()
    assert habit_rule["skip_if_done"] is True

    # Upsert by target updates existing reminder instead of duplicating
    upsert_resp = client.post(
        "/api/reminders",
        json={
            "target_type": "habit",
            "target_id": habit_id,
            "title": "2 minutes of daylight",
            "time_hhmm": "07:45",
            "days_of_week": [0, 1, 2, 3, 4, 5, 6],  # all 7 normalized to []
            "upsert_by_target": True,
        },
    )
    assert upsert_resp.status_code == 200
    assert upsert_resp.json()["reminder"]["id"] == rem["id"]
    assert upsert_resp.json()["reminder"]["time_hhmm"] == "07:45"
    assert upsert_resp.json()["reminder"]["days_of_week"] == []
    assert len(upsert_resp.json()["reminders"]) == 1

    # Dashboard & export include reminders
    dash = client.get("/api/dashboard?today=2026-12-24").json()
    assert len(dash["reminders"]) == 1
    assert dash["reminders"][0]["id"] == rem["id"]
    exp_json = client.get("/api/export?format=json").json()
    assert len(exp_json["data"]["reminders"]) == 1

    # Checking off the habit triggers mark_done_safe for slot=habit_id.lower()
    ci = client.put(
        f"/api/experiments/{habit_id}/checkin",
        json={"local_date": "2026-12-24", "status": "done"},
    )
    assert ci.status_code == 200
    app.state.push_dispatcher.flush(timeout=3.0)
    assert any(
        m["slot"] == habit_id.lower() and m["local_date"] == "2026-12-24"
        for m in fake_push.marked_done
    )

    # Strict per-user isolation: user B cannot see, edit, or link user A's habit/reminder
    client_b, _ = make_user_client(app, cfg, email="son@example.com", name="Son")
    assert client_b.get("/api/reminders").json()["reminders"] == []
    assert client_b.patch(f"/api/reminders/{rem['id']}", json={"time_hhmm": "09:00"}).status_code == 404
    assert client_b.delete(f"/api/reminders/{rem['id']}").status_code == 404
    assert (
        client_b.post(
            "/api/reminders",
            json={"target_type": "habit", "target_id": habit_id, "title": "Snipe", "time_hhmm": "08:00"},
        ).status_code
        == 404
    )

    # Pausing (shelving) the habit disables its reminder and resyncs Worker
    sync_before_pause = len(fake_push.synced)
    pause = client.patch(f"/api/experiments/{habit_id}", json={"status": "shelved"})
    assert pause.status_code == 200
    assert len(fake_push.synced) == sync_before_pause + 1
    assert not any(r["id"] == rem["id"].lower() for r in fake_push.synced[-1]["reminders"])
    assert client.get("/api/reminders").json()["reminders"][0]["enabled"] is False

    # Deleting the habit deletes linked reminders
    del_resp = client.delete(f"/api/experiments/{habit_id}")
    assert del_resp.status_code == 200
    assert client.get("/api/reminders").json()["reminders"] == []


def test_build_focus_push_rules_caps_at_eight_worker_rules(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    db = app.state.runtime.db
    user = db.upsert_user(email="admin@example.com", name="Admin", picture="", role="admin")
    for idx in range(10):
        db.create_reminder(
            user["id"],
            {
                "target_type": "custom",
                "title": f"Cue {idx}",
                "time_hhmm": f"{8 + idx:02d}:00",
            },
        )
    rules = build_focus_push_rules(db, {"enabled": True, "evening_enabled": True}, user)
    assert len(rules) == 8
    assert rules[0]["id"] == "evening"


def test_advisor_manage_reminders_proposal_apply_and_undo(tmp_path: Path) -> None:
    fake_push = _FakePushClient()
    proposal_reply = (
        "Here is a quiet weekday morning cue for your daylight habit.\n\n"
        "```focus-proposal\n"
        "{\n"
        '  "title": "Morning daylight reminder (7:30 AM)",\n'
        '  "action": "manage_reminders",\n'
        '  "summary": "Sends a weekday morning nudge and skips if already done.",\n'
        '  "payload": {\n'
        '    "upsert": [\n'
        "      {\n"
        '        "target_type": "habit",\n'
        '        "title": "2 minutes of daylight",\n'
        '        "body": "Step by an open window for 2 minutes.",\n'
        '        "time_hhmm": "07:30",\n'
        '        "days_of_week": [1, 2, 3, 4, 5],\n'
        '        "skip_if_done": true,\n'
        '        "enabled": true\n'
        "      }\n"
        "    ]\n"
        "  }\n"
        "}\n"
        "```"
    )
    coach = FakeCoachRunner(proposal_reply)
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=coach, push_client=fake_push)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    client.post(
        "/api/push/subscribe",
        json={
            "endpoint": "https://push.example.com/sub/advisor-test",
            "p256dh": "k1",
            "auth": "a1",
        },
    )

    exp_resp = client.post(
        "/api/experiments",
        json={
            "title": "2 minutes of daylight",
            "rule_text": "Step outside or by an open window.",
            "status": "playbook",
            "start_date": "2026-12-20",
        },
    )
    habit_id = exp_resp.json()["experiment"]["id"]

    # Ask Advisor for a reminder plan
    thread = client.post("/api/advisor/threads", json={"title": "Reminders"}).json()["thread"]
    stream = client.post(
        "/api/advisor/stream",
        json={
            "thread_id": thread["id"],
            "message": "Set up a weekday morning reminder for my daylight habit",
            "today": "2026-12-24",
        },
    )
    assert stream.status_code == 200
    assert "manage_reminders" in coach.calls[0]["prompt"]

    # Retrieve persisted proposal and apply it
    msgs = client.get(f"/api/advisor/threads/{thread['id']}").json()["messages"]
    proposals = [p for m in msgs for p in (m.get("proposals") or [])]
    assert len(proposals) == 1
    prop_id = proposals[0]["id"]

    syncs_before = len(fake_push.synced)
    apply_resp = client.post("/api/advisor/proposals/apply", json={"proposal_id": prop_id})
    assert apply_resp.status_code == 200, apply_resp.text
    assert apply_resp.json()["ok"] is True

    # Reminder created and auto-linked by title to habit_id + synced to Worker
    rems = client.get("/api/reminders").json()["reminders"]
    assert len(rems) == 1
    assert rems[0]["target_id"] == habit_id
    assert rems[0]["time_hhmm"] == "07:30"
    assert rems[0]["days_of_week"] == [1, 2, 3, 4, 5]
    assert len(fake_push.synced) == syncs_before + 1

    # 10s compensating Undo removes it cleanly and resyncs Worker
    undo_resp = client.post("/api/advisor/proposals/undo", json={"proposal_id": prop_id})
    assert undo_resp.status_code == 200, undo_resp.text
    assert client.get("/api/reminders").json()["reminders"] == []
    assert len(fake_push.synced) == syncs_before + 2


def test_habits_cleanup_experiments_attention_and_reminder_modal_contract() -> None:
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    exp_js = (static_dir / "js" / "views" / "experiments.js").read_text(encoding="utf-8")
    styles = (static_dir / "styles.css").read_text(encoding="utf-8")

    # Habits tab has no outer wrapper header; reminders & habits shortcuts live in Customize
    assert "Practices graduated from experiments." not in html
    assert 'id="habits-heading"' not in html
    assert 'id="reminder-dialog"' in html
    assert 'id="reminder-ask-ai-btn"' in html
    assert 'id="setup-plan-reminders-btn"' in html
    assert 'id="open-add-reminder-btn"' in html
    assert 'id="daily-checkin-habits-wrap"' in html
    assert 'id="daily-checkin-habits-link"' in html

    # Experiments attention color matching (amber = needs action; partial uses accent tint)
    assert "is-needs-action" in exp_js
    assert "Ready to review" in exp_js
    assert "Check in today" in exp_js
    assert "btn-warm" in exp_js
    assert "btn-partial-active" in exp_js
    assert ".exp-active-card.is-needs-action" in styles
    assert ".btn-warm" in styles
    assert ".btn-partial-active" in styles

    # Contextual AI launchers start a fresh thread when the active thread has messages
    advisor_js = (static_dir / "js" / "advisor.js").read_text(encoding="utf-8")
    assert "await _advisorCtrl.createThread()" in advisor_js
    assert "await _advisorCtrl.send(clean)" in advisor_js

    # Daily Check-In reminder button + compact 1-line mobile reminder footer + deep-link
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    assert 'id="open-checkin-reminder-btn"' in html
    assert 'id="open-add-habit-btn"' not in html
    assert "<span>Plan</span>" in html
    assert "pendingOpenCheckin" in app_js
    assert "/#tab=log&checkin=1" in (static_dir / "js" / "views" / "setup.js").read_text(encoding="utf-8")


def test_checkin_reminder_deeplink_and_advisor_direct_habit_creation(tmp_path: Path) -> None:
    from app.main import FOCUS_PUSH_SLOTS

    evening_slot = next(s for s in FOCUS_PUSH_SLOTS if s.id == "evening")
    assert evening_slot.url == "/#tab=log&checkin=1"

    proposal_reply = (
        "Added that to your Habits.\n"
        "```focus-proposal\n"
        '{"title": "Drink water on waking", "action": "start_experiment", '
        '"summary": "Keep a full glass on your nightstand.", '
        '"payload": {"title": "Drink water on waking", "rule_text": "Drink a glass of water right after waking.", '
        '"goal": "morning", "effort": "low", "status": "playbook"}}\n'
        "```"
    )
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=FakeCoachRunner(proposal_reply))
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # Creating a checkin reminder defaults to the Daily Check-In deep-link URL
    rem = client.post(
        "/api/reminders",
        json={
            "target_type": "checkin",
            "target_id": "daily_checkin",
            "title": "Daily Check-In",
            "time_hhmm": "20:00",
        },
    ).json()["reminder"]
    assert rem["url"] == "/#tab=log&checkin=1"

    # Advisor start_experiment proposal with status='playbook' creates a Habit directly
    th = client.post("/api/advisor/threads", json={"title": "Add habit"}).json()["thread"]
    assert client.post(
        f"/api/advisor/threads/{th['id']}/chat",
        json={"message": "Add drinking water on waking as a habit", "today": "2026-12-31"},
    ).status_code == 200
    msgs = client.get(f"/api/advisor/threads/{th['id']}").json()["messages"]
    prop_id = [p for m in msgs for p in (m.get("proposals") or [])][0]["id"]
    applied = client.post("/api/advisor/proposals/apply", json={"proposal_id": prop_id})
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert body["experiment"]["status"] == "playbook"
    assert 'Added habit "Drink water on waking"' in body["summary"]



def test_daily_checkin_auto_checks_unreminded_habits_only(tmp_path: Path) -> None:
    from app.extractor import match_checkin_tags_locally, normalize_extracted_checkin_tags
    from toolbox_core.gemini_extract import ExtractionError

    class _HabitAwareExtractor:
        def __init__(self) -> None:
            self.seen_habits: list[dict[str, Any]] = []

        def extract_checkin_tags(
            self,
            *,
            text: str,
            existing_tags: list[dict[str, Any]],
            habits: list[dict[str, Any]] | None = None,
        ) -> dict[str, Any]:
            self.seen_habits = list(habits or [])
            return {
                "extracted": normalize_extracted_checkin_tags(
                    {
                        "matched_slugs": ["got_outside"],
                        "new_tags": [],
                        "completed_habit_ids": [h["id"] for h in self.seen_habits],
                        "summary": "Matched Outside and checked off daylight habit.",
                    },
                    existing_tags,
                    habits=habits,
                ),
                "model": "fake-helium",
            }

    ext = _HabitAwareExtractor()
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg, extractor=ext)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # Habit 1: NO reminder (should circle around in Daily Check-In)
    h1 = client.post(
        "/api/experiments",
        json={
            "title": "2 minutes of daylight",
            "rule_text": "Step outside after waking up.",
            "status": "playbook",
            "start_date": "2026-12-20",
        },
    ).json()["experiment"]

    # Habit 2: HAS an active reminder (should NOT be asked again in Daily Check-In)
    h2 = client.post(
        "/api/experiments",
        json={
            "title": "Evening desk reset",
            "rule_text": "Clear desk before bed.",
            "status": "playbook",
            "start_date": "2026-12-20",
        },
    ).json()["experiment"]
    client.post(
        "/api/reminders",
        json={
            "target_type": "habit",
            "target_id": h2["id"],
            "title": h2["title"],
            "time_hhmm": "21:00",
        },
    )

    resp = client.post(
        "/api/daily-checkin",
        json={
            "local_date": "2026-12-24",
            "text": "Got outside for daylight right after waking up.",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [h["id"] for h in ext.seen_habits] == [h1["id"]]
    assert [h["id"] for h in body["completed_habits"]] == [h1["id"]]

    # Verify check-in persisted for h1 only
    dash = client.get("/api/dashboard?today=2026-12-24").json()
    exp_map = {e["id"]: e for e in dash["analytics"]["experiments"]}
    assert exp_map[h1["id"]]["today_status"] == "done"
    assert exp_map[h2["id"]]["today_status"] == ""

    # Verify local fallback matches un-reminded habit and ignores negated mention
    local_pos = match_checkin_tags_locally(
        "Got some daylight this morning.",
        [],
        habits=[h1],
    )
    assert local_pos["completed_habit_ids"] == [h1["id"]]
    local_neg = match_checkin_tags_locally(
        "Didn't get any daylight today.",
        [],
        habits=[h1],
    )
    assert local_neg["completed_habit_ids"] == []
    local_after_but = match_checkin_tags_locally(
        "Didn't sleep well, but got daylight.",
        [],
        habits=[h1],
    )
    assert local_after_but["completed_habit_ids"] == [h1["id"]]

    # Verify fallback inside route also works when AI raises ExtractionError
    class _FailingExt:
        def extract_checkin_tags(self, **_kwargs: Any) -> dict[str, Any]:
            raise ExtractionError("offline", status_code=503)

    app_fb = create_focus_app(make_settings(tmp_path / "fb"), extractor=_FailingExt())
    c_fb = TestClient(app_fb)
    login_as(c_fb, cfg, "admin@example.com")
    h_fb = c_fb.post(
        "/api/experiments",
        json={"title": "2 minutes of daylight", "status": "playbook", "start_date": "2026-12-20"},
    ).json()["experiment"]
    fb_res = c_fb.post(
        "/api/daily-checkin",
        json={"local_date": "2026-12-24", "text": "Got daylight right after waking up"},
    )
    assert fb_res.status_code == 200
    assert [h["id"] for h in fb_res.json()["completed_habits"]] == [h_fb["id"]]


def test_v4_database_migrates_to_v5_reminders_table(tmp_path: Path) -> None:
    import sqlite3

    from app.db import FocusDB

    db_path = tmp_path / "legacy_v4.db"
    # Simulate an existing production Focus Lab DB already at user_version = 4 (pre-reminders)
    db_init = FocusDB(db_path)
    user = db_init.upsert_user(email="admin@example.com", name="Admin", picture="", role="admin")
    with sqlite3.connect(db_path) as conn:
        conn.execute("DROP TABLE reminders")
        conn.execute("PRAGMA user_version = 4")

    # Re-opening FocusDB must run Migration 5 and recreate reminders cleanly
    db_upgraded = FocusDB(db_path)
    with sqlite3.connect(db_path) as conn:
        ver = int(conn.execute("PRAGMA user_version").fetchone()[0])
    assert ver == 5
    assert db_upgraded.list_reminders(user["id"]) == []
    created = db_upgraded.create_reminder(
        user["id"],
        {"target_type": "custom", "title": "After upgrade", "time_hhmm": "08:00"},
    )
    assert created["title"] == "After upgrade"
