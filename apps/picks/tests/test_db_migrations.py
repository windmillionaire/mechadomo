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
