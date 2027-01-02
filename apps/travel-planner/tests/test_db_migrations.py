"""SQLiteDatabase chassis, atomic RMW transactions, and PRAGMA user_version tests for Travel Planner."""

from __future__ import annotations

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.db import Database
from toolbox_core.sqlite import SQLiteDatabase


def _table_cols(db: Database, table: str) -> set[str]:
    with db.connect() as conn:
        return {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def test_travel_db_pragmas_version_and_downgrade_refusal(tmp_path: Path) -> None:
    db_path = tmp_path / "travel.db"
    db = Database(db_path)
    assert isinstance(db, SQLiteDatabase)
    assert db.path == db.db_path == db_path

    with db.connect() as conn:
        assert str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower() == "wal"
        assert int(conn.execute("PRAGMA synchronous;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA foreign_keys;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA busy_timeout;").fetchone()[0]) > 0
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 4
        tables = {str(r["name"]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "api_usage" in tables
    assert "local_address" in _table_cols(db, "schedule_items")
    assert "proposals_json" in _table_cols(db, "turns")

    with db.connect() as conn:
        conn.execute("PRAGMA user_version = 99;")
    with pytest.raises(RuntimeError, match="refusing downgrade"):
        Database(db_path)


def test_travel_legacy_user_version_zero_upgrade_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_travel.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE trips (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                home_origin TEXT NOT NULL DEFAULT '',
                budget_notes TEXT NOT NULL DEFAULT '',
                current_stage TEXT NOT NULL DEFAULT 'destinations',
                model TEXT NOT NULL DEFAULT '',
                effort TEXT NOT NULL DEFAULT 'high',
                created_by_email TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE trip_legs (
                id TEXT PRIMARY KEY,
                trip_id TEXT NOT NULL,
                position INTEGER NOT NULL DEFAULT 0,
                name TEXT NOT NULL,
                region TEXT NOT NULL DEFAULT '',
                country TEXT NOT NULL DEFAULT '',
                start_date TEXT NOT NULL DEFAULT '',
                end_date TEXT NOT NULL DEFAULT '',
                nights INTEGER NOT NULL DEFAULT 0,
                lat REAL,
                lng REAL,
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE artifacts (
                id TEXT PRIMARY KEY,
                trip_id TEXT NOT NULL,
                slug TEXT NOT NULL,
                stage TEXT NOT NULL,
                template_type TEXT NOT NULL,
                title TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                leg_id TEXT NOT NULL DEFAULT '',
                data_json TEXT NOT NULL DEFAULT '{}',
                version INTEGER NOT NULL DEFAULT 1,
                created_by_email TEXT NOT NULL DEFAULT '',
                created_by_name TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE artifact_approvals (
                artifact_id TEXT NOT NULL,
                option_id TEXT NOT NULL DEFAULT '',
                user_email TEXT NOT NULL,
                user_name TEXT NOT NULL DEFAULT '',
                approved_at TEXT NOT NULL,
                PRIMARY KEY (artifact_id, option_id, user_email)
            );
            CREATE TABLE schedule_items (
                id TEXT PRIMARY KEY,
                trip_id TEXT NOT NULL,
                day_date TEXT NOT NULL DEFAULT '',
                day_index INTEGER,
                position INTEGER NOT NULL DEFAULT 0,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE schedule_item_approvals (
                item_id TEXT NOT NULL,
                user_email TEXT NOT NULL,
                user_name TEXT NOT NULL DEFAULT '',
                approved_at TEXT NOT NULL,
                PRIMARY KEY (item_id, user_email)
            );
            INSERT INTO trips (id, title, created_at, updated_at)
            VALUES ('trp_old', 'Kyoto Autumn', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO trip_legs (id, trip_id, position, name, country, created_at, updated_at)
            VALUES ('leg_old', 'trp_old', 0, 'Kyoto', 'Japan', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            """
        )
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 0
        conn.commit()
    finally:
        conn.close()

    db = Database(db_path)
    assert "vote" in _table_cols(db, "artifact_approvals")
    assert "vote" in _table_cols(db, "schedule_item_approvals")
    assert "timezone" in _table_cols(db, "trip_legs")
    assert "local_address" in _table_cols(db, "schedule_items")
    assert "proposals_json" in _table_cols(db, "turns")
    assert {"id", "user_id", "workflow", "model", "total_tokens", "cost_usd"} <= _table_cols(db, "api_usage")
    with db.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 4

    db2 = Database(db_path)
    legs = db2.list_legs("trp_old")
    assert len(legs) == 1 and legs[0]["name"] == "Kyoto" and legs[0]["timezone"] == ""

    # Simulated v1 DB (already migrated to user_version=1, without api_usage) upgrades cleanly to v4
    v1_path = tmp_path / "v1_travel.db"
    db_v1 = Database(v1_path)
    with db_v1.connect() as conn:
        conn.execute("DROP TABLE api_usage;")
        conn.execute("PRAGMA user_version = 1;")
    db_upgraded = Database(v1_path)
    assert {"id", "user_id", "workflow", "total_tokens", "cost_usd"} <= _table_cols(db_upgraded, "api_usage")
    assert "local_address" in _table_cols(db_upgraded, "schedule_items")
    assert "proposals_json" in _table_cols(db_upgraded, "turns")
    with db_upgraded.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 4

    # Simulated v2 DB (already at user_version=2, schedule_items missing local_address) upgrades cleanly to v4
    v2_path = tmp_path / "v2_travel.db"
    db_v2 = Database(v2_path)
    with db_v2.connect() as conn:
        conn.execute("INSERT INTO trips (id, title, created_at, updated_at) VALUES ('trp_v2', 'Kyoto', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');")
        conn.execute("ALTER TABLE schedule_items DROP COLUMN local_address;")
        conn.execute(
            """
            INSERT INTO schedule_items (id, trip_id, title, address, created_at, updated_at)
            VALUES ('itm_v2', 'trp_v2', 'Kikunoi Roan', '118 Nabeyacho, Kyoto', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            """
        )
        conn.execute("PRAGMA user_version = 2;")
    db_v3 = Database(v2_path)
    assert "local_address" in _table_cols(db_v3, "schedule_items")
    assert "proposals_json" in _table_cols(db_v3, "turns")
    with db_v3.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 4
    migrated_item = db_v3.get_schedule_item("trp_v2", "itm_v2")
    assert migrated_item is not None
    assert migrated_item["address"] == "118 Nabeyacho, Kyoto"
    assert migrated_item["local_address"] == ""
    # Re-opening is strictly idempotent
    db_v3_again = Database(v2_path)
    assert db_v3_again.get_schedule_item("trp_v2", "itm_v2")["local_address"] == ""


def test_travel_concurrent_create_turn_seq_and_rmw_atomicity(tmp_path: Path) -> None:
    db = Database(tmp_path / "travel_tx.db")
    user = db.upsert_user(email="alice@example.com", name="Alice", role="admin")
    trip = db.create_trip(title="Rome", created_by_email=user["email"])
    leg = db.create_leg(trip["id"], name="Rome", country="Italy")
    decision = db.create_decision(trip_id=trip["id"], stage="destinations", title="Rome")
    item = db.create_schedule_item(trip_id=trip["id"], title="Colosseum")

    # Concurrent create_turn calls must allocate strictly unique, gap-free seq numbers under BEGIN IMMEDIATE.
    n_workers = 8
    barrier = threading.Barrier(n_workers)

    def _spawn_turn(idx: int) -> int:
        barrier.wait(timeout=5.0)
        turn = db.create_turn(
            trip_id=trip["id"],
            user_id=user["id"],
            user_email=user["email"],
            user_name=user["name"],
            auth_mode="api_key",
            stage_context="destinations",
            user_prompt=f"Prompt {idx}",
            attachments=[],
            model="gemini-4-neon",
            effort="medium",
        )
        return int(turn["seq"])

    with ThreadPoolExecutor(max_workers=n_workers) as pool:
        seqs = sorted(fut.result() for fut in [pool.submit(_spawn_turn, i) for i in range(n_workers)])
    assert seqs == list(range(1, n_workers + 1))

    # Atomic rollback across RMW updates.
    with pytest.raises(RuntimeError, match="abort"):
        with db.transaction():
            db.update_leg(trip["id"], leg["id"], name="Mutated Leg")
            db.update_decision(trip["id"], decision["id"], title="Mutated Decision")
            db.update_schedule_item(trip["id"], item["id"], title="Mutated Activity")
            raise RuntimeError("abort")

    assert db.list_legs(trip["id"])[0]["name"] == "Rome"
    assert db.list_decisions(trip["id"])[0]["title"] == "Rome"
    sched = db.get_schedule_item(trip["id"], item["id"])
    assert sched is not None and sched["title"] == "Colosseum"
