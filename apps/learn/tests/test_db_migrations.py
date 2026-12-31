"""SQLiteDatabase chassis, atomic RMW transactions, and PRAGMA user_version tests for Learn."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.db import Database
from toolbox_core.sqlite import SQLiteDatabase


def _table_cols(db: Database, table: str) -> set[str]:
    with db.connect() as conn:
        return {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def test_learn_db_pragmas_version_and_downgrade_refusal(tmp_path: Path) -> None:
    db_path = tmp_path / "learn.db"
    db = Database(db_path)
    assert isinstance(db, SQLiteDatabase)

    with db.connect() as conn:
        assert str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower() == "wal"
        assert int(conn.execute("PRAGMA synchronous;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA foreign_keys;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA busy_timeout;").fetchone()[0]) > 0
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2

    with db.connect() as conn:
        conn.execute("PRAGMA user_version = 99;")
    with pytest.raises(RuntimeError, match="refusing downgrade"):
        Database(db_path)


def test_learn_legacy_user_version_zero_upgrade_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_learn.db"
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
                last_login_at TEXT NOT NULL
            );
            CREATE TABLE lessons (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                domain_key TEXT NOT NULL DEFAULT 'general',
                domain_name TEXT NOT NULL DEFAULT 'General',
                title TEXT NOT NULL,
                subtitle TEXT NOT NULL DEFAULT '',
                hook TEXT NOT NULL DEFAULT '',
                connections TEXT NOT NULL DEFAULT '',
                key_takeaways_json TEXT NOT NULL DEFAULT '[]',
                threads_json TEXT NOT NULL DEFAULT '[]',
                parent_lesson_id TEXT DEFAULT NULL,
                parent_section_id TEXT NOT NULL DEFAULT '',
                root_lesson_id TEXT NOT NULL DEFAULT '',
                depth_level INTEGER NOT NULL DEFAULT 0,
                depth_mode TEXT NOT NULL DEFAULT 'standard',
                status TEXT NOT NULL DEFAULT 'reading',
                model_used TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_opened_at TEXT NOT NULL,
                completed_at TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE advisor_threads (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                lesson_id TEXT DEFAULT NULL,
                title TEXT NOT NULL DEFAULT 'Curiosity Guide',
                conversation_id TEXT NOT NULL DEFAULT '',
                model TEXT NOT NULL DEFAULT '',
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
            INSERT INTO users VALUES ('u1', 'u1@example.com', 'U1', '', 'admin', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO lessons (id, user_id, title, created_at, updated_at, last_opened_at)
            VALUES ('lsn_old', 'u1', 'Old Lesson', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            """
        )
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 0
        conn.commit()
    finally:
        conn.close()

    db = Database(db_path)
    assert {"shared_by_name", "shared_note", "source_share_id", "cloned_from_lesson_id"} <= _table_cols(db, "lessons")
    assert "proposals_json" in _table_cols(db, "advisor_messages")

    with db.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2

    assert "prev_state_json" in _table_cols(db, "review_logs")

    db2 = Database(db_path)
    lesson = db2.get_lesson_bundle("u1", "lsn_old")
    assert lesson is not None and lesson["title"] == "Old Lesson"


def test_learn_v1_to_v2_migration_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "v1_learn.db"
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
                last_login_at TEXT NOT NULL
            );
            CREATE TABLE flashcards (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                lesson_id TEXT DEFAULT NULL,
                section_id TEXT NOT NULL DEFAULT '',
                domain_key TEXT NOT NULL DEFAULT 'general',
                domain_name TEXT NOT NULL DEFAULT 'General',
                lesson_title TEXT NOT NULL DEFAULT '',
                front TEXT NOT NULL,
                back TEXT NOT NULL,
                hint TEXT NOT NULL DEFAULT '',
                media_id TEXT NOT NULL DEFAULT '',
                svg_markup TEXT NOT NULL DEFAULT '',
                state TEXT NOT NULL DEFAULT 'new',
                stability REAL NOT NULL DEFAULT 0.0,
                difficulty REAL NOT NULL DEFAULT 0.0,
                reps INTEGER NOT NULL DEFAULT 0,
                lapses INTEGER NOT NULL DEFAULT 0,
                interval_days REAL NOT NULL DEFAULT 0.0,
                due_at TEXT NOT NULL,
                last_reviewed_at TEXT NOT NULL DEFAULT '',
                suspended INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE review_logs (
                id TEXT PRIMARY KEY,
                client_review_id TEXT NOT NULL DEFAULT '',
                card_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                grade INTEGER NOT NULL,
                elapsed_ms INTEGER NOT NULL DEFAULT 0,
                interval_days REAL NOT NULL DEFAULT 0.0,
                reviewed_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            INSERT INTO users VALUES ('u1', 'u1@example.com', 'U1', '', 'admin', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO flashcards (id, user_id, front, back, due_at, created_at, updated_at)
            VALUES ('crd_legacy', 'u1', 'Q', 'A', '2026-01-02T00:00:00Z', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO review_logs (id, card_id, user_id, grade, reviewed_at, created_at)
            VALUES ('rev_legacy', 'crd_legacy', 'u1', 3, '2026-01-01T01:00:00Z', '2026-01-01T01:00:00Z');
            PRAGMA user_version = 1;
            """
        )
        conn.commit()
    finally:
        conn.close()

    db = Database(db_path)
    assert "prev_state_json" in _table_cols(db, "review_logs")
    with db.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2
        row = conn.execute("SELECT prev_state_json FROM review_logs WHERE id = 'rev_legacy'").fetchone()
        assert row is not None and row["prev_state_json"] == ""

    # Re-opening is strictly idempotent
    db_again = Database(db_path)
    with db_again.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2


def test_learn_rmw_methods_atomic_inside_transaction(tmp_path: Path) -> None:
    db = Database(tmp_path / "learn_tx.db")
    uid = db.upsert_user(email="alice@example.com", name="Alice", role="admin")["id"]
    lesson = db.create_lesson(
        uid,
        domain_key="physics",
        domain_name="Physics",
        title="Entropy",
        sections=[{"heading": "Part 1", "body_md": "Intro"}],
    )

    with pytest.raises(RuntimeError, match="abort"):
        with db.transaction():
            db.update_preferences(uid, fast_mode=True, pinned_domains=["physics"])
            db.append_deep_sections(
                uid,
                lesson["id"],
                new_sections=[{"heading": "Part 2", "body_md": "Deep"}],
                extra_takeaways=["Takeaway"],
            )
            raise RuntimeError("abort")

    assert db.get_preferences(uid)["fast_mode"] is False
    refreshed = db.get_lesson_bundle(uid, lesson["id"])
    assert refreshed is not None
    assert refreshed["depth_mode"] == "standard"
    assert len(refreshed["sections"]) == 1


def test_learn_advisor_store_contract(tmp_path: Path) -> None:
    from toolbox_core.advisor_store import AdvisorStoreMixin

    db = Database(tmp_path / "learn_advisor.db")
    assert isinstance(db, AdvisorStoreMixin)
    u1 = db.upsert_user(email="alice@example.com", name="Alice", role="admin")["id"]
    u2 = db.upsert_user(email="bob@example.com", name="Bob", role="member")["id"]

    # Non-mutating get_thread never creates phantom rows on missing ID
    assert db.get_thread(u1, "thr_missing") is None
    assert db.list_threads(u1) == []

    th = db.create_thread(u1)
    assert db.get_or_create_thread(u1, th["id"])["id"] == th["id"]
    assert db.get_thread(u2, th["id"]) is None
    assert db.update_thread_conversation_id(u1, th["id"], "conv_lrn1") is True
    loaded = db.get_thread(u1, th["id"])
    assert loaded is not None and loaded["conversation_id"] == "conv_lrn1"

    db.append_message(u1, th["id"], role="user", content="Explain entropy intuitively")
    asst = db.append_message(
        u1,
        th["id"],
        role="assistant",
        content="Entropy counts microstates.",
        proposals=[{"id": "prop_lrn1", "action": "add_cards", "title": "Add Entropy Card", "payload": {"cards": []}}],
        model="gemini-helium",
    )
    assert len(db.list_messages(u1, th["id"])) == 2
    found = db.find_advisor_proposal(u1, "prop_lrn1")
    assert found is not None and found[0] == asst["id"]
    assert db.find_advisor_proposal(u2, "prop_lrn1") is None

    with pytest.raises(RuntimeError, match="abort"):
        with db.transaction():
            db.append_message(u1, th["id"], role="user", content="Rolled back")
            assert db.replace_advisor_proposal(u1, "prop_lrn1", {**found[1], "status": "applied"}) is True
            raise RuntimeError("abort")

    assert len(db.list_messages(u1, th["id"])) == 2
    after_rb = db.find_advisor_proposal(u1, "prop_lrn1")
    assert after_rb is not None and after_rb[1]["status"] == "pending"

    assert db.replace_advisor_proposal(u1, "prop_lrn1", {**found[1], "status": "applied"}) is True
    after_ok = db.find_advisor_proposal(u1, "prop_lrn1")
    assert after_ok is not None and after_ok[1]["status"] == "applied"

    db.record_usage(u1, workflow="advisor_chat", model="gemini-helium", usage={"input_tokens": 250, "output_tokens": 250})
    usage = db.get_monthly_usage(u1)
    assert usage["total_tokens"] == 500 and usage["cost_usd"] > 0
    assert db.get_monthly_usage(None)["total_tokens"] == 500

    assert db.delete_thread(u2, th["id"]) is False
    assert db.delete_thread(u1, th["id"]) is True
    assert db.get_thread(u1, th["id"]) is None
