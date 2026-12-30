"""SQLiteDatabase chassis, PRAGMA user_version legacy upgrade, and idempotency tests for Decisions."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.db import DecisionsDB
from toolbox_core.sqlite import SQLiteDatabase


def _table_cols(db: DecisionsDB, table: str) -> set[str]:
    with db._connect() as conn:
        return {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def test_decisions_db_pragmas_version_and_downgrade_refusal(tmp_path: Path) -> None:
    db_path = tmp_path / "decisions.db"
    db = DecisionsDB(db_path)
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
        DecisionsDB(db_path)


def test_decisions_legacy_user_version_zero_upgrade_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_decisions.db"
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
            CREATE TABLE user_profiles (
                user_id TEXT PRIMARY KEY,
                timezone TEXT NOT NULL DEFAULT '',
                default_mode TEXT NOT NULL DEFAULT 'quick',
                notes TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );
            CREATE TABLE decisions (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                title TEXT NOT NULL,
                mode TEXT NOT NULL DEFAULT 'quick',
                status TEXT NOT NULL DEFAULT 'active',
                current_step INTEGER NOT NULL DEFAULT 1,
                template_key TEXT NOT NULL DEFAULT '',
                brain_dump TEXT NOT NULL DEFAULT '',
                core_question TEXT NOT NULL DEFAULT '',
                reversibility TEXT NOT NULL DEFAULT 'two_way',
                deadline TEXT NOT NULL DEFAULT '',
                good_enough_bar TEXT NOT NULL DEFAULT '',
                out_of_scope TEXT NOT NULL DEFAULT '',
                stress_test_json TEXT NOT NULL DEFAULT '{}',
                chosen_option_id TEXT NOT NULL DEFAULT '',
                decision_reason TEXT NOT NULL DEFAULT '',
                first_step TEXT NOT NULL DEFAULT '',
                first_step_done INTEGER NOT NULL DEFAULT 0,
                pivot_trigger TEXT NOT NULL DEFAULT '',
                confidence INTEGER,
                revisit_date TEXT NOT NULL DEFAULT '',
                decided_at TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE advisor_threads (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                decision_id TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL DEFAULT 'AI Adviser',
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
                decision_id TEXT NOT NULL DEFAULT '',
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
                auth_mode TEXT NOT NULL DEFAULT '',
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                total_tokens INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            INSERT INTO users VALUES ('u1', 'u1@example.com', 'U1', '', 'admin', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO users VALUES ('u2', 'u2@example.com', 'U2', '', 'member', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO user_profiles VALUES ('u1', 'UTC', 'quick', '', '2026-01-01T00:00:00Z');
            INSERT INTO user_profiles VALUES ('u2', 'UTC', 'deep', '', '2026-01-01T00:00:00Z');
            INSERT INTO decisions (id, user_id, title, created_at, updated_at)
            VALUES ('dec_old', 'u1', 'Legacy Decision', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            """
        )
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 0
        conn.commit()
    finally:
        conn.close()

    db = DecisionsDB(db_path)
    assert {"pairwise_completed_at", "guided_json"} <= _table_cols(db, "decisions")
    assert {"undo_payload_json", "meta_json", "applied_at"} <= _table_cols(db, "advisor_proposals")
    assert "est_usd" in _table_cols(db, "usage_events")

    with db._connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 1
        modes = {
            r["user_id"]: r["default_mode"]
            for r in conn.execute("SELECT user_id, default_mode FROM user_profiles").fetchall()
        }
    assert modes == {"u1": "guided", "u2": "deep"}

    # Fast-path idempotency: a user explicitly setting 'quick' after v1 must NOT be overwritten on restart.
    db.update_profile("u1", default_mode="quick")
    db2 = DecisionsDB(db_path)
    assert db2.get_profile("u1")["default_mode"] == "quick"
    bundle = db2.get_decision_bundle("u1", "dec_old")
    assert bundle is not None and bundle["title"] == "Legacy Decision"
