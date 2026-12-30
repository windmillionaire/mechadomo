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
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 1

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
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 1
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
