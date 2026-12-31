"""SQLiteDatabase chassis, atomic RMW transactions, and PRAGMA user_version migration tests for Habits."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.db import FocusDB
from toolbox_core.sqlite import SQLiteDatabase


def _table_cols(db: FocusDB, table: str) -> set[str]:
    with db._connect() as conn:
        return {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def test_focus_db_pragmas_version_and_downgrade_refusal(tmp_path: Path) -> None:
    db_path = tmp_path / "focus.db"
    db = FocusDB(db_path)
    assert isinstance(db, SQLiteDatabase)

    with db._connect() as conn:
        assert str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower() == "wal"
        assert int(conn.execute("PRAGMA synchronous;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA foreign_keys;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA busy_timeout;").fetchone()[0]) > 0
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 7
        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert {
            "push_preferences",
            "push_subscriptions",
            "medication_changes",
            "capture_stamps",
            "reminders",
            "metric_values",
            "experiment_sessions",
            "health_daily_cache",
        } <= tables

    with db._connect() as conn:
        conn.execute("PRAGMA user_version = 99;")
    with pytest.raises(RuntimeError, match="refusing downgrade"):
        FocusDB(db_path)


def test_focus_legacy_user_version_zero_upgrade_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_focus.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE users (
                id TEXT PRIMARY KEY,
                email TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                picture TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL DEFAULT 'member',
                created_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL
            );
            CREATE TABLE user_profile (
                user_id TEXT PRIMARY KEY,
                timezone TEXT NOT NULL DEFAULT '',
                med_name TEXT NOT NULL DEFAULT '',
                med_typical_dose TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE moment_pulses (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                local_date TEXT NOT NULL,
                occurred_at TEXT NOT NULL,
                time_label TEXT NOT NULL DEFAULT '',
                focus INTEGER,
                mood INTEGER,
                energy INTEGER,
                med_event TEXT NOT NULL DEFAULT '',
                tags_json TEXT NOT NULL DEFAULT '[]',
                note TEXT NOT NULL DEFAULT '',
                client_id TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE TABLE coach_threads (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                title TEXT NOT NULL,
                conversation_id TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE coach_messages (
                id TEXT PRIMARY KEY,
                thread_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                steps_json TEXT NOT NULL DEFAULT '[]',
                model TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE TABLE coach_proposals (
                id TEXT PRIMARY KEY,
                thread_id TEXT NOT NULL,
                message_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                action_type TEXT NOT NULL,
                title TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                payload_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'pending',
                applied_result_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE usage_events (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                workflow TEXT NOT NULL,
                model TEXT NOT NULL DEFAULT '',
                auth_mode TEXT NOT NULL DEFAULT 'api_key',
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                cached_tokens INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            INSERT INTO users VALUES ('u1', 'u1@example.com', 'U1', '', 'admin', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO user_profile VALUES ('u1', 'UTC', 'Vyvanse', '30mg', '', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO moment_pulses (id, user_id, local_date, occurred_at, focus, note, created_at)
            VALUES ('pls_old', 'u1', '2026-01-01', '2026-01-01T09:00:00Z', 2, 'legacy', '2026-01-01T09:00:00Z');
            """
        )
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 0
        conn.commit()
    finally:
        conn.close()

    db = FocusDB(db_path)
    assert {"activity", "med_id", "med_name", "med_events_json", "tz"} <= _table_cols(db, "moment_pulses")
    assert {"facet_config_json", "facet_history_json"} <= _table_cols(db, "user_profile")
    assert {"undo_payload_json", "meta_json", "applied_at"} <= _table_cols(db, "coach_proposals")
    assert "est_usd" in _table_cols(db, "usage_events")

    with db._connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 7
        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert {
            "push_preferences",
            "push_subscriptions",
            "medication_changes",
            "capture_stamps",
            "reminders",
            "metric_values",
            "experiment_sessions",
            "health_daily_cache",
        } <= tables

    # Re-instantiating hits fast-path and preserves legacy data intact.
    db2 = FocusDB(db_path)
    pulse = db2.get_pulse("u1", "pls_old")
    assert pulse is not None and pulse["note"] == "legacy"


def test_focus_v2_to_v3_medication_changes_migration_idempotent(tmp_path: Path) -> None:
    """Upgrading a pre-existing v2 DB adds medication_changes without touching existing rows."""
    db_path = tmp_path / "v2_focus.db"
    db_init = FocusDB(db_path)
    uid = db_init.upsert_user(email="u2@example.com", name="U2", picture="", role="admin")["id"]
    med = db_init.create_medication(
        uid, {"name": "Vyvanse", "dose": "20mg", "med_type": "stimulant"}, record_change=False
    )

    # Simulate a pre-FOCUS-2 v2 database by dropping medication_changes and rolling user_version back to 2
    with sqlite3.connect(db_path) as conn:
        conn.execute("DROP TABLE medication_changes;")
        conn.execute("PRAGMA user_version = 2;")
        conn.commit()

    upgraded = FocusDB(db_path)
    with upgraded._connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 7
        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert {"medication_changes", "capture_stamps", "reminders", "metric_values", "experiment_sessions", "health_daily_cache"} <= tables

    # Existing medication row preserved intact, and re-opening is idempotent
    meds = upgraded.list_medications(uid)
    assert len(meds) == 1 and meds[0]["id"] == med["id"] and meds[0]["dose"] == "20mg"
    upgraded_again = FocusDB(db_path)
    assert upgraded_again.list_medication_changes(uid) == []

    # Updating medication dose inside a rolled-back transaction rolls back both tables atomically
    with pytest.raises(RuntimeError, match="abort"):
        with upgraded_again.transaction():
            upgraded_again.update_medication(uid, med["id"], {"dose": "30mg", "effective_date": "2026-10-01"})
            raise RuntimeError("abort")
    assert upgraded_again.list_medications(uid)[0]["dose"] == "20mg"
    assert upgraded_again.list_medication_changes(uid) == []


def test_focus_v3_to_v4_capture_stamps_migration_idempotent(tmp_path: Path) -> None:
    """Upgrading a pre-existing v3 DB adds capture_stamps without disturbing existing rows."""
    db_path = tmp_path / "v3_focus.db"
    db_init = FocusDB(db_path)
    uid = db_init.upsert_user(email="u3@example.com", name="U3", picture="", role="admin")["id"]
    pulse = db_init.create_pulse(uid, {"local_date": "2026-10-01", "focus": 3, "note": "existing"})

    with sqlite3.connect(db_path) as conn:
        conn.execute("DROP TABLE capture_stamps;")
        conn.execute("PRAGMA user_version = 3;")
        conn.commit()

    upgraded = FocusDB(db_path)
    with upgraded._connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 7
        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert {"capture_stamps", "reminders", "metric_values", "experiment_sessions", "health_daily_cache"} <= tables

    assert upgraded.get_pulse(uid, pulse["id"]) is not None
    assert upgraded.list_capture_stamps(uid) == []

    # Re-opening hits fast-path idempotently
    reopened = FocusDB(db_path)
    stamp = reopened.create_capture_stamp(
        uid, {"name": "Morning check", "focus": 3, "tags": ["ate_protein"]}
    )
    assert stamp["name"] == "Morning check"

    # Transactional rollback rolls back capture_stamps writes cleanly
    with pytest.raises(RuntimeError, match="abort"):
        with reopened.transaction():
            reopened.create_capture_stamp(uid, {"name": "Rolled back", "mood": 1})
            raise RuntimeError("abort")
    assert [s["name"] for s in reopened.list_capture_stamps(uid)] == ["Morning check"]


def test_focus_rmw_methods_participate_in_atomic_transactions(tmp_path: Path) -> None:
    db = FocusDB(tmp_path / "focus_tx.db")
    uid = db.upsert_user(email="alice@example.com", name="Alice", picture="", role="admin")["id"]
    pulse = db.create_pulse(uid, {"local_date": "2026-03-01", "focus": 1, "note": "start"})
    exp = db.create_experiment(uid, {"title": "Walk", "rule_text": "Walk 15m"})

    with pytest.raises(RuntimeError, match="abort"):
        with db.transaction():
            db.update_facet_config(
                uid,
                {"facets": {"focus": {"label": "Clarity", "value_map": {"1": 3, "2": 2, "3": 1}}}},
            )
            db.update_pulse(uid, pulse["id"], {"note": "mutated"})
            db.update_experiment(uid, exp["id"], {"status": "playbook"})
            raise RuntimeError("abort")

    assert db.get_facet_config(uid)["facets"]["focus"]["label"] == "Focus"
    refreshed_pulse = db.get_pulse(uid, pulse["id"])
    assert refreshed_pulse is not None
    assert refreshed_pulse["focus"] == 1
    assert refreshed_pulse["note"] == "start"
    refreshed_exp = db.get_experiment(uid, exp["id"])
    assert refreshed_exp is not None and refreshed_exp["status"] == "active"


def test_focus_advisor_store_contract(tmp_path: Path) -> None:
    from toolbox_core.advisor_store import AdvisorStoreMixin

    db = FocusDB(tmp_path / "focus_advisor.db")
    assert isinstance(db, AdvisorStoreMixin)
    u1 = db.upsert_user(email="alice@example.com", name="Alice", picture="", role="admin")["id"]
    u2 = db.upsert_user(email="bob@example.com", name="Bob", picture="", role="member")["id"]

    # Non-mutating get_thread never creates phantom rows on missing ID
    assert db.get_thread(u1, "thr_missing") is None
    assert db.list_threads(u1) == []

    th = db.create_thread(u1)
    assert db.get_or_create_thread(u1, th["id"])["id"] == th["id"]
    assert db.get_thread(u2, th["id"]) is None
    assert db.update_thread_conversation_id(u1, th["id"], "conv_f1") is True
    loaded = db.get_thread(u1, th["id"])
    assert loaded is not None and loaded["conversation_id"] == "conv_f1"

    db.append_message(u1, th["id"], role="user", content="Spot afternoon crash patterns")
    asst = db.append_message(
        u1,
        th["id"],
        role="assistant",
        content="Try an earlier walk.",
        proposals=[{"id": "prop_f1", "action": "start_experiment", "title": "Afternoon Walk", "payload": {"title": "Walk", "rule_text": "Walk 10m"}}],
        model="gemini-helium",
    )
    assert len(db.list_messages(u1, th["id"])) == 2
    found = db.find_advisor_proposal(u1, "prop_f1")
    assert found is not None and found[0] == asst["id"]
    assert db.find_advisor_proposal(u2, "prop_f1") is None

    with pytest.raises(RuntimeError, match="abort"):
        with db.transaction():
            db.append_message(u1, th["id"], role="user", content="Rolled back")
            assert db.replace_advisor_proposal(u1, "prop_f1", {**found[1], "status": "applied"}) is True
            raise RuntimeError("abort")

    assert len(db.list_messages(u1, th["id"])) == 2
    after_rb = db.find_advisor_proposal(u1, "prop_f1")
    assert after_rb is not None and after_rb[1]["status"] == "pending"

    assert db.replace_advisor_proposal(u1, "prop_f1", {**found[1], "status": "applied"}, applied_result={"exp_id": "e1"}) is True
    after_ok = db.find_advisor_proposal(u1, "prop_f1")
    assert after_ok is not None and after_ok[1]["status"] == "applied" and after_ok[1]["applied_result"] == {"exp_id": "e1"}

    db.record_usage(u1, workflow="advisor_chat", model="gemini-helium", auth_mode="api_key", usage={"input_tokens": 300, "output_tokens": 200})
    db.record_usage(u1, workflow="advisor_chat", model="gemini-helium", auth_mode="subscription", usage={"input_tokens": 900, "output_tokens": 900})
    usage = db.get_monthly_usage(u1)
    assert usage["total_tokens"] == 500 and usage["cost_usd"] > 0
    assert db.get_monthly_usage(None)["total_tokens"] == 500

    assert db.delete_thread(u2, th["id"]) is False
    assert db.delete_thread(u1, th["id"]) is True
    assert db.get_thread(u1, th["id"]) is None


def test_focus_v6_to_v7_migrates_tactics_to_session_experiments(tmp_path: Path) -> None:
    """Upgrading a v6 DB auto-migrates legacy kind='tactic' experiments + check-ins to per-session trials."""
    db_path = tmp_path / "v6_tactic.db"
    db_init = FocusDB(db_path)
    uid = db_init.upsert_user(email="u7@example.com", name="U7", picture="", role="admin")["id"]
    exp = db_init.create_experiment(uid, {"title": "Brown noise", "rule_text": "Play brown noise"})
    db_init.upsert_experiment_checkin(uid, exp["id"], "2026-12-18", "done", helpful="helped", note="Locked in")
    db_init.upsert_experiment_checkin(uid, exp["id"], "2026-12-19", "done", helpful="meh", note="So-so")
    db_init.upsert_experiment_checkin(uid, exp["id"], "2026-12-20", "skipped", helpful="not_really", note="No noise")

    # Roll back to v6 state with kind='tactic' and empty target_metric/variable_config_json
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE experiments SET kind = 'tactic', cadence = 'daily', target_metric = '', variable_config_json = '{}' WHERE id = ?",
            (exp["id"],),
        )
        conn.execute("DROP TABLE experiment_sessions;")
        conn.execute("DROP TABLE health_daily_cache;")
        conn.execute("PRAGMA user_version = 6;")
        conn.commit()

    upgraded = FocusDB(db_path)
    with upgraded._connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 7

    migrated = upgraded.get_experiment(uid, exp["id"])
    assert migrated is not None
    assert migrated["kind"] == "lever"
    assert migrated["cadence"] == "session"
    assert migrated["target_metric"] == "focus"
    assert migrated["variable_config"]["type"] == "session_toggle"

    sessions = upgraded.list_experiment_sessions(uid, experiment_id=exp["id"])
    assert len(sessions) == 2
    by_date = {s["local_date"]: s for s in sessions}
    assert by_date["2026-12-18"]["exposure"] == "with" and by_date["2026-12-18"]["outcome_num"] == 3.0
    assert by_date["2026-12-19"]["exposure"] == "with" and by_date["2026-12-19"]["outcome_num"] == 2.0
    assert "2026-12-20" not in by_date

    # Idempotent re-open does not duplicate migrated sessions
    reopened = FocusDB(db_path)
    assert len(reopened.list_experiment_sessions(uid, experiment_id=exp["id"])) == 2

