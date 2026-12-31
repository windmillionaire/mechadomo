"""SQLiteDatabase chassis, PRAGMA user_version legacy upgrade, and idempotency tests for Giving Planner."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.db import _SAMPLE_TABLES, Database
from toolbox_core.sqlite import SQLiteDatabase


def _table_cols(db: Database, table: str) -> set[str]:
    with db._conn() as conn:
        return {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def test_giving_db_pragmas_version_and_downgrade_refusal(tmp_path: Path) -> None:
    db_path = tmp_path / "giving.db"
    db = Database(db_path)
    assert isinstance(db, SQLiteDatabase)

    with db._conn() as conn:
        assert str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower() == "wal"
        assert int(conn.execute("PRAGMA synchronous;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA foreign_keys;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA busy_timeout;").fetchone()[0]) > 0
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2
    assert "cwa_received" in _table_cols(db, "grants")

    with db._conn() as conn:
        conn.execute("PRAGMA user_version = 99;")
    with pytest.raises(RuntimeError, match="refusing downgrade"):
        Database(db_path)


def test_giving_legacy_user_version_zero_upgrade_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_giving.db"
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
            CREATE TABLE organizations (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL,
                canonical_key TEXT NOT NULL,
                ein TEXT NOT NULL DEFAULT '',
                cause_bucket_id TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                verdict TEXT NOT NULL DEFAULT 'unreviewed',
                city TEXT NOT NULL DEFAULT '',
                state TEXT NOT NULL DEFAULT '',
                ntee_code TEXT NOT NULL DEFAULT '',
                website TEXT NOT NULL DEFAULT '',
                summary_notes TEXT NOT NULL DEFAULT '',
                last_reviewed_at TEXT NOT NULL DEFAULT '',
                propublica_synced_at TEXT NOT NULL DEFAULT '',
                propublica_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE contributions (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                import_batch_id TEXT,
                contrib_date TEXT NOT NULL,
                raw_date TEXT NOT NULL DEFAULT '',
                date_estimated INTEGER NOT NULL DEFAULT 0,
                asset_kind TEXT NOT NULL DEFAULT 'stock',
                asset_source TEXT NOT NULL DEFAULT '',
                symbol TEXT NOT NULL DEFAULT '',
                asset_description TEXT NOT NULL DEFAULT '',
                shares REAL,
                fmv_usd REAL NOT NULL,
                cost_basis_usd REAL,
                status TEXT NOT NULL DEFAULT 'complete',
                external_ref TEXT NOT NULL DEFAULT '',
                fingerprint TEXT NOT NULL DEFAULT '',
                memo TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            INSERT INTO users VALUES ('u1', 'u1@example.com', 'U1', '', 'admin', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO contributions (id, user_id, contrib_date, fmv_usd, created_at)
            VALUES ('c_old', 'u1', '2026-01-15', 1000.0, '2026-01-15T00:00:00Z');
            """
        )
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 0
        conn.commit()
    finally:
        conn.close()

    db = Database(db_path)
    assert "paired_fingerprint" in _table_cols(db, "contributions")
    for table in _SAMPLE_TABLES:
        assert "is_sample" in _table_cols(db, table)

    with db._conn() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2
    assert "cwa_received" in _table_cols(db, "grants")

    # Re-instantiate and verify idempotent fast-path + data preserved.
    db2 = Database(db_path)
    contribs = db2.list_contributions("u1")
    assert len(contribs) == 1 and contribs[0]["id"] == "c_old" and contribs[0]["fmv_usd"] == 1000.0


def test_giving_v1_to_v2_migration_adds_cwa_received_and_preserves_rows(tmp_path: Path) -> None:
    from app.db import SCHEMA_SQL, _migrate_v1_legacy_columns

    db_path = tmp_path / "v1_giving.db"
    v1_schema = SCHEMA_SQL.replace("cwa_received INTEGER NOT NULL DEFAULT 0,\n", "")
    assert "cwa_received" not in v1_schema
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(v1_schema)
        _migrate_v1_legacy_columns(conn)
        conn.executescript(
            """
            PRAGMA user_version = 1;
            INSERT INTO users VALUES ('u1', 'u1@example.com', 'U1', '', 'admin', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO organizations (id, user_id, name, canonical_key, ein, created_at, updated_at)
            VALUES ('o1', 'u1', 'Local Food Bank', 'local food bank', '123456789', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO grants (id, user_id, org_id, grant_date, amount_usd, channel, created_at)
            VALUES ('g1', 'u1', 'o1', '2026-03-10', 400.0, 'direct', '2026-03-10T00:00:00Z');
            """
        )
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 1
        conn.commit()
    finally:
        conn.close()

    db = Database(db_path)
    assert "cwa_received" in _table_cols(db, "grants")
    with db._conn() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2

    grants = db.list_grants("u1")
    assert len(grants) == 1
    assert grants[0]["id"] == "g1"
    assert grants[0]["amount_usd"] == 400.0
    assert grants[0]["cwa_received"] is False

    # Re-open idempotently and verify update persists
    updated = db.update_grant("u1", "g1", {"cwa_received": True})
    assert updated is not None and updated["cwa_received"] is True
    db2 = Database(db_path)
    assert db2.list_grants("u1")[0]["cwa_received"] is True


def test_giving_advisor_store_contract(tmp_path: Path) -> None:
    from toolbox_core.advisor_store import AdvisorStoreMixin

    db = Database(tmp_path / "giving_advisor.db")
    assert isinstance(db, AdvisorStoreMixin)
    u1 = db.upsert_user(email="alice@example.com", name="Alice", picture="", role="admin")["id"]
    u2 = db.upsert_user(email="bob@example.com", name="Bob", picture="", role="member")["id"]

    # Non-mutating get_thread never creates phantom rows on missing ID
    assert db.get_thread(u1, "thr_missing") is None
    assert db.list_threads(u1) == []

    th = db.create_thread(u1)
    assert db.get_or_create_thread(u1, th["id"])["id"] == th["id"]
    assert db.get_thread(u2, th["id"]) is None
    assert db.update_thread_conversation_id(u1, th["id"], "conv_g1") is True
    loaded = db.get_thread(u1, th["id"])
    assert loaded is not None and loaded["conversation_id"] == "conv_g1"

    db.append_message(u1, th["id"], role="user", content="Audit my global health grants")
    asst = db.append_message(
        u1,
        th["id"],
        role="assistant",
        content="Suggested grant update.",
        proposals=[{"id": "prop_g1", "action": "add_org", "title": "Add GiveDirectly", "payload": {"name": "GiveDirectly"}}],
        model="gemini-helium",
    )
    assert len(db.list_messages(u1, th["id"])) == 2
    found = db.find_advisor_proposal(u1, "prop_g1")
    assert found is not None and found[0] == asst["id"]
    assert db.find_advisor_proposal(u2, "prop_g1") is None

    with pytest.raises(RuntimeError, match="abort"):
        with db.transaction():
            db.append_message(u1, th["id"], role="user", content="Rolled back")
            assert db.replace_advisor_proposal(u1, "prop_g1", {**found[1], "status": "applied"}) is True
            raise RuntimeError("abort")

    assert len(db.list_messages(u1, th["id"])) == 2
    after_rb = db.find_advisor_proposal(u1, "prop_g1")
    assert after_rb is not None and after_rb[1]["status"] == "pending"

    assert db.replace_advisor_proposal(u1, "prop_g1", {**found[1], "status": "applied"}) is True
    after_ok = db.find_advisor_proposal(u1, "prop_g1")
    assert after_ok is not None and after_ok[1]["status"] == "applied"

    db.record_usage(u1, model="gemini-helium", auth_mode="api_key", input_tokens=300, output_tokens=200)
    usage = db.get_monthly_usage(u1)
    assert usage["total_tokens"] == 500 and usage["cost_usd"] > 0
    assert db.get_monthly_usage(None)["total_tokens"] == 500

    assert db.delete_thread(u2, th["id"]) is False
    assert db.delete_thread(u1, th["id"]) is True
    assert db.get_thread(u1, th["id"]) is None
