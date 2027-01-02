"""SQLiteDatabase chassis, PRAGMA user_version legacy upgrade, and idempotency tests for Study Studio."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.db import Database
from toolbox_core.sqlite import SQLiteDatabase


def _table_cols(db: Database, table: str) -> set[str]:
    with db.connect() as conn:
        return {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def test_study_db_pragmas_version_and_downgrade_refusal(tmp_path: Path) -> None:
    db_path = tmp_path / "study.db"
    db = Database(db_path)
    assert isinstance(db, SQLiteDatabase)
    assert db.path == db.db_path == db_path

    with db.connect() as conn:
        assert str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower() == "wal"
        assert int(conn.execute("PRAGMA synchronous;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA foreign_keys;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA busy_timeout;").fetchone()[0]) > 0
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 5
        tables = {str(r["name"]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "api_usage" in tables
        assert "mistake_notes" in tables
        assert "tutor_mode" in _table_cols(db, "topics")
        assert "tutor_mode" in _table_cols(db, "turns")
        assert "proposals_json" in _table_cols(db, "turns")
        assert {
            "topic_id",
            "test_slug",
            "question_id",
            "cause",
            "prevention_note",
            "status",
            "cleared_by_slug",
            "updated_at",
        } <= _table_cols(db, "mistake_notes")

    with db.connect() as conn:
        conn.execute("PRAGMA user_version = 99;")
    with pytest.raises(RuntimeError, match="refusing downgrade"):
        Database(db_path)


def test_study_legacy_user_version_zero_upgrade_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_study.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE users (
                id TEXT PRIMARY KEY,
                email TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL,
                picture TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE TABLE topics (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                agy_conversation_id TEXT NOT NULL DEFAULT '',
                model TEXT NOT NULL DEFAULT '',
                effort TEXT NOT NULL DEFAULT 'high',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE turns (
                id TEXT PRIMARY KEY,
                topic_id TEXT NOT NULL,
                user_prompt TEXT NOT NULL,
                attachments_json TEXT NOT NULL DEFAULT '[]',
                response_md TEXT NOT NULL DEFAULT '',
                steps_json TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'RUNNING',
                error TEXT NOT NULL DEFAULT '',
                model TEXT NOT NULL DEFAULT '',
                effort TEXT NOT NULL DEFAULT '',
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                thinking_tokens INTEGER NOT NULL DEFAULT 0,
                cache_read_tokens INTEGER NOT NULL DEFAULT 0,
                duration_seconds REAL NOT NULL DEFAULT 0.0,
                created_at TEXT NOT NULL
            );
            INSERT INTO users VALUES ('u1', 'u1@example.com', 'U1', 'admin', '', '2026-01-01T00:00:00Z');
            INSERT INTO topics VALUES ('top_old', 'u1', 'Quantum Basics', '', '', '', 'high', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO turns (id, topic_id, user_prompt, created_at)
            VALUES ('trn_old', 'top_old', 'Explain qubits', '2026-01-01T00:00:00Z');
            """
        )
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 0
        conn.commit()
    finally:
        conn.close()

    db = Database(db_path)
    assert "default_level" in _table_cols(db, "users")
    assert {"level", "tutor_mode"} <= _table_cols(db, "topics")
    assert {"level", "is_pinned", "tutor_mode", "proposals_json"} <= _table_cols(db, "turns")
    assert {"id", "user_id", "workflow", "model", "total_tokens", "cost_usd"} <= _table_cols(db, "api_usage")
    assert {"topic_id", "test_slug", "question_id", "cause", "prevention_note", "status"} <= _table_cols(
        db, "mistake_notes"
    )
    with db.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 5

    db2 = Database(db_path)
    topic = db2.get_topic("top_old", "u1")
    turns = db2.list_turns("top_old")
    assert topic is not None and topic["level"] == "college" and topic["tutor_mode"] == "explain"
    assert len(turns) == 1 and turns[0]["is_pinned"] is False and turns[0]["tutor_mode"] == ""

    # Simulated v1 DB (already migrated to user_version=1, without api_usage/mistake_notes) upgrades cleanly to v5
    v1_path = tmp_path / "v1_study.db"
    db_v1 = Database(v1_path)
    with db_v1.connect() as conn:
        conn.execute("DROP TABLE api_usage;")
        conn.execute("DROP TABLE mistake_notes;")
        conn.execute("PRAGMA user_version = 1;")
    db_upgraded = Database(v1_path)
    assert {"id", "user_id", "workflow", "total_tokens", "cost_usd"} <= _table_cols(db_upgraded, "api_usage")
    assert {"topic_id", "test_slug", "question_id", "cause"} <= _table_cols(db_upgraded, "mistake_notes")
    assert "proposals_json" in _table_cols(db_upgraded, "turns")
    with db_upgraded.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 5

    # Simulated pre-existing v2 DB (no mistake_notes table, no tutor_mode column) upgrades cleanly & idempotently to v4
    v2_path = tmp_path / "v2_study.db"
    v2_conn = sqlite3.connect(v2_path)
    try:
        v2_conn.executescript(
            """
            CREATE TABLE users (
                id TEXT PRIMARY KEY,
                email TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL,
                picture TEXT NOT NULL DEFAULT '',
                default_level TEXT NOT NULL DEFAULT 'college',
                created_at TEXT NOT NULL
            );
            CREATE TABLE topics (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                agy_conversation_id TEXT NOT NULL DEFAULT '',
                model TEXT NOT NULL DEFAULT '',
                effort TEXT NOT NULL DEFAULT 'high',
                level TEXT NOT NULL DEFAULT 'college',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE turns (
                id TEXT PRIMARY KEY,
                topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
                user_prompt TEXT NOT NULL,
                attachments_json TEXT NOT NULL DEFAULT '[]',
                response_md TEXT NOT NULL DEFAULT '',
                steps_json TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'RUNNING',
                error TEXT NOT NULL DEFAULT '',
                model TEXT NOT NULL DEFAULT '',
                effort TEXT NOT NULL DEFAULT '',
                level TEXT NOT NULL DEFAULT '',
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                thinking_tokens INTEGER NOT NULL DEFAULT 0,
                cache_read_tokens INTEGER NOT NULL DEFAULT 0,
                duration_seconds REAL NOT NULL DEFAULT 0.0,
                is_pinned INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE TABLE uploads (
                id TEXT PRIMARY KEY,
                topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
                filename TEXT NOT NULL,
                original_name TEXT NOT NULL,
                mime_type TEXT NOT NULL,
                size_bytes INTEGER NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE api_usage (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                workflow TEXT NOT NULL DEFAULT '',
                model TEXT NOT NULL DEFAULT '',
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                cached_tokens INTEGER NOT NULL DEFAULT 0,
                total_tokens INTEGER NOT NULL DEFAULT 0,
                cost_usd REAL NOT NULL DEFAULT 0.0,
                created_at TEXT NOT NULL
            );
            INSERT INTO users VALUES ('u2', 'u2@example.com', 'U2', 'member', '', 'high_school', '2026-02-01T00:00:00Z');
            INSERT INTO topics VALUES ('top_v2', 'u2', 'AP Calc BC', 'Series', '', '', 'high', 'high_school', '2026-02-01T00:00:00Z', '2026-02-01T00:00:00Z');
            INSERT INTO turns (id, topic_id, user_prompt, level, is_pinned, created_at)
            VALUES ('trn_v2', 'top_v2', 'Explain ratio test', 'high_school', 1, '2026-02-01T00:00:00Z');
            PRAGMA user_version = 2;
            """
        )
        v2_conn.commit()
    finally:
        v2_conn.close()

    db_v2_up = Database(v2_path)
    assert {"topic_id", "test_slug", "question_id", "cause", "prevention_note", "status", "cleared_by_slug"} <= _table_cols(
        db_v2_up, "mistake_notes"
    )
    assert "tutor_mode" in _table_cols(db_v2_up, "topics")
    assert "tutor_mode" in _table_cols(db_v2_up, "turns")
    assert "proposals_json" in _table_cols(db_v2_up, "turns")
    with db_v2_up.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 5
    preserved_topic = db_v2_up.get_topic("top_v2", "u2")
    assert preserved_topic is not None and preserved_topic["tutor_mode"] == "explain"
    preserved_turns = db_v2_up.list_turns("top_v2")
    assert len(preserved_turns) == 1 and preserved_turns[0]["is_pinned"] is True and preserved_turns[0]["tutor_mode"] == ""
    # Re-opening is idempotent
    db_v2_again = Database(v2_path)
    assert db_v2_again.get_topic("top_v2", "u2") is not None
