"""SQLiteDatabase chassis, atomic RMW transactions, and PRAGMA user_version migration tests for Health Tracker."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.db import _SAMPLE_TABLES, Database
from toolbox_core.sqlite import SQLiteDatabase


def _table_cols(db: Database, table: str) -> set[str]:
    with db.connect() as conn:
        return {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def test_health_db_pragmas_version_and_downgrade_refusal(tmp_path: Path) -> None:
    db_path = tmp_path / "health.db"
    db = Database(db_path)
    assert isinstance(db, SQLiteDatabase)

    with db.connect() as conn:
        assert str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower() == "wal"
        assert int(conn.execute("PRAGMA synchronous;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA foreign_keys;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA busy_timeout;").fetchone()[0]) > 0
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 3
        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert {"custom_trackers", "custom_tracker_logs", "daily_checkins"} <= tables

    with db.connect() as conn:
        conn.execute("PRAGMA user_version = 99;")
    with pytest.raises(RuntimeError, match="refusing downgrade"):
        Database(db_path)


def test_health_legacy_user_version_zero_upgrade_backfill_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_health.db"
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
            CREATE TABLE user_profile (
                user_id TEXT PRIMARY KEY,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE med_regimen (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'medication',
                dose TEXT NOT NULL DEFAULT '',
                schedule_slot TEXT NOT NULL DEFAULT 'morning',
                active INTEGER NOT NULL DEFAULT 1,
                started_on TEXT NOT NULL DEFAULT '',
                ended_on TEXT NOT NULL DEFAULT '',
                change_note TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE health_entries (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                entry_type TEXT NOT NULL,
                local_date TEXT NOT NULL,
                occurred_at TEXT NOT NULL,
                title TEXT NOT NULL,
                raw_input TEXT NOT NULL DEFAULT '',
                meal_slot TEXT NOT NULL DEFAULT '',
                tags_json TEXT NOT NULL DEFAULT '[]',
                metrics_json TEXT NOT NULL DEFAULT '{}',
                confidence TEXT NOT NULL DEFAULT 'high',
                needs_review INTEGER NOT NULL DEFAULT 0,
                source TEXT NOT NULL DEFAULT 'manual',
                parse_status TEXT NOT NULL DEFAULT 'ready',
                batch_id TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE vitals (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                vital_type TEXT NOT NULL,
                local_date TEXT NOT NULL,
                recorded_at TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'manual',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE advisor_threads (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT 'Health Advisor',
                conversation_id TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE advisor_proposals (
                id TEXT PRIMARY KEY,
                thread_id TEXT NOT NULL,
                message_id TEXT NOT NULL DEFAULT '',
                user_id TEXT NOT NULL,
                action TEXT NOT NULL,
                title TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                payload_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                applied_at TEXT NOT NULL DEFAULT ''
            );
            INSERT INTO users VALUES ('u1', 'u1@example.com', 'U1', '', 'admin', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO health_entries (id, user_id, entry_type, local_date, occurred_at, title, source, created_at, updated_at)
            VALUES ('ent_sample', 'u1', 'meal', '2026-01-01', '2026-01-01T12:00:00Z', 'Demo Meal', 'sample', '2026-01-01T12:00:00Z', '2026-01-01T12:00:00Z');
            INSERT INTO health_entries (id, user_id, entry_type, local_date, occurred_at, title, source, created_at, updated_at)
            VALUES ('ent_real', 'u1', 'meal', '2026-01-02', '2026-01-02T12:00:00Z', 'Real Meal', 'manual', '2026-01-02T12:00:00Z', '2026-01-02T12:00:00Z');
            INSERT INTO vitals (id, user_id, vital_type, local_date, recorded_at, source, created_at, updated_at)
            VALUES ('vit_sample', 'u1', 'weight', '2026-01-01', '2026-01-01T08:00:00Z', 'sample', '2026-01-01T08:00:00Z', '2026-01-01T08:00:00Z');
            """
        )
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 0
        conn.commit()
    finally:
        conn.close()

    db = Database(db_path)
    assert "schedule_day" in _table_cols(db, "med_regimen")
    assert "outcome_lag_days" in _table_cols(db, "interventions")
    assert "nudge_notes_json" in _table_cols(db, "user_profile")
    assert {"kind", "checkin_date", "checkin_completed_at"} <= _table_cols(db, "advisor_threads")
    assert {"undo_payload_json", "meta_json"} <= _table_cols(db, "advisor_proposals")
    for tbl in _SAMPLE_TABLES:
        assert "is_sample" in _table_cols(db, tbl)

    with db.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 3
        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert {"custom_trackers", "custom_tracker_logs", "daily_checkins"} <= tables
        flags = {
            r["id"]: int(r["is_sample"])
            for r in conn.execute("SELECT id, is_sample FROM health_entries").fetchall()
        }
        vit_flag = int(conn.execute("SELECT is_sample FROM vitals WHERE id = 'vit_sample'").fetchone()[0])
    assert flags == {"ent_sample": 1, "ent_real": 0}
    assert vit_flag == 1

    # Fast-path idempotency: one-time backfill must not overwrite manual edits after v1.
    with db.connect() as conn:
        conn.execute("UPDATE health_entries SET is_sample = 0 WHERE id = 'ent_sample'")
    db2 = Database(db_path)
    with db2.connect() as conn:
        assert int(conn.execute("SELECT is_sample FROM health_entries WHERE id = 'ent_sample'").fetchone()[0]) == 0


def test_health_nudge_notes_rmw_transaction_atomicity(tmp_path: Path) -> None:
    db = Database(tmp_path / "health_tx.db")
    uid = db.upsert_user(email="alice@example.com", name="Alice", picture="", role="admin")["id"]
    first = db.add_nudge_note(uid, text="Log morning BP")
    assert len(db.get_profile(uid)["nudge_notes"]) == 1

    with pytest.raises(RuntimeError, match="abort"):
        with db.transaction():
            db.add_nudge_note(uid, text="Temporary note")
            assert db.delete_nudge_note(uid, first["id"]) is True
            raise RuntimeError("abort")

    notes = db.get_profile(uid)["nudge_notes"]
    assert [n["id"] for n in notes] == [first["id"]]


def test_health_advisor_store_contract(tmp_path: Path) -> None:
    from toolbox_core.advisor_store import AdvisorStoreMixin

    db = Database(tmp_path / "health_advisor.db")
    assert isinstance(db, AdvisorStoreMixin)
    u1 = db.upsert_user(email="alice@example.com", name="Alice", picture="", role="admin")["id"]
    u2 = db.upsert_user(email="bob@example.com", name="Bob", picture="", role="member")["id"]

    # Non-mutating get_thread never creates phantom rows on missing ID
    assert db.get_thread(u1, "thr_missing") is None
    assert db.list_threads(u1) == []

    th = db.create_thread(u1)
    assert db.get_or_create_thread(u1, th["id"])["id"] == th["id"]
    assert db.get_thread(u2, th["id"]) is None
    assert db.update_thread_conversation_id(u1, th["id"], "conv_h1") is True
    loaded = db.get_thread(u1, th["id"])
    assert loaded is not None and loaded["conversation_id"] == "conv_h1"

    db.append_message(u1, th["id"], role="user", content="How did evening walks affect sleep?")
    asst = db.append_message(
        u1,
        th["id"],
        role="assistant",
        content="Sleep improved by 35 minutes.",
        proposals=[{"id": "prop_h1", "action": "add_nudge", "title": "Evening Walk Nudge", "payload": {"text": "Walk after dinner"}}],
        model="gemini-helium",
    )
    assert len(db.list_messages(u1, th["id"])) == 2
    found = db.find_advisor_proposal(u1, "prop_h1")
    assert found is not None and found[0] == asst["id"]
    assert db.find_advisor_proposal(u2, "prop_h1") is None

    with pytest.raises(RuntimeError, match="abort"):
        with db.transaction():
            db.append_message(u1, th["id"], role="user", content="Rolled back")
            assert db.replace_advisor_proposal(u1, "prop_h1", {**found[1], "status": "applied"}) is True
            raise RuntimeError("abort")

    assert len(db.list_messages(u1, th["id"])) == 2
    after_rb = db.find_advisor_proposal(u1, "prop_h1")
    assert after_rb is not None and after_rb[1]["status"] == "pending"

    assert db.replace_advisor_proposal(u1, "prop_h1", {**found[1], "status": "applied"}) is True
    after_ok = db.find_advisor_proposal(u1, "prop_h1")
    assert after_ok is not None and after_ok[1]["status"] == "applied"

    db.record_usage(u1, workflow="advisor_chat", model="gemini-helium", auth_mode="api_key", usage={"input_tokens": 300, "output_tokens": 200})
    db.record_usage(u1, workflow="advisor_chat", model="gemini-helium", auth_mode="subscription", usage={"input_tokens": 900, "output_tokens": 900})
    usage = db.get_monthly_usage(u1)
    assert usage["total_tokens"] == 500 and usage["cost_usd"] > 0
    assert db.get_monthly_usage(None)["total_tokens"] == 500

    assert db.delete_thread(u2, th["id"]) is False
    assert db.delete_thread(u1, th["id"]) is True
    assert db.get_thread(u1, th["id"]) is None


def test_health_migration_v1_to_v2_trial_ledger_and_idempotency(tmp_path: Path) -> None:
    """Upgrading a pre-existing v1 DB adds med_dose_history and trial-ledger columns losslessly."""
    db_path = tmp_path / "v1_health.db"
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
            CREATE TABLE med_regimen (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'medication',
                dose TEXT NOT NULL DEFAULT '',
                schedule_slot TEXT NOT NULL DEFAULT 'morning',
                schedule_day TEXT NOT NULL DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1,
                started_on TEXT NOT NULL DEFAULT '',
                ended_on TEXT NOT NULL DEFAULT '',
                change_note TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                is_sample INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE interventions (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                title TEXT NOT NULL,
                rule_text TEXT NOT NULL,
                hypothesis TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'testing',
                target_metric TEXT NOT NULL DEFAULT 'sleep_hours',
                target_direction TEXT NOT NULL DEFAULT 'higher',
                auto_detect_rule TEXT NOT NULL DEFAULT '',
                outcome_lag_days INTEGER NOT NULL DEFAULT 0,
                start_date TEXT NOT NULL,
                planned_end_date TEXT NOT NULL,
                graduated_at TEXT NOT NULL DEFAULT '',
                archived_at TEXT NOT NULL DEFAULT '',
                baseline_days INTEGER NOT NULL DEFAULT 14,
                proven_effect_summary TEXT NOT NULL DEFAULT '',
                outcome_notes TEXT NOT NULL DEFAULT '',
                is_sample INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            INSERT INTO users VALUES ('u1', 'u1@example.com', 'U1', '', 'admin', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO med_regimen (id, user_id, name, kind, dose, schedule_slot, active, started_on, notes, created_at, updated_at)
            VALUES ('med_old', 'u1', 'Magnesium Glycinate', 'supplement', '200 mg', 'bedtime', 1, '2026-02-01', 'Before bed', '2026-02-01T00:00:00Z', '2026-02-01T00:00:00Z');
            INSERT INTO interventions (id, user_id, title, rule_text, start_date, planned_end_date, created_at, updated_at)
            VALUES ('int_old', 'u1', 'Evening Walk', 'Walk 25m', '2026-02-10', '2026-02-24', '2026-02-10T00:00:00Z', '2026-02-10T00:00:00Z');
            PRAGMA user_version = 1;
            """
        )
        conn.commit()
    finally:
        conn.close()

    db = Database(db_path)
    with db.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 3
        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert {"med_dose_history", "custom_trackers", "custom_tracker_logs", "daily_checkins"} <= tables

    assert "intended_effect" in _table_cols(db, "med_regimen")
    assert {"regimen_id", "target_biomarker"} <= _table_cols(db, "interventions")
    assert {"id", "regimen_id", "user_id", "dose", "effective_on", "change_reason", "is_sample"} <= _table_cols(
        db, "med_dose_history"
    )

    # Existing legacy rows preserved intact; recording a dose change auto-seeds legacy baseline step first
    step_res = db.record_med_dose_change(
        "u1",
        "med_old",
        dose="400 mg",
        effective_on="2026-03-01",
        change_reason="Titrated up for fewer awakenings",
    )
    assert step_res is not None
    updated_med = step_res["med"]
    assert updated_med["dose"] == "400 mg"
    assert step_res["step"]["dose"] == "400 mg"
    steps = updated_med["dose_history"]
    assert len(steps) == 2
    assert steps[0]["dose"] == "200 mg"
    assert steps[0]["effective_on"] == "2026-02-01"
    assert steps[1]["dose"] == "400 mg"
    assert steps[1]["effective_on"] == "2026-03-01"

    # Re-opening DB is idempotent
    db2 = Database(db_path)
    assert db2.get_intervention("u1", "int_old")["title"] == "Evening Walk"
    assert len(db2.list_med_dose_history("u1", "med_old")) == 2
