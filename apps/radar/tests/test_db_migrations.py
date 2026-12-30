"""SQLiteDatabase chassis, atomic RMW transactions, and PRAGMA user_version tests for Radar."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from toolbox_core.sqlite import SQLiteDatabase

from app.db import RadarDB


def _table_cols(db: RadarDB, table: str) -> set[str]:
    with db.connect() as conn:
        return {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def test_radar_db_pragmas_version_and_downgrade_refusal(tmp_path: Path) -> None:
    db_path = tmp_path / "radar.db"
    db = RadarDB(db_path)
    assert isinstance(db, SQLiteDatabase)

    with db.connect() as conn:
        assert str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower() == "wal"
        assert int(conn.execute("PRAGMA synchronous;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA foreign_keys;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA busy_timeout;").fetchone()[0]) == 30_000
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2
        tables = {
            str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        }
        assert {"push_preferences", "push_subscriptions"} <= tables

    with db.connect() as conn:
        conn.execute("PRAGMA user_version = 99;")
    with pytest.raises(RuntimeError, match="refusing downgrade"):
        RadarDB(db_path)


def test_radar_legacy_user_version_zero_upgrade_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_radar.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE places (
                id TEXT PRIMARY KEY,
                user_email TEXT NOT NULL,
                name TEXT NOT NULL,
                name_norm TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'Restaurant',
                tags_json TEXT NOT NULL DEFAULT '[]',
                city TEXT NOT NULL DEFAULT '',
                city_norm TEXT NOT NULL DEFAULT '',
                area TEXT NOT NULL DEFAULT '',
                area_norm TEXT NOT NULL DEFAULT '',
                neighborhood TEXT NOT NULL DEFAULT '',
                neighborhood_norm TEXT NOT NULL DEFAULT '',
                address TEXT NOT NULL DEFAULT '',
                lat REAL,
                lng REAL,
                google_place_id TEXT NOT NULL DEFAULT '',
                google_maps_url TEXT NOT NULL DEFAULT '',
                website_url TEXT NOT NULL DEFAULT '',
                price_level TEXT NOT NULL DEFAULT '',
                business_status TEXT NOT NULL DEFAULT 'unknown',
                status TEXT NOT NULL DEFAULT 'want',
                rating TEXT NOT NULL DEFAULT '',
                pass_reason TEXT NOT NULL DEFAULT '',
                visit_count INTEGER NOT NULL DEFAULT 0,
                last_visited_at TEXT NOT NULL DEFAULT '',
                recommended_by TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'manual',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE events (
                id TEXT PRIMARY KEY,
                user_email TEXT NOT NULL,
                title TEXT NOT NULL,
                title_norm TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'Exhibit & Art',
                tags_json TEXT NOT NULL DEFAULT '[]',
                place_id TEXT DEFAULT NULL,
                venue_name TEXT NOT NULL DEFAULT '',
                venue_norm TEXT NOT NULL DEFAULT '',
                city TEXT NOT NULL DEFAULT '',
                city_norm TEXT NOT NULL DEFAULT '',
                area TEXT NOT NULL DEFAULT '',
                area_norm TEXT NOT NULL DEFAULT '',
                neighborhood TEXT NOT NULL DEFAULT '',
                neighborhood_norm TEXT NOT NULL DEFAULT '',
                address TEXT NOT NULL DEFAULT '',
                lat REAL,
                lng REAL,
                start_date TEXT NOT NULL DEFAULT '',
                end_date TEXT NOT NULL DEFAULT '',
                start_time TEXT NOT NULL DEFAULT '',
                end_time TEXT NOT NULL DEFAULT '',
                recurrence_note TEXT NOT NULL DEFAULT '',
                ticket_deadline TEXT NOT NULL DEFAULT '',
                ticket_url TEXT NOT NULL DEFAULT '',
                info_url TEXT NOT NULL DEFAULT '',
                cost_note TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'want',
                rating TEXT NOT NULL DEFAULT '',
                wrapup_dismissed INTEGER NOT NULL DEFAULT 0,
                recommended_by TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'manual',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            INSERT INTO places (id, user_email, name, name_norm, created_at, updated_at)
            VALUES ('plc_old', 'alice@example.com', 'Balthazar', 'balthazar', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            INSERT INTO events (id, user_email, title, title_norm, created_at, updated_at)
            VALUES ('evt_old', 'alice@example.com', 'Jazz Night', 'jazz night', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            """
        )
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 0
        conn.commit()
    finally:
        conn.close()

    db = RadarDB(db_path)
    assert "description" in _table_cols(db, "places")
    assert "description" in _table_cols(db, "events")
    with db.connect() as conn:
        assert int(conn.execute("PRAGMA user_version;").fetchone()[0]) == 2
        tables = {
            str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        }
        assert {"push_preferences", "push_subscriptions"} <= tables

    db2 = RadarDB(db_path)
    p = db2.get_place("alice@example.com", "plc_old")
    e = db2.get_event("alice@example.com", "evt_old")
    assert p is not None and p["name"] == "Balthazar" and p["description"] == ""
    assert e is not None and e["title"] == "Jazz Night" and e["description"] == ""


def test_radar_rmw_methods_atomic_inside_transaction(tmp_path: Path) -> None:
    db = RadarDB(tmp_path / "radar_tx.db")
    email = "alice@example.com"
    place, _ = db.upsert_place(email, name="Blue Hill", city="New York")
    event, _ = db.upsert_event(email, title="Tasting", venue_name="Blue Hill", city="New York")
    db.update_preferences(email, home_city="New York")

    with pytest.raises(RuntimeError, match="abort"):
        with db.transaction():
            db.update_place(email, place["id"], {"notes": "changed"})
            added = db.add_place_visit(email, place["id"], visited_on="2026-03-01", notes="great")
            assert added is not None
            db.delete_place_visit(email, place["id"], added[1]["id"])
            db.update_event(email, event["id"], {"notes": "changed"})
            db.update_preferences(email, home_city="Chicago")
            raise RuntimeError("abort")

    p_after = db.get_place(email, place["id"])
    e_after = db.get_event(email, event["id"])
    assert p_after is not None and p_after["notes"] == "" and p_after["visit_count"] == 0
    assert e_after is not None and e_after["notes"] == ""
    assert db.get_preferences(email)["home_city"] == "New York"


def test_radar_advisor_store_contract(tmp_path: Path) -> None:
    from toolbox_core.advisor_store import AdvisorStoreMixin

    db = RadarDB(tmp_path / "radar_advisor.db")
    assert isinstance(db, AdvisorStoreMixin)
    alice, bob = "alice@example.com", "bob@example.com"

    # Non-mutating get_thread never creates phantom rows on missing ID
    assert db.get_thread(alice, "thr_missing") is None
    assert db.list_threads(alice) == []

    th = db.create_thread(alice)
    assert db.get_or_create_thread(alice, th["id"])["id"] == th["id"]
    assert db.get_thread(bob, th["id"]) is None
    assert db.update_thread_conversation_id(alice, th["id"], "conv_1") is True
    loaded = db.get_thread(alice, th["id"])
    assert loaded is not None and loaded["conversation_id"] == "conv_1"

    db.append_message(alice, th["id"], role="user", content="Find jazz bars in Brooklyn")
    titled = db.get_thread(alice, th["id"])
    assert titled is not None and titled["title"] == "Find jazz bars in Brooklyn"

    asst = db.append_message(
        alice,
        th["id"],
        role="assistant",
        content="Try Smalls.",
        tool_trace=[{"tool": "places_search", "status": "ok"}],
        proposals=[{"id": "prop_r1", "action": "save_place", "title": "Save Smalls", "payload": {"name": "Smalls"}}],
        model="gemini-helium",
    )
    assert len(db.list_messages(alice, th["id"])) == 2
    found = db.find_advisor_proposal(alice, "prop_r1")
    assert found is not None and found[0] == asst["id"]
    assert db.find_advisor_proposal(bob, "prop_r1") is None

    # Atomic rollback of append_message + replace_advisor_proposal inside transaction
    with pytest.raises(RuntimeError, match="abort"):
        with db.transaction():
            db.append_message(alice, th["id"], role="user", content="Rolled back")
            assert db.replace_advisor_proposal(alice, "prop_r1", {**found[1], "status": "applied"}) is True
            raise RuntimeError("abort")

    assert len(db.list_messages(alice, th["id"])) == 2
    after_rb = db.find_advisor_proposal(alice, "prop_r1")
    assert after_rb is not None and after_rb[1]["status"] == "pending"

    assert db.replace_advisor_proposal(alice, "prop_r1", {**found[1], "status": "applied"}) is True
    after_ok = db.find_advisor_proposal(alice, "prop_r1")
    assert after_ok is not None and after_ok[1]["status"] == "applied"

    db.record_usage(alice, workflow="advisor_chat", model="gemini-helium", usage={"input_tokens": 300, "output_tokens": 200})
    u = db.get_monthly_usage(alice)
    assert u["total_tokens"] == 500 and u["cost_usd"] > 0
    assert db.get_monthly_usage(None)["total_tokens"] == 500

    assert db.delete_thread(bob, th["id"]) is False
    assert db.delete_thread(alice, th["id"]) is True
    assert db.get_thread(alice, th["id"]) is None
