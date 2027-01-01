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
    from toolbox_core.shares import ShareStoreMixin

    db_path = tmp_path / "decisions.db"
    db = DecisionsDB(db_path)
    assert isinstance(db, SQLiteDatabase)
    assert not isinstance(db, ShareStoreMixin)
    assert not hasattr(db, "share_owner_col")

    with db._connect() as conn:
        assert str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower() == "wal"
        assert int(conn.execute("PRAGMA synchronous;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA foreign_keys;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA busy_timeout;").fetchone()[0]) > 0
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 3
        fresh_tables = {
            str(r["name"])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        }
    assert "public_shares" not in fresh_tables
    assert {"push_preferences", "push_subscriptions", "revisit_push_log"} <= fresh_tables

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
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 3
        modes = {
            r["user_id"]: r["default_mode"]
            for r in conn.execute("SELECT user_id, default_mode FROM user_profiles").fetchall()
        }
    assert modes == {"u1": "guided", "u2": "manual"}

    # Fast-path idempotency: setting 'manual' (or legacy alias 'quick') persists cleanly across restarts.
    db.update_profile("u1", default_mode="manual")
    db2 = DecisionsDB(db_path)
    assert db2.get_profile("u1")["default_mode"] == "manual"
    bundle = db2.get_decision_bundle("u1", "dec_old")
    assert bundle is not None and bundle["title"] == "Legacy Decision" and bundle["mode"] == "manual"


def test_decisions_v1_to_v2_migration_preserves_data_and_adds_push_tables(tmp_path: Path) -> None:
    """Pre-existing v1 DB upgrades cleanly to v3 adding push and revisit log tables without unused public_shares."""
    from app.db.schema import SCHEMA_SQL

    db_path = tmp_path / "v1_decisions.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.execute("PRAGMA user_version = 1;")
        conn.execute(
            "INSERT INTO users VALUES ('u1', 'alice@example.com', 'Alice', '', 'admin', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO decisions (id, user_id, title, status, revisit_date, created_at, updated_at) "
            "VALUES ('dec_v1', 'u1', 'Existing V1 Choice', 'decided', '2026-05-01', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )
        conn.execute(
            "INSERT INTO decision_options (id, decision_id, user_id, title, status, gut_note, created_at, updated_at) "
            "VALUES ('opt_v1', 'dec_v1', 'u1', 'Option One', 'active', 'Feels calm', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )
        conn.commit()
    finally:
        conn.close()

    db = DecisionsDB(db_path)
    with db._connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 3
        tables = {
            str(r["name"])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        }
    assert {"push_preferences", "push_subscriptions", "revisit_push_log"} <= tables
    assert "public_shares" not in tables

    bundle = db.get_decision_bundle("u1", "dec_v1")
    assert bundle is not None
    assert bundle["title"] == "Existing V1 Choice"
    assert bundle["options"][0]["gut_note"] == "Feels calm"

    # Idempotent re-init on already-v3 DB
    db.mark_revisit_push_sent("u1", [("dec_v1", "2026-05-01")])
    db_reopened = DecisionsDB(db_path)
    assert len(db_reopened.list_revisit_push_log("u1")) == 1


def test_decisions_v2_to_v3_migration_merges_quick_and_deep_to_manual(tmp_path: Path) -> None:
    """Pre-existing v2 DB migrates quick & deep decisions + profiles cleanly to manual."""
    from app.db.schema import SCHEMA_SQL

    db_path = tmp_path / "v2_decisions.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.execute("PRAGMA user_version = 2;")
        conn.executescript(
            """
            INSERT INTO users VALUES ('u1', 'a@example.com', 'A', '', 'admin', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO user_profiles VALUES ('u1', 'UTC', 'deep', '', '2026-01-01T00:00:00Z');
            INSERT INTO decisions (id, user_id, title, mode, status, current_step, created_at, updated_at)
            VALUES
              ('dec_q_unscored', 'u1', 'Quick Unscored', 'quick', 'active', 2, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
              ('dec_q_scored', 'u1', 'Quick Scored', 'quick', 'active', 2, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
              ('dec_q_done', 'u1', 'Quick Done', 'quick', 'decided', 3, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
              ('dec_deep', 'u1', 'Deep Choice', 'deep', 'active', 4, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'),
              ('dec_guided', 'u1', 'Guided Choice', 'guided', 'active', 3, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO decision_options (id, decision_id, user_id, title, created_at, updated_at)
            VALUES ('o1', 'dec_q_scored', 'u1', 'Opt A', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO decision_criteria (id, decision_id, user_id, name, created_at, updated_at)
            VALUES ('c1', 'dec_q_scored', 'u1', 'Crit A', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO decision_scores (decision_id, user_id, option_id, criterion_id, score, updated_at)
            VALUES ('dec_q_scored', 'u1', 'o1', 'c1', 5, '2026-01-01T00:00:00Z');
            """
        )
        conn.commit()
    finally:
        conn.close()

    db = DecisionsDB(db_path)
    assert db.get_profile("u1")["default_mode"] == "manual"
    q_unscored = db.get_decision_bundle("u1", "dec_q_unscored")
    q_scored = db.get_decision_bundle("u1", "dec_q_scored")
    q_done = db.get_decision_bundle("u1", "dec_q_done")
    deep_d = db.get_decision_bundle("u1", "dec_deep")
    guided_d = db.get_decision_bundle("u1", "dec_guided")
    assert q_unscored and q_unscored["mode"] == "manual" and q_unscored["current_step"] == 2
    assert q_scored and q_scored["mode"] == "manual" and q_scored["current_step"] == 4
    assert q_done and q_done["mode"] == "manual" and q_done["current_step"] == 5
    assert deep_d and deep_d["mode"] == "manual" and deep_d["current_step"] == 4
    assert guided_d and guided_d["mode"] == "guided" and guided_d["current_step"] == 3


def test_decisions_existing_v2_db_with_legacy_public_shares_upgrades_safely(tmp_path: Path) -> None:
    """Pre-existing v2 DB containing a legacy public_shares table upgrades cleanly to v3 without touching it."""
    from app.db.schema import SCHEMA_SQL

    db_path = tmp_path / "v2_with_legacy_shares.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.executescript(
            """
            CREATE TABLE public_shares (
                id TEXT PRIMARY KEY,
                user_email TEXT NOT NULL
            );
            INSERT INTO public_shares VALUES ('shr_legacy', 'a@example.com');
            PRAGMA user_version = 2;
            """
        )
        conn.commit()
    finally:
        conn.close()

    db = DecisionsDB(db_path)
    with db._connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 3
        row = conn.execute("SELECT id, user_email FROM public_shares WHERE id = 'shr_legacy'").fetchone()
    assert row is not None and row["user_email"] == "a@example.com"


def test_decisions_advisor_store_contract(tmp_path: Path) -> None:
    from toolbox_core.advisor_store import AdvisorStoreMixin

    db = DecisionsDB(tmp_path / "decisions_advisor.db")
    assert isinstance(db, AdvisorStoreMixin)
    u1 = db.upsert_user("alice@example.com", "Alice", "", "admin")["id"]
    u2 = db.upsert_user("bob@example.com", "Bob", "", "member")["id"]

    # Non-mutating get_thread never creates phantom rows on missing ID
    assert db.get_thread(u1, "thr_missing") is None
    assert db.list_threads(u1) == []

    th = db.create_thread(u1, extra={"decision_id": "dec_1"})
    assert th["decision_id"] == "dec_1"
    assert db.get_or_create_thread(u1, th["id"])["id"] == th["id"]
    assert db.get_thread(u2, th["id"]) is None
    assert db.update_thread_conversation_id(u1, th["id"], "conv_d1") is True
    loaded = db.get_thread(u1, th["id"])
    assert loaded is not None and loaded["conversation_id"] == "conv_d1"

    db.append_message(u1, th["id"], role="user", content="Compare Offer A vs Offer B")
    asst = db.append_message(
        u1,
        th["id"],
        role="assistant",
        content="Here is a criterion proposal.",
        proposals=[{"id": "prop_d1", "action": "add_criterion", "title": "Add Commute", "payload": {"name": "Commute", "decision_id": "dec_1"}}],
        model="gemini-helium",
    )
    assert len(db.list_messages(u1, th["id"])) == 2
    found = db.find_advisor_proposal(u1, "prop_d1")
    assert found is not None and found[0] == asst["id"]
    assert db.find_advisor_proposal(u2, "prop_d1") is None

    with pytest.raises(RuntimeError, match="abort"):
        with db.transaction():
            db.append_message(u1, th["id"], role="user", content="Rolled back")
            assert db.replace_advisor_proposal(u1, "prop_d1", {**found[1], "status": "applied"}) is True
            raise RuntimeError("abort")

    assert len(db.list_messages(u1, th["id"])) == 2
    after_rb = db.find_advisor_proposal(u1, "prop_d1")
    assert after_rb is not None and after_rb[1]["status"] == "pending"

    assert db.replace_advisor_proposal(u1, "prop_d1", {**found[1], "status": "applied"}, applied_result={"ok": True}) is True
    after_ok = db.find_advisor_proposal(u1, "prop_d1")
    assert after_ok is not None and after_ok[1]["status"] == "applied" and after_ok[1]["applied_result"] == {"ok": True}

    db.record_usage(u1, workflow="advisor_chat", model="gemini-helium", auth_mode="api_key", usage={"input_tokens": 300, "output_tokens": 200})
    usage = db.get_monthly_usage(u1)
    assert usage["total_tokens"] == 500 and usage["cost_usd"] > 0
    assert db.get_monthly_usage(None)["total_tokens"] == 500

    assert db.delete_thread(u2, th["id"]) is False
    assert db.delete_thread(u1, th["id"]) is True
    assert db.get_thread(u1, th["id"]) is None
