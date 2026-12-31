"""SQLiteDatabase chassis, PRAGMA user_version legacy upgrade, and idempotency tests for Portfolio Planner."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.db import Database
from toolbox_core.sqlite import SQLiteDatabase


def _table_cols(db: Database, table: str) -> set[str]:
    with db._conn() as conn:
        return {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def test_portfolio_db_pragmas_version_and_downgrade_refusal(tmp_path: Path) -> None:
    db_path = tmp_path / "portfolio.db"
    db = Database(db_path)
    assert isinstance(db, SQLiteDatabase)

    with db._conn() as conn:
        assert str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower() == "wal"
        assert int(conn.execute("PRAGMA synchronous;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA foreign_keys;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA busy_timeout;").fetchone()[0]) > 0
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2
    assert {
        "id",
        "user_id",
        "reviewed_at",
        "decision",
        "total_value_usd",
        "core_value_usd",
        "drift_count",
        "note",
        "created_at",
    } <= _table_cols(db, "review_logs")

    with db._conn() as conn:
        conn.execute("PRAGMA user_version = 99;")
    with pytest.raises(RuntimeError, match="refusing downgrade"):
        Database(db_path)


def test_portfolio_legacy_user_version_zero_upgrade_backfills_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_portfolio.db"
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
            CREATE TABLE policy_settings (
                user_id TEXT PRIMARY KEY,
                review_cadence TEXT NOT NULL DEFAULT 'quarterly',
                ips_notes TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );
            CREATE TABLE accounts (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL,
                institution TEXT NOT NULL DEFAULT '',
                account_mask TEXT NOT NULL DEFAULT '',
                account_type TEXT NOT NULL DEFAULT 'taxable_brokerage',
                tax_bucket TEXT NOT NULL DEFAULT 'taxable',
                notes TEXT NOT NULL DEFAULT '',
                archived INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE account_snapshots (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                account_id TEXT NOT NULL,
                as_of_date TEXT NOT NULL,
                source_type TEXT NOT NULL DEFAULT 'manual',
                source_filename TEXT NOT NULL DEFAULT '',
                raw_file_path TEXT NOT NULL DEFAULT '',
                reported_total_usd REAL,
                computed_total_usd REAL NOT NULL DEFAULT 0.0,
                reconciled INTEGER NOT NULL DEFAULT 1,
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE TABLE holdings (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                snapshot_id TEXT NOT NULL,
                account_id TEXT NOT NULL,
                ticker TEXT NOT NULL DEFAULT '',
                name TEXT NOT NULL,
                shares REAL,
                price_usd REAL,
                market_value_usd REAL NOT NULL,
                cost_basis_usd REAL,
                has_short_term_lots INTEGER NOT NULL DEFAULT 0,
                is_cash INTEGER NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE rebalance_plans (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                title TEXT NOT NULL,
                mode TEXT NOT NULL DEFAULT 'full_tax_aware',
                new_cash_usd REAL NOT NULL DEFAULT 0.0,
                min_trade_usd REAL NOT NULL DEFAULT 250.0,
                pricing_mode TEXT NOT NULL DEFAULT 'statement',
                status TEXT NOT NULL DEFAULT 'active',
                interim_applied_at TEXT NOT NULL DEFAULT '',
                summary_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE rebalance_actions (
                id TEXT PRIMARY KEY,
                plan_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                account_id TEXT,
                action TEXT NOT NULL,
                is_completed INTEGER NOT NULL DEFAULT 0,
                sort_order INTEGER NOT NULL DEFAULT 0,
                completed_at TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE chat_threads (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT 'Portfolio Advisor',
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
            INSERT INTO accounts VALUES ('acc_demo', 'u1', 'Fidelity Individual Brokerage', 'Fidelity', '****4821', 'taxable_brokerage', 'taxable', '[sample]', 0, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO account_snapshots VALUES ('snap_demo', 'u1', 'acc_demo', '2025-12-31', 'manual', '', '', 158800, 158800, 1, '', '2026-01-01T00:00:00Z');
            INSERT INTO holdings (id, user_id, snapshot_id, account_id, ticker, name, market_value_usd)
            VALUES
                ('h1', 'u1', 'snap_demo', 'acc_demo', 'SPAXX', 'Cash', 16000),
                ('h2', 'u1', 'snap_demo', 'acc_demo', 'VTI', 'US Total', 117600),
                ('h3', 'u1', 'snap_demo', 'acc_demo', 'VXUS', 'Intl', 25200);
            INSERT INTO rebalance_plans (id, user_id, title, interim_applied_at, created_at, updated_at)
            VALUES ('pln1', 'u1', 'Plan 1', '2026-01-10T00:00:00Z', '2026-01-01T00:00:00Z', '2026-01-10T00:00:00Z');
            INSERT INTO rebalance_actions (id, plan_id, user_id, account_id, action, is_completed, completed_at)
            VALUES ('act1', 'pln1', 'u1', 'acc_demo', 'buy', 1, '2026-01-05T00:00:00Z');
            """
        )
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 0
        conn.commit()
    finally:
        conn.close()

    db = Database(db_path)
    assert {
        "legacy_handling_mode",
        "whatif_basis",
        "current_age",
        "annual_spending_usd",
        "other_annual_income_usd",
        "outside_assets_json",
    } <= _table_cols(db, "policy_settings")
    assert {"is_sample", "is_auto_rebalancing"} <= _table_cols(db, "accounts")
    assert "is_sample" in _table_cols(db, "account_snapshots")
    assert "interim_snapshot_id" in _table_cols(db, "rebalance_actions")
    assert {"rebalance_policy", "daf_priority"} <= _table_cols(db, "holdings")
    assert {"daf_gift_usd", "cash_withdraw_usd"} <= _table_cols(db, "rebalance_plans")
    assert {"undo_payload_json", "meta_json"} <= _table_cols(db, "chat_proposals")
    assert "cost_usd" in _table_cols(db, "usage_logs")

    with db._conn() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2
        assert int(conn.execute("SELECT is_sample FROM account_snapshots WHERE id = 'snap_demo'").fetchone()[0]) == 1
        assert int(conn.execute("SELECT is_sample FROM accounts WHERE id = 'acc_demo'").fetchone()[0]) == 1
        assert (
            str(conn.execute("SELECT interim_snapshot_id FROM rebalance_actions WHERE id = 'act1'").fetchone()[0])
            == "legacy"
        )
    assert {"id", "user_id", "reviewed_at", "decision", "note"} <= _table_cols(db, "review_logs")

    # Fast-path idempotency: once at v2, resetting a column must NOT re-trigger the one-time backfill.
    with db._conn() as conn:
        conn.execute("UPDATE rebalance_actions SET interim_snapshot_id = '' WHERE id = 'act1'")
    db2 = Database(db_path)
    with db2._conn() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2
        assert str(conn.execute("SELECT interim_snapshot_id FROM rebalance_actions WHERE id = 'act1'").fetchone()[0]) == ""


def test_portfolio_v1_to_v2_review_logs_migration_and_isolation(tmp_path: Path) -> None:
    db_path = tmp_path / "v1_portfolio.db"
    # Seed a fresh DB then simulate a pre-existing v1 schema without review_logs
    db_seed = Database(db_path)
    alice = db_seed.upsert_user(email="alice@example.com", name="Alice", picture="", role="admin")
    bob = db_seed.upsert_user(email="bob@example.com", name="Bob", picture="", role="member")
    db_seed.update_policy(alice["id"], {"ips_notes": "Keep calm and carry on."})

    with db_seed._conn() as conn:
        conn.execute("DROP TABLE review_logs;")
        conn.execute("PRAGMA user_version = 1;")
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 1

    # Opening Database upgrades v1 -> v2 additively without disturbing existing policy/user data
    db = Database(db_path)
    with db._conn() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2
    assert db.get_policy(alice["id"])["ips_notes"] == "Keep calm and carry on."
    assert {"id", "user_id", "reviewed_at", "decision", "total_value_usd", "core_value_usd", "drift_count", "note"} <= _table_cols(
        db, "review_logs"
    )

    log1 = db.create_review_log(
        alice["id"],
        reviewed_at="2026-09-30",
        decision="Stayed the Course",
        total_value_usd=210000.0,
        core_value_usd=210000.0,
        drift_count=0,
        note="Q3 checkup complete.",
    )
    log2 = db.create_review_log(
        alice["id"],
        reviewed_at="2026-12-31",
        decision="Invalid Decision Fallback",
        total_value_usd=230000.0,
        core_value_usd=180000.0,
        drift_count=2,
        note="Fallback normalizes unknown decision cleanly.",
    )
    assert log1["decision"] == "Stayed the Course"
    assert log2["decision"] == "Stayed the Course"

    alice_logs = db.list_review_logs(alice["id"])
    assert [r["reviewed_at"] for r in alice_logs] == ["2026-12-31", "2026-09-30"]
    assert db.list_review_logs(bob["id"]) == []

    # Re-opening DB at v2 is strictly idempotent and preserves review_logs
    db_reopen = Database(db_path)
    assert len(db_reopen.list_review_logs(alice["id"])) == 2


def test_portfolio_advisor_store_contract(tmp_path: Path) -> None:
    from toolbox_core.advisor_store import AdvisorStoreMixin

    db = Database(tmp_path / "portfolio_advisor.db")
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
    assert db.update_thread_conversation_id(u1, th["id"], "conv_pf1") is True
    loaded = db.get_thread(u1, th["id"])
    assert loaded is not None and loaded["conversation_id"] == "conv_pf1"
    assert loaded["agy_conversation_id"] == "conv_pf1"

    db.append_message(u1, th["id"], role="user", content="Rebalance my Roth IRA")
    asst = db.append_message(
        u1,
        th["id"],
        role="assistant",
        content="Buy VTI to close drift.",
        proposals=[{"id": "prop_pf1", "action": "update_policy", "title": "Update Policy", "payload": {"min_trade_usd": 500}}],
    )
    assert len(db.list_messages(u1, th["id"])) == 2
    found = db.find_advisor_proposal(u1, "prop_pf1")
    assert found is not None and found[0] == asst["id"]
    assert db.find_advisor_proposal(u2, "prop_pf1") is None

    with pytest.raises(RuntimeError, match="abort"):
        with db.transaction():
            db.append_message(u1, th["id"], role="user", content="Rolled back")
            assert db.replace_advisor_proposal(u1, "prop_pf1", {**found[1], "status": "applied"}) is True
            raise RuntimeError("abort")

    assert len(db.list_messages(u1, th["id"])) == 2
    after_rb = db.find_advisor_proposal(u1, "prop_pf1")
    assert after_rb is not None and after_rb[1]["status"] == "pending"

    assert db.replace_advisor_proposal(u1, "prop_pf1", {**found[1], "status": "applied"}) is True
    after_ok = db.find_advisor_proposal(u1, "prop_pf1")
    assert after_ok is not None and after_ok[1]["status"] == "applied"

    db.record_usage(u1, workflow="chat", model="gemini-helium", auth_mode="api_key", usage={"input_tokens": 300, "output_tokens": 200})
    usage = db.get_monthly_usage(u1)
    assert usage["total_tokens"] == 500 and usage["cost_usd"] > 0
    assert db.get_monthly_usage(None)["total_tokens"] == 500

    assert db.delete_thread(u2, th["id"]) is False
    assert db.delete_thread(u1, th["id"]) is True
    assert db.get_thread(u1, th["id"]) is None
