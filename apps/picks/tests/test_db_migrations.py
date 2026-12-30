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
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 1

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
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 1
    item = db.get_item("alice@example.com", "itm_old")
    assert item is not None and item["title"] == "Dune"

    # Re-instantiate and verify fast-path idempotency.
    db2 = PicksDB(db_path)
    with db2.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 1
    assert db2.get_item("alice@example.com", "itm_old") is not None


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
