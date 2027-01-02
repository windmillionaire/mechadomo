"""Tests for Custom Trackers, Substances & One-Off Meds, and Zero-LLM Catch-Up Check-In."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from app.analytics.nudges import build_evening_push_rundown
from app.db import Database
from app.main import create_app
from app.parsers import parse_quick_local, sanitize_parsed_payload
from app.routes.deps import export_user_workspace
from tests.conftest import FakePushClient, FakeRunner, login, make_settings


def test_migration_v2_to_v3_upgrade_and_idempotency(tmp_path: Path) -> None:
    """Upgrading a v2 DB adds custom_trackers, custom_tracker_logs, and daily_checkins losslessly."""
    db_path = tmp_path / "v2_health.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE users (
                id TEXT PRIMARY KEY,
                email TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL DEFAULT '',
                picture TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL DEFAULT 'member',
                created_at TEXT NOT NULL,
                last_login_at TEXT NOT NULL
            );
            INSERT INTO users VALUES ('u1', 'u1@example.com', 'U1', '', 'admin', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            PRAGMA user_version = 2;
            """
        )
        conn.commit()
    finally:
        conn.close()

    db = Database(db_path)
    with db.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 3
        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert {"custom_trackers", "custom_tracker_logs", "daily_checkins"} <= tables

    # Seed a tracker + checkin, then re-open DB to verify migration idempotency
    trk = db.create_tracker("u1", {"label": "Energy", "input_type": "scale", "scale_max": 5, "cadence": "multi_daily"})
    db.create_tracker_log("u1", trk["id"], {"value_num": 4, "local_date": "2026-03-01", "occurred_at": "2026-03-01T09:00"})
    db.mark_daily_checkin_completed("u1", "2026-03-01")

    db2 = Database(db_path)
    assert len(db2.list_trackers("u1")) == 1
    assert len(db2.list_tracker_logs("u1")) == 1
    dc = db2.get_daily_checkin("u1", "2026-03-01")
    assert dc is not None and dc["completed_at"]


def test_custom_trackers_crud_aggregations_and_cascade(tmp_path: Path) -> None:
    """Custom tracker CRUD, daily vs multi_daily logs, all 5 aggregations, window_readings, and cascade delete."""
    cfg = make_settings(tmp_path)
    app = create_app(cfg, runner=FakeRunner())
    client = TestClient(app)
    login(client)

    today = date.today().isoformat()
    yday = (date.today() - timedelta(days=1)).isoformat()

    # Create 5 trackers covering avg, sum, max, latest, any
    t_energy = client.post(
        "/api/trackers",
        json={
            "label": "Energy",
            "input_type": "scale",
            "scale_max": 5,
            "scale_labels": {"1": "Drained", "3": "Steady", "5": "High"},
            "cadence": "multi_daily",
            "aggregation": "avg",
            "good_dir": "higher",
        },
    )
    assert t_energy.status_code == 200, t_energy.text
    tr_energy = t_energy.json()
    assert tr_energy["key"] == "energy"

    tr_water = client.post(
        "/api/trackers",
        json={"label": "Water", "input_type": "number", "unit": "oz", "cadence": "multi_daily", "aggregation": "sum"},
    ).json()
    tr_pain = client.post(
        "/api/trackers",
        json={"label": "Joint Pain", "input_type": "scale", "scale_max": 5, "cadence": "multi_daily", "aggregation": "max", "good_dir": "lower"},
    ).json()
    tr_mood = client.post(
        "/api/trackers",
        json={"label": "Evening Calm", "input_type": "scale", "scale_max": 3, "cadence": "daily", "aggregation": "latest"},
    ).json()
    tr_headache = client.post(
        "/api/trackers",
        json={"label": "Migraine Aura", "input_type": "boolean", "cadence": "as_needed", "aggregation": "any", "good_dir": "lower"},
    ).json()
    assert tr_headache["prompt_in_checkin"] is False

    # Log multiple readings for multi_daily trackers
    l1 = client.post(
        f"/api/trackers/{tr_energy['id']}/logs",
        json={"value_num": 2, "local_date": today, "occurred_at": f"{today}T09:15", "note": "Slow morning"},
    )
    assert l1.status_code == 200
    l2 = client.post(
        f"/api/trackers/{tr_energy['id']}/logs",
        json={"value_num": 4, "local_date": today, "occurred_at": f"{today}T14:30", "note": "After walk"},
    )
    assert l2.status_code == 200

    # Edit a tracker reading via PATCH /api/tracker-logs/{id}
    patched = client.patch(
        f"/api/tracker-logs/{l2.json()['id']}",
        json={"value_num": 5, "note": "Great afternoon"},
    )
    assert patched.status_code == 200
    assert patched.json()["value_num"] == 5.0
    assert patched.json()["note"] == "Great afternoon"

    # Sum aggregation (water: 16 + 24 = 40 oz)
    client.post(f"/api/trackers/{tr_water['id']}/logs", json={"value_num": 16, "local_date": today, "occurred_at": f"{today}T08:00"})
    client.post(f"/api/trackers/{tr_water['id']}/logs", json={"value_num": 24, "local_date": today, "occurred_at": f"{today}T13:00"})

    # Max aggregation (pain: 2 and 4 -> 4)
    client.post(f"/api/trackers/{tr_pain['id']}/logs", json={"value_num": 2, "local_date": today, "occurred_at": f"{today}T10:00"})
    client.post(f"/api/trackers/{tr_pain['id']}/logs", json={"value_num": 4, "local_date": today, "occurred_at": f"{today}T16:00"})

    # Daily replace_daily (evening calm: 2 replaced by 3)
    r_first = client.post(
        f"/api/trackers/{tr_mood['id']}/logs",
        json={"value_num": 2, "local_date": today, "occurred_at": f"{today}T19:00", "replace_daily": True},
    ).json()
    r_second = client.post(
        f"/api/trackers/{tr_mood['id']}/logs",
        json={"value_num": 3, "local_date": today, "occurred_at": f"{today}T20:00", "replace_daily": True},
    ).json()
    assert r_second["id"] == r_first["id"]

    # Boolean any aggregation (0 on yday, 0 + 1 on today -> 1)
    client.post(f"/api/trackers/{tr_headache['id']}/logs", json={"value_num": 0, "local_date": yday, "occurred_at": f"{yday}T12:00"})
    client.post(f"/api/trackers/{tr_headache['id']}/logs", json={"value_num": 0, "local_date": today, "occurred_at": f"{today}T09:00"})
    client.post(f"/api/trackers/{tr_headache['id']}/logs", json={"value_num": 1, "local_date": today, "occurred_at": f"{today}T15:00"})

    dash = client.get("/api/dashboard?days=14").json()
    by_key = {t["key"]: t for t in dash["custom_trackers"]}
    assert by_key["energy"]["today_value"] == 3.5  # avg(2, 5)
    assert by_key["energy"]["today_count"] == 2
    assert len(by_key["energy"]["window_readings"]) == 2
    assert by_key["water"]["today_value"] == 40.0  # sum(16, 24)
    assert by_key["joint_pain"]["today_value"] == 4.0  # max(2, 4)
    assert by_key["evening_calm"]["today_value"] == 3.0  # latest / replace_daily
    assert by_key["migraine_aura"]["today_value"] == 1.0  # any(0, 1)

    today_row = next(r for r in dash["series"] if r["date"] == today)
    assert today_row["tracker_energy"] == 3.5
    assert today_row["tracker_water"] == 40.0
    assert today_row["tracker_joint_pain"] == 4.0

    # Delete a single log, then cascade delete a tracker
    assert client.delete(f"/api/tracker-logs/{l1.json()['id']}").status_code == 200
    assert client.delete(f"/api/trackers/{tr_energy['id']}").status_code == 200
    listing = client.get("/api/trackers").json()
    assert all(t["id"] != tr_energy["id"] for t in listing["trackers"])
    assert all(lg["tracker_id"] != tr_energy["id"] for lg in listing["recent_logs"])


def test_substances_oneoff_meds_parsers_and_omni_sync(tmp_path: Path) -> None:
    """Substances, PRN/ad-hoc med events, local fast-path parsing, AI sanitization, and Omni-Log receipt replay."""
    today = date.today().isoformat()
    active_trackers = [
        {"id": "trk_e", "key": "energy", "label": "Energy", "input_type": "scale", "scale_min": 1, "scale_max": 5, "unit": "/5"},
        {"id": "trk_w", "key": "water", "label": "Water", "input_type": "number", "scale_min": 0, "scale_max": 0, "unit": "oz"},
    ]

    # 1. Local parser fast-path: substance + PRN med + active custom tracker
    p_sub = parse_quick_local("10mg THC gummy at 9pm", tz_name="UTC", active_trackers=active_trackers)
    assert len(p_sub["entries"]) == 1
    assert p_sub["entries"][0]["entry_type"] == "substance"
    assert p_sub["entries"][0]["metrics"]["dose_mg"] == 10.0

    p_prn = parse_quick_local("took 400mg ibuprofen for headache", tz_name="UTC", active_trackers=active_trackers)
    assert len(p_prn["med_events"]) == 1
    assert "ibuprofen" in p_prn["med_events"][0]["med_name"].lower()

    p_trk = parse_quick_local("Energy 4/5 after lunch", tz_name="UTC", active_trackers=active_trackers)
    assert len(p_trk["tracker_logs"]) == 1
    assert p_trk["tracker_logs"][0]["tracker_key"] == "energy"
    assert p_trk["tracker_logs"][0]["value_num"] == 4.0

    # 2. Sanitizer keeps substance metrics and clamps tracker_logs to valid range
    sanitized = sanitize_parsed_payload(
        {
            "entries": [
                {
                    "entry_type": "substance",
                    "title": "Cannabis vape",
                    "local_date": today,
                    "occurred_at": f"{today}T21:15",
                    "metrics": {"substance_name": "cannabis", "dose_mg": 5},
                }
            ],
            "tracker_logs": [
                {"tracker_key": "energy", "value_num": 9, "note": "Clamped to scale_max"},
                {"tracker_key": "unknown_key", "value_num": 3},
            ],
        },
        default_date=today,
        default_occurred_at=f"{today}T21:15",
        default_source="omni_ai",
        raw_input="Cannabis vape, energy 9",
        active_trackers=active_trackers,
    )
    assert sanitized["entries"][0]["entry_type"] == "substance"
    assert sanitized["entries"][0]["metrics"]["substance_name"] == "cannabis"
    assert len(sanitized["tracker_logs"]) == 1
    assert sanitized["tracker_logs"][0]["value_num"] == 5.0  # clamped to scale_max

    # 3. End-to-end API: Omni-Log commit + idempotent receipt replay + PRN med PATCH + frequent_entries
    fake_runner = FakeRunner(
        parse_response={
            "entries": [
                {
                    "entry_type": "substance",
                    "title": "THC gummy 5mg",
                    "local_date": today,
                    "occurred_at": f"{today}T21:00",
                    "metrics": {"substance_name": "cannabis", "dose_mg": 5},
                }
            ],
            "med_events": [
                {"med_name": "Melatonin", "dose": "3 mg", "local_date": today, "taken_at": f"{today}T22:00"}
            ],
            "tracker_logs": [{"tracker_key": "energy", "value_num": 4, "note": "Solid focus"}],
            "summary": "Logged THC gummy, Melatonin, and Energy 4/5.",
        }
    )
    cfg = make_settings(tmp_path)
    app = create_app(cfg, runner=fake_runner)
    client = TestClient(app)
    login(client)

    client.post("/api/trackers", json={"label": "Energy", "input_type": "scale", "scale_max": 5, "cadence": "multi_daily"})

    r1 = client.post(
        "/api/omni-log",
        data={"text": "had a 5mg THC gummy, took 3mg melatonin, energy 4/5", "client_id": "cid-sub-1"},
    )
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert len(b1["created"]["entries"]) == 1
    assert b1["created"]["entries"][0]["entry_type"] == "substance"
    assert len(b1["created"]["med_events"]) == 1
    assert len(b1["created"]["tracker_logs"]) == 1

    # Replay same client_id returns identical tracker_logs in receipt
    r2 = client.post(
        "/api/omni-log",
        data={"text": "had a 5mg THC gummy, took 3mg melatonin, energy 4/5", "client_id": "cid-sub-1"},
    )
    assert r2.status_code == 200
    assert r2.json()["replayed"] is True
    assert len(r2.json()["created"]["tracker_logs"]) == 1

    # Edit PRN med event via PATCH /api/med-events/{id} and list via GET /api/med-events
    med_ev_id = b1["created"]["med_events"][0]["id"]
    upd_ev = client.patch(f"/api/med-events/{med_ev_id}", json={"dose": "5 mg", "notes": "Before sleep"})
    assert upd_ev.status_code == 200
    assert upd_ev.json()["dose"] == "5 mg"
    ev_list = client.get("/api/med-events").json()["events"]
    assert any(e["id"] == med_ev_id and e["notes"] == "Before sleep" for e in ev_list)

    # Log a second ad-hoc Melatonin on yesterday so it surfaces in frequent_entries (>=2x)
    yday = (date.today() - timedelta(days=1)).isoformat()
    client.post("/api/med-events", json={"med_name": "Melatonin", "dose": "5 mg", "local_date": yday, "taken_at": f"{yday}T22:00"})
    dash = client.get("/api/dashboard?days=14").json()
    freq_labels = [f["title"].lower() for f in dash["frequent_entries"]]
    assert any("melatonin" in lbl for lbl in freq_labels)


def test_advisor_tracker_proposals_apply_and_undo(tmp_path: Path) -> None:
    """create_tracker, update_tracker, and tracker_logs inside log_checkin_items all apply & undo cleanly."""
    today = date.today().isoformat()
    proposal_reply = (
        "Let's track your energy throughout the day with a quick 1-5 scale.\n\n"
        "```health-proposal\n"
        + json.dumps(
            {
                "action": "create_tracker",
                "title": "Create Energy Tracker (1-5)",
                "summary": "Multi-daily 1-5 energy scale with daily average rollup.",
                "payload": {
                    "label": "Energy",
                    "description": "Quick check of daytime energy",
                    "input_type": "scale",
                    "scale_min": 1,
                    "scale_max": 5,
                    "scale_labels": {"1": "Drained", "2": "Low", "3": "Steady", "4": "Good", "5": "High"},
                    "cadence": "multi_daily",
                    "aggregation": "avg",
                    "good_dir": "higher",
                    "prompt_in_checkin": True,
                },
            }
        )
        + "\n```"
    )
    cfg = make_settings(tmp_path)
    app = create_app(cfg, runner=FakeRunner(advisor_text=proposal_reply))
    client = TestClient(app)
    login(client)

    th = client.post("/api/advisor/threads", json={"title": "Energy Tracker"}).json()
    stream_resp = client.post(
        "/api/advisor/stream",
        json={"thread_id": th["id"], "message": "I'd like to track my energy throughout the day"},
    )
    assert stream_resp.status_code == 200

    msgs = client.get(f"/api/advisor/threads/{th['id']}").json()["messages"]
    prop = msgs[-1]["proposals"][0]
    assert prop["action"] == "create_tracker"

    # Apply create_tracker
    ap = client.post("/api/advisor/proposals/apply", json={"proposal_id": prop["id"]})
    assert ap.status_code == 200, ap.text
    assert ap.json()["ok"] is True
    trackers = client.get("/api/trackers").json()["trackers"]
    assert len(trackers) == 1
    trk_id = trackers[0]["id"]

    # Undo create_tracker removes it cleanly
    un = client.post("/api/advisor/proposals/undo", json={"proposal_id": prop["id"]})
    assert un.status_code == 200, un.text
    assert client.get("/api/trackers").json()["trackers"] == []

    # Re-create tracker, then test update_tracker and log_checkin_items with tracker_logs + undo via direct DB proposal
    trk = client.post("/api/trackers", json={"label": "Energy", "input_type": "scale", "scale_max": 5, "cadence": "multi_daily"}).json()
    uid = app.state.db.get_user_by_email("admin@example.com")["id"]
    p_upd_id = "prop_upd_trk"
    p_log_id = "prop_log_trk"
    app.state.db.append_message(
        uid,
        th["id"],
        role="assistant",
        content="Two updates",
        proposals=[
            {
                "id": p_upd_id,
                "action": "update_tracker",
                "title": "Rename Energy -> Focus Energy",
                "summary": "Update label and pause checkin prompt",
                "status": "pending",
                "payload": {"tracker_id": trk["id"], "label": "Focus Energy", "prompt_in_checkin": False},
            },
            {
                "id": p_log_id,
                "action": "log_checkin_items",
                "title": "Log Energy 4/5",
                "summary": "Record afternoon energy",
                "status": "pending",
                "payload": {
                    "tracker_logs": [{"tracker_key": "energy", "value_num": 4, "local_date": today, "note": "Afternoon"}]
                },
            },
        ],
    )

    assert client.post("/api/advisor/proposals/apply", json={"proposal_id": p_upd_id}).status_code == 200
    assert client.get("/api/trackers").json()["trackers"][0]["label"] == "Focus Energy"
    assert client.post("/api/advisor/proposals/undo", json={"proposal_id": p_upd_id}).status_code == 200
    assert client.get("/api/trackers").json()["trackers"][0]["label"] == "Energy"

    assert client.post("/api/advisor/proposals/apply", json={"proposal_id": p_log_id}).status_code == 200
    assert len(client.get("/api/trackers").json()["recent_logs"]) == 1
    assert client.post("/api/advisor/proposals/undo", json={"proposal_id": p_log_id}).status_code == 200
    assert client.get("/api/trackers").json()["recent_logs"] == []
    assert trk_id != trk["id"]


def test_zero_llm_daily_checkin_skip_complete_and_push_rundown(tmp_path: Path) -> None:
    """Deterministic open_items (meds, trackers, 14d rhythm gaps), skip persistence, Done for Today, and push rundown."""
    cfg = make_settings(tmp_path)
    push = FakePushClient()
    app = create_app(cfg, runner=FakeRunner(), push_client=push)
    client = TestClient(app)
    login(client)

    today = date.today()
    today_s = today.isoformat()

    # Seed 5 prior days of sleep + weight so 14-day rhythm detects them as regular habits
    for d_off in range(1, 6):
        ds = (today - timedelta(days=d_off)).isoformat()
        client.post("/api/vitals", json={"vital_type": "sleep", "sleep_hours": 7.5, "local_date": ds})
        client.post("/api/vitals", json={"vital_type": "weight", "weight_lb": 172.0, "local_date": ds})

    # Add a scheduled evening med and an active daily custom tracker
    client.post("/api/meds", json={"name": "Magnesium", "dose": "200 mg", "schedule_slot": "bedtime"})
    trk = client.post("/api/trackers", json={"label": "Energy", "input_type": "scale", "scale_max": 5, "cadence": "daily"}).json()

    dash1 = client.get("/api/dashboard?days=14").json()
    ec1 = dash1["evening_checkin"]
    oi1 = dash1["today_summary"]["open_items"]
    assert ec1["completed"] is False
    assert ec1["open_count"] >= 4  # 1 med stack + 1 tracker + sleep + weight
    assert any(t["id"] == trk["id"] for t in oi1["trackers"])
    gap_keys = {g["key"] for g in oi1["routine_gaps"]}
    assert {"sleep", "weight"} <= gap_keys

    # Build evening push rundown directly and verify custom tracker + evening med appear
    rundown = build_evening_push_rundown(dash1)
    assert "energy" in rundown.lower()
    assert "magnesium" in rundown.lower()

    # Skip sleep gap + tracker, verify persisted across dashboard reloads
    sk1 = client.post("/api/daily-checkin/skip", json={"key": "gap:sleep", "skipped": True})
    assert sk1.status_code == 200
    sk2 = client.post("/api/daily-checkin/skip", json={"key": "tracker:energy", "skipped": True})
    assert sk2.status_code == 200

    dash2 = client.get("/api/dashboard?days=14").json()
    ec2 = dash2["evening_checkin"]
    oi2 = dash2["today_summary"]["open_items"]
    assert "gap:sleep" in ec2["skipped_keys"]
    assert "tracker:energy" in ec2["skipped_keys"]
    assert all(g["key"] != "sleep" for g in oi2["routine_gaps"])
    assert all(t["id"] != trk["id"] for t in oi2["trackers"])

    # Un-skip tracker, then mark Done for Today
    assert client.post("/api/daily-checkin/skip", json={"key": "tracker:energy", "skipped": False}).status_code == 200
    done = client.post("/api/daily-checkin/complete")
    assert done.status_code == 200
    assert done.json()["date"] == today_s
    assert any(m["slot"] == "evening" and m["local_date"] == today_s for m in push.marked_done)

    dash3 = client.get("/api/dashboard?days=14").json()
    assert dash3["evening_checkin"]["completed"] is True


def test_exports_correlations_workspace_and_habits_bridge(tmp_path: Path) -> None:
    """Custom trackers & substances flow into correlations, workspace CSV/JSON, /api/export, and /internal/context."""
    cfg = replace(make_settings(tmp_path), internal_context_token="test-internal-tok-trackers")
    app = create_app(cfg, runner=FakeRunner())
    client = TestClient(app)
    login(client)

    today = date.today()
    trk = client.post(
        "/api/trackers",
        json={"label": "Energy", "input_type": "scale", "scale_max": 5, "cadence": "multi_daily", "aggregation": "avg", "good_dir": "higher"},
    ).json()

    # Seed 12 days with alternating sleep & cannabis nights and matching energy readings
    for d_off in range(12):
        ds = (today - timedelta(days=11 - d_off)).isoformat()
        good_night = d_off % 2 == 0
        client.post(
            "/api/vitals",
            json={"vital_type": "sleep", "sleep_hours": 7.8 if good_night else 5.8, "local_date": ds},
        )
        client.post(
            f"/api/trackers/{trk['id']}/logs",
            json={"value_num": 5 if good_night else 2, "local_date": ds, "occurred_at": f"{ds}T13:00"},
        )
        if not good_night:
            client.post(
                "/api/entries",
                json={
                    "entry_type": "substance",
                    "title": "Cannabis 5mg",
                    "local_date": ds,
                    "occurred_at": f"{ds}T21:30",
                    "metrics": {"substance_name": "cannabis", "dose_mg": 5},
                },
            )

    # 1. Dashboard correlations include custom tracker & substance signals
    dash = client.get("/api/dashboard?days=30").json()
    corr_ids = {c["id"] for c in dash["correlations"]}
    assert "sleep_short_trk_energy" in corr_ids
    assert "sub_cannabis_sleep" in corr_ids
    assert "substance_sleep" in corr_ids

    # 2. Advisor workspace export writes custom_trackers.json & tracker_logs.csv & substance columns
    uid = app.state.db.get_user_by_email("admin@example.com")["id"]
    ws_dir, _ = export_user_workspace(app.state.db, cfg, uid, tz_name="UTC")
    assert (ws_dir / "custom_trackers.json").is_file()
    assert (ws_dir / "tracker_logs.csv").is_file()
    daily_csv = (ws_dir / "health_daily.csv").read_text(encoding="utf-8")
    assert "tracker_energy" in daily_csv
    assert "had_substance" in daily_csv

    # 3. /api/export JSON & CSV include trackers, tracker_logs, and substance entries
    exp_json = client.get("/api/export?format=json").json()
    assert len(exp_json["data"]["custom_trackers"]) == 1
    assert len(exp_json["data"]["custom_tracker_logs"]) == 12
    exp_csv = client.get("/api/export?format=csv").text
    assert "tracker_log" in exp_csv
    assert "substance" in exp_csv

    # 4. /internal/context exports tracker_energy (variable + outcome) and substance_cannabis_* + had_substance
    ctx = client.get(
        "/internal/context",
        params={"email": "admin@example.com", "days": 30},
        headers={"X-Internal-Context-Token": cfg.internal_context_token},
    )
    assert ctx.status_code == 200, ctx.text
    data = ctx.json()["data"]
    avail_fields = {f["key"]: f for f in data["available_fields"]}
    assert "tracker_energy" in avail_fields
    assert avail_fields["tracker_energy"]["category"] == "trackers"
    assert set(avail_fields["tracker_energy"]["usable_as"]) == {"variable", "outcome"}
    assert "had_substance" in avail_fields
    assert "substance_cannabis_taken" in avail_fields
    assert "substance_cannabis_time_min" in avail_fields
    assert any(m["key"] == "tracker_energy" for m in data["available_metrics"])
    assert any(r.get("tracker_energy") == 5.0 for r in data["daily_metrics"])
    assert any(r.get("substance_cannabis_taken") == 1.0 and r.get("had_substance") is True for r in data["daily_metrics"])
