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
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2
        tables = {str(r["name"]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "api_usage" in tables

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
    assert "level" in _table_cols(db, "topics")
    assert {"level", "is_pinned"} <= _table_cols(db, "turns")
    assert {"id", "user_id", "workflow", "model", "total_tokens", "cost_usd"} <= _table_cols(db, "api_usage")
    with db.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2

    db2 = Database(db_path)
    topic = db2.get_topic("top_old", "u1")
    turns = db2.list_turns("top_old")
    assert topic is not None and topic["level"] == "college"
    assert len(turns) == 1 and turns[0]["is_pinned"] is False

    # Simulated v1 DB (already migrated to user_version=1, without api_usage) upgrades cleanly to v2
    v1_path = tmp_path / "v1_study.db"
    db_v1 = Database(v1_path)
    with db_v1.connect() as conn:
        conn.execute("DROP TABLE api_usage;")
        conn.execute("PRAGMA user_version = 1;")
    db_upgraded = Database(v1_path)
    assert {"id", "user_id", "workflow", "total_tokens", "cost_usd"} <= _table_cols(db_upgraded, "api_usage")
    with db_upgraded.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2
