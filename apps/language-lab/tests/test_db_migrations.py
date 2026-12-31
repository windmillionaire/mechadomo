"""SQLiteDatabase chassis, atomic RMW transactions, and PRAGMA user_version tests for Language Lab."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.db import SCHEMA_SQL, Database
from toolbox_core.sqlite import SQLiteDatabase


def test_language_db_pragmas_version_and_downgrade_refusal(tmp_path: Path) -> None:
    db_path = tmp_path / "lang.db"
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


def test_language_legacy_user_version_zero_upgrade_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_lang.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.execute(
            """
            INSERT INTO users (id, email, name, picture, role, active_profile_id, accent_mode, created_at, updated_at)
            VALUES ('u_old', 'old@example.com', 'Old User', '', 'member', '', 'neon', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
            """
        )
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 0
        conn.commit()
    finally:
        conn.close()

    db = Database(db_path)
    with db.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2
    user = db.get_user("u_old")
    assert user is not None and user["email"] == "old@example.com"

    # Re-instantiate and verify fast-path idempotency.
    db2 = Database(db_path)
    with db2.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2
    assert db2.get_user("u_old") is not None


def test_language_v1_to_v2_additive_migration_and_idempotency(tmp_path: Path) -> None:
    """Upgrading a pre-existing v1 DB adds review_logs.prev_state_json and speaking_attempts Pass-1 columns cleanly."""
    db_path = tmp_path / "v1_lang.db"
    # Build a v1 schema lacking the v2 columns
    v1_schema = (
        SCHEMA_SQL.replace("    prev_state_json TEXT NOT NULL DEFAULT '{}',\n", "")
        .replace("    ambiguous_spans_json TEXT NOT NULL DEFAULT '[]',\n", "")
        .replace("    first_listen_clarity TEXT NOT NULL DEFAULT '',\n", "")
    )
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(v1_schema)
        conn.execute(
            """INSERT INTO users (id, email, name, picture, role, active_profile_id, accent_mode, created_at, updated_at)
               VALUES ('u_v1', 'v1@example.com', 'V1 User', '', 'member', 'p_v1', 'deep', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"""
        )
        conn.execute(
            """INSERT INTO language_profiles (id, user_id, name, created_at, updated_at)
               VALUES ('p_v1', 'u_v1', 'Spanish V1', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"""
        )
        conn.execute(
            """INSERT INTO cards (id, user_id, profile_id, deck, card_type, front, back, created_at, updated_at)
               VALUES ('c_v1', 'u_v1', 'p_v1', 'Basics', 'recall', 'Hello', 'Hola', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"""
        )
        conn.execute(
            """INSERT INTO card_reviews (card_id, user_id, profile_id, state, stability, difficulty, reps, lapses, interval_days, due_at, last_reviewed_at)
               VALUES ('c_v1', 'u_v1', 'p_v1', 'review', 3.7, 5.1, 1, 0, 4.0, '2026-01-05T00:00:00Z', '2026-01-01T00:00:00Z')"""
        )
        conn.execute(
            """INSERT INTO review_logs (id, user_id, profile_id, card_id, grade, elapsed_ms, speaking_attempt_id, client_review_id, reviewed_at)
               VALUES ('rev_legacy', 'u_v1', 'p_v1', 'c_v1', 3, 1500, '', '', '2026-01-01T00:00:00Z')"""
        )
        conn.execute(
            """INSERT INTO speaking_attempts (id, user_id, profile_id, blind_heard, intelligibility, headline, created_at)
               VALUES ('spk_v1', 'u_v1', 'p_v1', 'hola', 'clear_natural', 'Great', '2026-01-01T00:00:00Z')"""
        )
        conn.execute("PRAGMA user_version = 1;")
        conn.commit()
    finally:
        conn.close()

    db = Database(db_path)
    with db.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2
        rev_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(review_logs)").fetchall()}
        spk_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(speaking_attempts)").fetchall()}
        assert "prev_state_json" in rev_cols
        assert {"ambiguous_spans_json", "first_listen_clarity"}.issubset(spk_cols)
        row = conn.execute("SELECT prev_state_json FROM review_logs WHERE id = 'rev_legacy'").fetchone()
        assert row["prev_state_json"] == "{}"

    # Legacy speaking attempt hydrates cleanly with empty Pass-1 fields
    attempts = db.list_speaking_attempts("u_v1", "p_v1")
    assert len(attempts) == 1
    assert attempts[0]["ambiguous_spans"] == []
    assert attempts[0]["first_listen_clarity"] == ""

    # Legacy review log with '{}' snapshot refuses undo cleanly without mutating card_reviews
    with pytest.raises(ValueError, match="empty"):
        db.undo_review("u_v1", review_log_id="rev_legacy")
    card_after = db.get_card("u_v1", "c_v1")
    assert card_after is not None and card_after["reps"] == 1 and card_after["state"] == "review"

    # Re-opening DB is strictly idempotent
    db2 = Database(db_path)
    with db2.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2


def test_language_rmw_methods_atomic_inside_transaction(tmp_path: Path) -> None:
    db = Database(tmp_path / "lang_tx.db")
    user = db.upsert_user(email="alice@example.com", name="Alice", picture="", role="admin")
    uid = user["id"]
    pid = user["active_profile_id"]
    assert pid != ""

    card = db.add_card(uid, pid, deck="Travel", card_type="recall", front="hola", back="hello")
    video = db.upsert_video(uid, pid, youtube_id="dQw4w9WgXcQ", title="Clip 1")
    thread = db.create_thread(uid, pid)
    db.add_message(
        uid,
        thread["id"],
        role="assistant",
        content="Try this",
        proposals=[{"id": "p1", "action": "add_cards", "status": "pending"}],
    )

    with pytest.raises(RuntimeError, match="abort"):
        with db.transaction():
            db.update_profile(uid, pid, {"name": "Mutated"})
            db.update_card(uid, card["id"], {"front": "adios"})
            db.record_review(uid, card["id"], grade=3, client_review_id="rev-tx-1")
            db.restore_video_snapshot(uid, video["id"], {**video, "title": "Mutated Clip"})
            assert db.replace_proposal(uid, "p1", {"id": "p1", "action": "add_cards", "status": "applied"})
            raise RuntimeError("abort")

    prof = db.get_profile(uid, pid)
    assert prof is not None and prof["name"] != "Mutated"
    c_after = db.get_card(uid, card["id"])
    assert c_after is not None and c_after["front"] == "hola" and c_after["reps"] == 0
    v_after = db.get_video(uid, video["id"])
    assert v_after is not None and v_after["title"] == "Clip 1"
    found = db.find_proposal(uid, "p1")
    assert found is not None and found[1][found[2]]["status"] == "pending"


def test_language_advisor_store_contract(tmp_path: Path) -> None:
    from toolbox_core.advisor_store import AdvisorStoreMixin

    db = Database(tmp_path / "lang_advisor.db")
    assert isinstance(db, AdvisorStoreMixin)
    u1_row = db.upsert_user(email="alice@example.com", name="Alice", picture="", role="admin")
    u1, pid = u1_row["id"], u1_row["active_profile_id"]
    u2 = db.upsert_user(email="bob@example.com", name="Bob", picture="", role="member")["id"]

    # Non-mutating get_thread never creates phantom rows on missing ID
    assert db.get_thread(u1, "thr_missing") is None
    assert db.list_threads(u1, pid) == []

    th = db.create_thread(u1, extra={"profile_id": pid})
    assert th["profile_id"] == pid
    assert db.get_or_create_thread(u1, th["id"])["id"] == th["id"]
    assert db.get_thread(u2, th["id"]) is None
    assert db.update_thread_conversation_id(u1, th["id"], "conv_l1") is True
    loaded = db.get_thread(u1, th["id"])
    assert loaded is not None and loaded["conversation_id"] == "conv_l1"

    db.append_message(u1, th["id"], role="user", content="Practice ordering tacos")
    asst = db.append_message(
        u1,
        th["id"],
        role="assistant",
        content="Try this phrase.",
        proposals=[{"id": "prop_l1", "action": "add_cards", "title": "Add Tacos Card", "payload": {"cards": []}}],
        model="gemini-helium",
    )
    assert len(db.list_messages(u1, th["id"])) == 2
    found = db.find_advisor_proposal(u1, "prop_l1")
    assert found is not None and found[0] == asst["id"]
    assert db.find_advisor_proposal(u2, "prop_l1") is None

    with pytest.raises(RuntimeError, match="abort"):
        with db.transaction():
            db.append_message(u1, th["id"], role="user", content="Rolled back")
            assert db.replace_advisor_proposal(u1, "prop_l1", {**found[1], "status": "applied"}) is True
            raise RuntimeError("abort")

    assert len(db.list_messages(u1, th["id"])) == 2
    after_rb = db.find_advisor_proposal(u1, "prop_l1")
    assert after_rb is not None and after_rb[1]["status"] == "pending"

    assert db.replace_advisor_proposal(u1, "prop_l1", {**found[1], "status": "applied"}) is True
    after_ok = db.find_advisor_proposal(u1, "prop_l1")
    assert after_ok is not None and after_ok[1]["status"] == "applied"

    db.record_usage(u1, workflow="tutor_chat", model="gemini-helium", usage={"input_tokens": 350, "output_tokens": 150})
    usage = db.get_monthly_usage(u1)
    assert usage["total_tokens"] == 500 and usage["cost_usd"] > 0
    assert db.get_monthly_usage(None)["total_tokens"] == 500

    assert db.delete_thread(u2, th["id"]) is False
    assert db.delete_thread(u1, th["id"]) is True
    assert db.get_thread(u1, th["id"]) is None
