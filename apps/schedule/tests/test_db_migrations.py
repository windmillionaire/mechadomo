"""SQLiteDatabase chassis, atomic RMW transactions, and PRAGMA user_version tests for Schedule."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.db import ScheduleDB
from toolbox_core.sqlite import SQLiteDatabase


def _table_cols(db: ScheduleDB, table: str) -> set[str]:
    with db._connect() as conn:
        return {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def test_schedule_db_pragmas_version_and_downgrade_refusal(tmp_path: Path) -> None:
    db_path = tmp_path / "schedule.db"
    db = ScheduleDB(db_path)
    assert isinstance(db, SQLiteDatabase)

    with db._connect() as conn:
        assert str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower() == "wal"
        assert int(conn.execute("PRAGMA synchronous;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA foreign_keys;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA busy_timeout;").fetchone()[0]) > 0
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 1

    with db._connect() as conn:
        conn.execute("PRAGMA user_version = 99;")
    with pytest.raises(RuntimeError, match="refusing downgrade"):
        ScheduleDB(db_path)


def test_schedule_legacy_user_version_zero_upgrade_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_schedule.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE users (
                id TEXT PRIMARY KEY,
                email TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL DEFAULT '',
                picture TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL DEFAULT 'member',
                created_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL
            );
            CREATE TABLE advisor_threads (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT 'New planning chat',
                conversation_id TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE advisor_messages (
                id TEXT PRIMARY KEY,
                thread_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                steps_json TEXT NOT NULL DEFAULT '[]',
                model TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE TABLE advisor_proposals (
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
            INSERT INTO users VALUES ('u1', 'u1@example.com', 'U1', '', 'admin', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO advisor_threads VALUES ('t1', 'u1', 'Old Chat', '', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO advisor_messages VALUES ('m1', 't1', 'u1', 'assistant', 'Hi', '[]', '', '2026-01-01T00:00:00Z');
            INSERT INTO advisor_proposals (id, thread_id, message_id, user_id, action_type, title, created_at, updated_at)
            VALUES ('p_old', 't1', 'm1', 'u1', 'add_task', 'Legacy Task', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            """
        )
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 0
        conn.commit()
    finally:
        conn.close()

    db = ScheduleDB(db_path)
    assert "envelope_json" in _table_cols(db, "advisor_proposals")
    with db._connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 1

    db2 = ScheduleDB(db_path)
    prop = db2.get_proposal("u1", "p_old")
    assert prop is not None and prop["title"] == "Legacy Task"


def test_schedule_update_task_rmw_atomic_inside_transaction(tmp_path: Path) -> None:
    db = ScheduleDB(tmp_path / "schedule_tx.db")
    uid = db.upsert_user(email="alice@example.com", name="Alice", picture="", role="admin")["id"]
    task = db.create_task(uid, title="Write report", scheduled_date="2026-03-01")

    with pytest.raises(RuntimeError, match="abort"):
        with db.transaction():
            updated = db.update_task(
                uid,
                task["id"],
                {"scheduled_date": "2026-03-02", "title": "Mutated"},
                today_iso="2026-03-01",
            )
            assert updated is not None and updated["rollover_count"] == 1
            raise RuntimeError("abort")

    after = db.get_task(uid, task["id"])
    assert after is not None
    assert after["title"] == "Write report"
    assert after["scheduled_date"] == "2026-03-01"
    assert after["rollover_count"] == 0


def test_schedule_advisor_store_contract(tmp_path: Path) -> None:
    from toolbox_core.advisor_store import AdvisorStoreMixin

    db = ScheduleDB(tmp_path / "schedule_advisor.db")
    assert isinstance(db, AdvisorStoreMixin)
    u1 = db.upsert_user(email="alice@example.com", name="Alice", picture="", role="admin")["id"]
    u2 = db.upsert_user(email="bob@example.com", name="Bob", picture="", role="member")["id"]

    # Non-mutating get_thread never creates phantom rows on missing ID
    assert db.get_thread(u1, "thr_missing") is None
    assert db.list_threads(u1) == []

    th = db.create_thread(u1)
    assert db.get_or_create_thread(u1, th["id"])["id"] == th["id"]
    assert db.get_thread(u2, th["id"]) is None
    assert db.update_thread_conversation_id(u1, th["id"], "conv_s1") is True
    loaded = db.get_thread(u1, th["id"])
    assert loaded is not None and loaded["conversation_id"] == "conv_s1"

    db.append_message(u1, th["id"], role="user", content="Plan tomorrow morning")
    asst = db.append_message(
        u1,
        th["id"],
        role="assistant",
        content="Add a deep work block.",
        proposals=[{"id": "prop_s1", "action": "add_task", "title": "Deep Work", "payload": {"title": "Deep Work"}}],
        model="gemini-helium",
    )
    assert len(db.list_messages(u1, th["id"])) == 2
    found = db.find_advisor_proposal(u1, "prop_s1")
    assert found is not None and found[0] == asst["id"]
    assert db.find_advisor_proposal(u2, "prop_s1") is None

    with pytest.raises(RuntimeError, match="abort"):
        with db.transaction():
            db.append_message(u1, th["id"], role="user", content="Rolled back")
            assert db.replace_advisor_proposal(u1, "prop_s1", {**found[1], "status": "applied"}) is True
            raise RuntimeError("abort")

    assert len(db.list_messages(u1, th["id"])) == 2
    after_rb = db.find_advisor_proposal(u1, "prop_s1")
    assert after_rb is not None and after_rb[1]["status"] == "pending"

    assert db.replace_advisor_proposal(u1, "prop_s1", {**found[1], "status": "applied"}, applied_result={"task_id": "t1"}) is True
    after_ok = db.find_advisor_proposal(u1, "prop_s1")
    assert after_ok is not None and after_ok[1]["status"] == "applied" and after_ok[1]["applied_result"] == {"task_id": "t1"}

    db.record_usage(u1, workflow="advisor_chat", model="gemini-helium", auth_mode="api_key", usage={"input_tokens": 300, "output_tokens": 200})
    usage = db.get_monthly_usage(u1)
    assert usage["total_tokens"] == 500 and usage["cost_usd"] > 0
    assert db.get_monthly_usage(None)["total_tokens"] == 500

    assert db.delete_thread(u2, th["id"]) is False
    assert db.delete_thread(u1, th["id"]) is True
    assert db.get_thread(u1, th["id"]) is None
