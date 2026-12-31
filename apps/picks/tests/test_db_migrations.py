"""SQLiteDatabase chassis, atomic RMW transactions, and PRAGMA user_version tests for Picks."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from toolbox_core.sqlite import SQLiteDatabase

from app.db import SCHEMA_SQL, PicksDB


def test_picks_db_pragmas_version_and_downgrade_refusal(tmp_path: Path) -> None:
    db_path = tmp_path / "picks.db"
    db = PicksDB(db_path)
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
        PicksDB(db_path)


def test_picks_legacy_user_version_zero_upgrade_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_picks.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.execute(
            """
            INSERT INTO library_items (
                id, user_email, medium, title, title_norm, creator, creator_norm,
                status, created_at, updated_at
            ) VALUES (
                'itm_old', 'alice@example.com', 'book', 'Dune', 'dune', 'Frank Herbert', 'frank herbert',
                'want', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'
            )
            """
        )
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 0
        conn.commit()
    finally:
        conn.close()

    db = PicksDB(db_path)
    with db.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2
    item = db.get_item("alice@example.com", "itm_old")
    assert item is not None and item["title"] == "Dune"
    assert item["stack_rank"] is None
    assert item["in_progress"] is False

    # Re-instantiate and verify fast-path idempotency.
    db2 = PicksDB(db_path)
    with db2.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2
    assert db2.get_item("alice@example.com", "itm_old") is not None


def test_picks_v1_to_v2_additive_migration_and_idempotency(tmp_path: Path) -> None:
    """Pre-existing v1 DB without stack_rank/in_progress upgrades cleanly and idempotently to v2."""
    from app.db.schema import _migrate_v2_nightstand_stack

    db_path = tmp_path / "v1_picks.db"
    v1_schema = """
    CREATE TABLE library_items (
        id TEXT PRIMARY KEY,
        user_email TEXT NOT NULL,
        medium TEXT NOT NULL CHECK (medium IN ('book', 'movie')),
        title TEXT NOT NULL,
        title_norm TEXT NOT NULL,
        creator TEXT NOT NULL DEFAULT '',
        creator_norm TEXT NOT NULL DEFAULT '',
        translator TEXT NOT NULL DEFAULT '',
        release_year INTEGER,
        genres_json TEXT NOT NULL DEFAULT '[]',
        subgenre TEXT NOT NULL DEFAULT '',
        description TEXT NOT NULL DEFAULT '',
        cover_url TEXT NOT NULL DEFAULT '',
        trailer_url TEXT NOT NULL DEFAULT '',
        runtime_or_pages TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'want' CHECK (status IN ('want', 'consumed', 'passed')),
        rating TEXT NOT NULL DEFAULT '',
        pass_reason TEXT NOT NULL DEFAULT '',
        notes TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL DEFAULT 'manual',
        external_id TEXT NOT NULL DEFAULT '',
        external_url TEXT NOT NULL DEFAULT '',
        external_sync_status TEXT NOT NULL DEFAULT '',
        external_sync_error TEXT NOT NULL DEFAULT '',
        external_synced_at TEXT NOT NULL DEFAULT '',
        consumed_at TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    """
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(v1_schema)
        conn.execute(
            """
            INSERT INTO library_items (
                id, user_email, medium, title, title_norm, creator, creator_norm,
                status, created_at, updated_at
            ) VALUES (
                'itm_v1', 'alice@example.com', 'book', 'Piranesi', 'piranesi',
                'Susanna Clarke', 'susanna clarke', 'want',
                '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'
            )
            """
        )
        conn.execute("PRAGMA user_version = 1;")
        conn.commit()
    finally:
        conn.close()

    db = PicksDB(db_path)
    with db.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(library_items)").fetchall()}
        assert {"stack_rank", "in_progress"} <= cols
        indexes = {str(r[1]) for r in conn.execute("PRAGMA index_list(library_items)").fetchall()}
        assert "idx_library_stack" in indexes
        # Direct re-invocation of migration function must also be idempotent
        _migrate_v2_nightstand_stack(conn)

    item = db.get_item("alice@example.com", "itm_v1")
    assert item is not None
    assert item["title"] == "Piranesi"
    assert item["stack_rank"] is None
    assert item["in_progress"] is False

    # Pinning works immediately on upgraded rows
    pinned = db.patch_item("alice@example.com", "itm_v1", {"stack_rank": 1, "in_progress": True})
    assert pinned is not None
    assert pinned["stack_rank"] == 1
    assert pinned["in_progress"] is True

    # Re-opening DB preserves v2 schema and data idempotently
    db2 = PicksDB(db_path)
    reloaded = db2.get_item("alice@example.com", "itm_v1")
    assert reloaded is not None and reloaded["stack_rank"] == 1 and reloaded["in_progress"] is True


def test_picks_rmw_methods_atomic_inside_transaction(tmp_path: Path) -> None:
    db = PicksDB(tmp_path / "picks_tx.db")
    email = "alice@example.com"
    item, created = db.upsert_item(email, medium="book", title="Piranesi", creator="Susanna Clarke", status="want")
    assert created is True
    snap = dict(item)
    thread = db.create_advisor_thread(email, medium="book")
    db.append_advisor_message(
        thread["id"],
        role="assistant",
        content="Saved",
        proposals=[{"id": "prop_1", "action": "save_want", "status": "pending"}],
    )

    with pytest.raises(RuntimeError, match="abort"):
        with db.transaction():
            db.patch_item(email, item["id"], {"status": "consumed", "rating": "Great"})
            db.upsert_item(email, medium="book", title="Piranesi", creator="Susanna Clarke", notes="changed")
            db.restore_item_snapshot(email, item["id"], {**snap, "notes": "restored"})
            assert db.replace_advisor_proposal(email, "prop_1", {"id": "prop_1", "action": "save_want", "status": "applied"})
            raise RuntimeError("abort")

    after = db.get_item(email, item["id"])
    assert after is not None and after["status"] == "want" and after["notes"] == ""
    found = db.find_advisor_proposal(email, "prop_1")
    assert found is not None and found[1]["status"] == "pending"


def test_picks_advisor_store_contract(tmp_path: Path) -> None:
    from toolbox_core.advisor_store import AdvisorStoreMixin

    db = PicksDB(tmp_path / "picks_advisor.db")
    assert isinstance(db, AdvisorStoreMixin)
    alice, bob = "alice@example.com", "bob@example.com"

    # Non-mutating get_thread never creates phantom rows on missing ID
    assert db.get_thread(alice, "thr_missing") is None
    assert db.list_threads(alice) == []

    th = db.create_thread(alice, extra={"medium": "movie"})
    assert th["medium"] == "movie"
    assert db.get_or_create_thread(alice, th["id"])["id"] == th["id"]
    assert db.get_thread(bob, th["id"]) is None
    assert db.update_thread_conversation_id(alice, th["id"], "conv_p1") is True
    loaded = db.get_thread(alice, th["id"])
    assert loaded is not None and loaded["conversation_id"] == "conv_p1"

    db.append_message(alice, th["id"], role="user", content="Sharp 1980s neo-noir")
    asst = db.append_message(
        alice,
        th["id"],
        role="assistant",
        content="Watch Thief.",
        proposals=[{"id": "prop_p1", "action": "save_want", "title": "Save Thief", "payload": {"medium": "movie", "title": "Thief"}}],
        model="gemini-helium",
    )
    assert len(db.list_messages(alice, th["id"])) == 2
    found = db.find_advisor_proposal(alice, "prop_p1")
    assert found is not None and found[0] == asst["id"]
    assert db.find_advisor_proposal(bob, "prop_p1") is None

    with pytest.raises(RuntimeError, match="abort"):
        with db.transaction():
            db.append_message(alice, th["id"], role="user", content="Rolled back")
            assert db.replace_advisor_proposal(alice, "prop_p1", {**found[1], "status": "applied"}) is True
            raise RuntimeError("abort")

    assert len(db.list_messages(alice, th["id"])) == 2
    after_rb = db.find_advisor_proposal(alice, "prop_p1")
    assert after_rb is not None and after_rb[1]["status"] == "pending"

    assert db.replace_advisor_proposal(alice, "prop_p1", {**found[1], "status": "applied"}) is True
    after_ok = db.find_advisor_proposal(alice, "prop_p1")
    assert after_ok is not None and after_ok[1]["status"] == "applied"

    db.record_usage(alice, workflow="advisor_chat", model="gemini-helium", usage={"input_tokens": 400, "output_tokens": 100})
    u = db.get_monthly_usage(alice)
    assert u["total_tokens"] == 500 and u["cost_usd"] > 0
    assert db.get_monthly_usage(None)["total_tokens"] == 500

    assert db.delete_thread(bob, th["id"]) is False
    assert db.delete_thread(alice, th["id"]) is True
    assert db.get_thread(alice, th["id"]) is None
