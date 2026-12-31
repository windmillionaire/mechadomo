"""SQLiteDatabase chassis, PRAGMA user_version legacy upgrade, and idempotency tests for Spending Tracker."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.db import Database
from toolbox_core.sqlite import SQLiteDatabase


def _table_cols(db: Database, table: str) -> set[str]:
    with db._conn() as conn:
        return {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def test_spending_db_pragmas_version_and_downgrade_refusal(tmp_path: Path) -> None:
    db_path = tmp_path / "spending.db"
    db = Database(db_path)
    assert isinstance(db, SQLiteDatabase)

    with db._conn() as conn:
        assert str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower() == "wal"
        assert int(conn.execute("PRAGMA synchronous;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA foreign_keys;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA busy_timeout;").fetchone()[0]) > 0
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2
        tables = {
            str(r["name"])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        }
        assert "transaction_splits" in tables

    with db._conn() as conn:
        conn.execute("PRAGMA user_version = 99;")
    with pytest.raises(RuntimeError, match="refusing downgrade"):
        Database(db_path)


def test_spending_legacy_user_version_zero_upgrade_backfill_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_spending.db"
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
                last_login_at TEXT NOT NULL
            );
            CREATE TABLE user_settings (
                user_id TEXT PRIMARY KEY,
                opaque_threshold_usd REAL NOT NULL DEFAULT 250.0,
                life_notes TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );
            CREATE TABLE accounts (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL,
                institution TEXT NOT NULL DEFAULT 'Chase',
                account_mask TEXT NOT NULL DEFAULT '',
                account_type TEXT NOT NULL DEFAULT 'checking',
                entity_scope TEXT NOT NULL DEFAULT 'personal',
                notes TEXT NOT NULL DEFAULT '',
                archived INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE imports (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                account_id TEXT NOT NULL,
                filename TEXT NOT NULL,
                detected_format TEXT NOT NULL DEFAULT '',
                rows_total INTEGER NOT NULL DEFAULT 0,
                rows_inserted INTEGER NOT NULL DEFAULT 0,
                rows_duplicate INTEGER NOT NULL DEFAULT 0,
                rows_skipped INTEGER NOT NULL DEFAULT 0,
                date_min TEXT NOT NULL DEFAULT '',
                date_max TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE TABLE chat_threads (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT 'Finance Advisor',
                agy_conversation_id TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE chat_messages (
                id TEXT PRIMARY KEY,
                thread_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                steps_json TEXT NOT NULL DEFAULT '[]',
                context_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            );
            CREATE TABLE chat_proposals (
                id TEXT PRIMARY KEY,
                thread_id TEXT NOT NULL,
                message_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                proposal_type TEXT NOT NULL,
                title TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                payload_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                applied_at TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE usage_logs (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                email TEXT NOT NULL,
                user_role TEXT NOT NULL,
                auth_mode TEXT NOT NULL DEFAULT 'subscription',
                workflow TEXT NOT NULL DEFAULT 'chat',
                model TEXT NOT NULL DEFAULT '',
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                cached_tokens INTEGER NOT NULL DEFAULT 0,
                total_tokens INTEGER NOT NULL DEFAULT 0,
                duration_seconds REAL NOT NULL DEFAULT 0.0,
                created_at TEXT NOT NULL
            );
            INSERT INTO users VALUES ('u1', 'u1@example.com', 'U1', '', 'admin', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO accounts VALUES ('acc_s', 'u1', 'Chase Personal Checking', 'Chase', '****4120', 'checking', 'personal', '[sample]', 0, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO accounts VALUES ('acc_r', 'u1', 'Real Checking', 'Chase', '****9999', 'checking', 'personal', '', 0, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO imports (id, user_id, account_id, filename, created_at)
            VALUES ('imp_s', 'u1', 'acc_s', 'sample_chase_personal_checking.csv', '2026-01-01T00:00:00Z');
            INSERT INTO imports (id, user_id, account_id, filename, created_at)
            VALUES ('imp_r', 'u1', 'acc_r', 'real_jan.csv', '2026-01-01T00:00:00Z');
            """
        )
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 0
        conn.commit()
    finally:
        conn.close()

    db = Database(db_path)
    assert "llc_label" in _table_cols(db, "user_settings")
    assert "is_sample" in _table_cols(db, "accounts")
    assert "is_sample" in _table_cols(db, "imports")
    assert {"undo_payload_json", "meta_json"} <= _table_cols(db, "chat_proposals")
    assert "cost_usd" in _table_cols(db, "usage_logs")

    with db._conn() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2
        tables = {
            str(r["name"])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        }
        assert "transaction_splits" in tables
        acc_flags = {r["id"]: int(r["is_sample"]) for r in conn.execute("SELECT id, is_sample FROM accounts").fetchall()}
        imp_flags = {r["id"]: int(r["is_sample"]) for r in conn.execute("SELECT id, is_sample FROM imports").fetchall()}
    assert acc_flags == {"acc_s": 1, "acc_r": 0}
    assert imp_flags == {"imp_s": 1, "imp_r": 0}

    # Fast-path idempotency: once at v2, manual changes must not be overwritten by one-time backfill.
    with db._conn() as conn:
        conn.execute("UPDATE imports SET is_sample = 0 WHERE id = 'imp_s'")
    db2 = Database(db_path)
    with db2._conn() as conn:
        assert int(conn.execute("SELECT is_sample FROM imports WHERE id = 'imp_s'").fetchone()[0]) == 0


def test_spending_v1_to_v2_migration_and_split_cascade(tmp_path: Path) -> None:
    """Upgrading a pre-existing v1 DB adds transaction_splits idempotently with ON DELETE CASCADE."""
    db_path = tmp_path / "v1_spending.db"
    db_seed = Database(db_path)
    user = db_seed.upsert_user(email="mig@example.com", name="Mig", picture="", role="admin")
    acc = db_seed.create_account(user["id"], name="Chase Checking", entity_scope="personal")
    cats = db_seed.list_categories(user["id"])
    cat_a = cats[0]["id"]
    cat_b = cats[1]["id"]
    tx = db_seed.create_manual_transaction(
        user["id"],
        account_id=acc["id"],
        tx_date="2026-04-10",
        merchant_name="Costco",
        merchant_key="COSTCO",
        amount_usd=-200.0,
        flow_kind="expense",
        entity_scope="personal",
        category_id=cat_a,
    )

    # Simulate a pre-v2 database at PRAGMA user_version = 1 with no transaction_splits table
    with db_seed._conn() as conn:
        conn.execute("DROP TABLE transaction_splits")
        conn.execute("PRAGMA user_version = 1;")

    upgraded = Database(db_path)
    with upgraded._conn() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2
        cols = _table_cols(upgraded, "transaction_splits")
        assert {"id", "user_id", "parent_tx_id", "category_id", "entity_scope", "flow_kind", "is_one_off", "amount_usd", "memo", "sort_order"} <= cols

    # Re-opening is idempotent and supports split inserts + parent delete cascade
    upgraded_again = Database(db_path)
    split_tx = upgraded_again.replace_transaction_splits(
        user["id"],
        tx["id"],
        [
            {"category_id": cat_a, "entity_scope": "personal", "flow_kind": "expense", "is_one_off": False, "amount_usd": -120.0, "memo": "Groceries"},
            {"category_id": cat_b, "entity_scope": "personal", "flow_kind": "expense", "is_one_off": False, "amount_usd": -80.0, "memo": "Supplies"},
        ],
    )
    assert split_tx is not None and split_tx["is_split"] is True
    assert len(split_tx["splits"]) == 2
    assert len(upgraded_again.get_transaction_splits(user["id"], tx["id"])) == 2

    assert upgraded_again.delete_transaction(user["id"], tx["id"]) is True
    with upgraded_again._conn() as conn:
        rem = conn.execute("SELECT COUNT(*) FROM transaction_splits WHERE parent_tx_id = ?", (tx["id"],)).fetchone()[0]
    assert int(rem) == 0


def test_spending_advisor_store_contract(tmp_path: Path) -> None:
    from toolbox_core.advisor_store import AdvisorStoreMixin

    db = Database(tmp_path / "spending_advisor.db")
    assert isinstance(db, AdvisorStoreMixin)
    u1 = db.upsert_user(email="alice@example.com", name="Alice", picture="", role="admin")["id"]
    u2 = db.upsert_user(email="bob@example.com", name="Bob", picture="", role="member")["id"]

    # Non-mutating get_thread never creates phantom rows on missing ID (with or without existing threads)
    before_ids = [t["id"] for t in db.list_threads(u1)]
    assert db.get_thread(u1, "thr_missing") is None
    assert [t["id"] for t in db.list_threads(u1)] == before_ids
    for tid in before_ids:
        assert db.delete_thread(u1, tid) is True
    assert db.get_thread(u1, "thr_missing_empty") is None
    assert db.list_threads(u1) == []

    th = db.create_thread(u1)
    assert db.get_or_create_thread(u1, th["id"])["id"] == th["id"]
    assert db.get_thread(u2, th["id"]) is None
    assert db.update_thread_conversation_id(u1, th["id"], "conv_sp1") is True
    loaded = db.get_thread(u1, th["id"])
    assert loaded is not None and loaded["conversation_id"] == "conv_sp1"
    assert loaded["agy_conversation_id"] == "conv_sp1"

    db.append_message(u1, th["id"], role="user", content="Where did dining spend spike?")
    asst = db.append_message(
        u1,
        th["id"],
        role="assistant",
        content="Add a merchant rule.",
        proposals=[{"id": "prop_sp1", "action": "add_rule", "title": "Add Coffee Rule", "payload": {"pattern": "BLUE BOTTLE"}}],
    )
    assert len(db.list_messages(u1, th["id"])) == 2
    found = db.find_advisor_proposal(u1, "prop_sp1")
    assert found is not None and found[0] == asst["id"]
    assert db.find_advisor_proposal(u2, "prop_sp1") is None

    with pytest.raises(RuntimeError, match="abort"):
        with db.transaction():
            db.append_message(u1, th["id"], role="user", content="Rolled back")
            assert db.replace_advisor_proposal(u1, "prop_sp1", {**found[1], "status": "applied"}) is True
            raise RuntimeError("abort")

    assert len(db.list_messages(u1, th["id"])) == 2
    after_rb = db.find_advisor_proposal(u1, "prop_sp1")
    assert after_rb is not None and after_rb[1]["status"] == "pending"

    assert db.replace_advisor_proposal(u1, "prop_sp1", {**found[1], "status": "applied"}) is True
    after_ok = db.find_advisor_proposal(u1, "prop_sp1")
    assert after_ok is not None and after_ok[1]["status"] == "applied"

    db.record_usage(u1, workflow="chat", model="gemini-helium", auth_mode="api_key", usage={"input_tokens": 300, "output_tokens": 200})
    usage = db.get_monthly_usage(u1)
    assert usage["total_tokens"] == 500 and usage["cost_usd"] > 0
    assert db.get_monthly_usage(None)["total_tokens"] == 500

    assert db.delete_thread(u2, th["id"]) is False
    assert db.delete_thread(u1, th["id"]) is True
    assert db.get_thread(u1, th["id"]) is None
