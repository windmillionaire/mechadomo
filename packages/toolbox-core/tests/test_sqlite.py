"""Comprehensive tests for toolbox_core.sqlite hardening, savepoints, and versioned migrations."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import toolbox_core
from toolbox_core.sqlite import (
    Migration,
    SQLiteDatabase,
    ensure_columns,
    init_wal_mode,
    run_migrations,
    sqlite_connection,
)


def test_sqlite_top_level_exports() -> None:
    for sym in ("SQLiteDatabase", "Migration", "ensure_columns", "run_migrations"):
        assert hasattr(toolbox_core, sym)


@pytest.mark.parametrize(
    ("mode", "expected_pragma_int"),
    [
        ("OFF", 0),
        ("normal", 1),
        ("NORMAL", 1),
        ("FULL", 2),
        ("EXTRA", 3),
    ],
)
def test_sqlite_connection_applies_synchronous_pragma_per_connection(
    tmp_path: Path,
    mode: str,
    expected_pragma_int: int,
) -> None:
    db_path = tmp_path / "sync.db"
    init_wal_mode(db_path)

    with sqlite_connection(db_path, synchronous=mode) as conn:
        actual = int(conn.execute("PRAGMA synchronous;").fetchone()[0])
    assert actual == expected_pragma_int

    # Default sqlite_connection sets NORMAL (1) rather than SQLite's connection default FULL (2).
    with sqlite_connection(db_path) as conn:
        assert int(conn.execute("PRAGMA synchronous;").fetchone()[0]) == 1


def test_sqlite_invalid_synchronous_mode_rejected(tmp_path: Path) -> None:
    db_path = tmp_path / "bad_sync.db"
    with pytest.raises(ValueError, match="synchronous"):
        init_wal_mode(db_path, synchronous="INVALID")
    with pytest.raises(ValueError, match="synchronous"):
        with sqlite_connection(db_path, synchronous="NORMAL; DROP TABLE x"):
            pass
    with pytest.raises(ValueError, match="synchronous"):
        SQLiteDatabase(db_path, synchronous="BOGUS")


def test_sqlite_connection_rolls_back_on_base_exception(tmp_path: Path) -> None:
    db_path = tmp_path / "cancel.db"
    init_wal_mode(db_path)
    with sqlite_connection(db_path) as conn:
        conn.execute("CREATE TABLE notes (body TEXT)")
        conn.execute("INSERT INTO notes VALUES ('kept')")

    raw_conn: sqlite3.Connection | None = None
    with pytest.raises(asyncio.CancelledError):
        with sqlite_connection(db_path) as conn:
            raw_conn = conn
            conn.execute("INSERT INTO notes VALUES ('cancelled')")
            raise asyncio.CancelledError()

    assert raw_conn is not None
    with pytest.raises(sqlite3.ProgrammingError):
        raw_conn.execute("SELECT 1")

    with sqlite_connection(db_path) as conn:
        rows = [r["body"] for r in conn.execute("SELECT body FROM notes").fetchall()]
    assert rows == ["kept"]


def test_sqlite_database_connect_alias_kwargs_and_deep_nested_savepoints(tmp_path: Path) -> None:
    db = SQLiteDatabase(
        tmp_path / "nested.db",
        serialize=True,
        timeout=15.0,
        busy_timeout_ms=5_000,
        synchronous="NORMAL",
    )
    with db.connect() as conn:
        assert int(conn.execute("PRAGMA synchronous;").fetchone()[0]) == 1
        assert int(conn.execute("PRAGMA busy_timeout;").fetchone()[0]) == 5_000
        conn.execute("CREATE TABLE events (label TEXT)")

    # 3-level nested transaction with unique per-thread tb_sp_<N> savepoints.
    with db.transaction() as c1:
        c1.execute("INSERT INTO events VALUES ('outer')")
        with db.connect() as shared:
            assert shared is c1
        with db.transaction() as c2:
            assert c2 is c1
            c2.execute("INSERT INTO events VALUES ('mid-keep')")
            with pytest.raises(RuntimeError):
                with db.transaction() as c3:
                    c3.execute("INSERT INTO events VALUES ('inner-rollback')")
                    raise RuntimeError("inner fail")
            # Another sequential sibling savepoint at depth 2 succeeds cleanly.
            with db.transaction() as c4:
                c4.execute("INSERT INTO events VALUES ('inner-keep')")
        # CancelledError inside a nested savepoint rolls back only that savepoint if caught.
        with pytest.raises(asyncio.CancelledError):
            with db.transaction() as c5:
                c5.execute("INSERT INTO events VALUES ('cancelled-nested')")
                raise asyncio.CancelledError()

    with db.connect() as conn:
        labels = [r["label"] for r in conn.execute("SELECT label FROM events").fetchall()]
    assert labels == ["outer", "mid-keep", "inner-keep"]

    # CancelledError escaping outer transaction rolls back the entire transaction.
    with pytest.raises(asyncio.CancelledError):
        with db.transaction() as c_outer:
            c_outer.execute("INSERT INTO events VALUES ('outer-cancelled')")
            raise asyncio.CancelledError()

    with db.connect() as conn:
        labels_after = [r["label"] for r in conn.execute("SELECT label FROM events").fetchall()]
    assert labels_after == ["outer", "mid-keep", "inner-keep"]


def test_ensure_columns_idempotent_and_validates_identifiers(tmp_path: Path) -> None:
    db = SQLiteDatabase(tmp_path / "cols.db")
    with db.connect() as conn:
        conn.execute("CREATE TABLE items (id TEXT PRIMARY KEY, name TEXT)")

        added_first = ensure_columns(
            conn,
            "items",
            [
                ("tag", "TEXT NOT NULL DEFAULT ''"),
                ("score", "INTEGER NOT NULL DEFAULT 0"),
            ],
        )
        assert added_first == {"tag", "score"}

        # Mapping input and duplicate existing column -> returns only newly added column.
        added_second = ensure_columns(
            conn,
            "items",
            {
                "tag": "TEXT NOT NULL DEFAULT ''",
                "is_sample": "INTEGER NOT NULL DEFAULT 0",
            },
        )
        assert added_second == {"is_sample"}

        # Third call with all columns already present returns empty set.
        assert ensure_columns(conn, "items", [("tag", "TEXT"), ("is_sample", "INTEGER")]) == set()

        with pytest.raises(ValueError, match="table name"):
            ensure_columns(conn, "items; DROP TABLE items", [("x", "TEXT")])
        with pytest.raises(ValueError, match="column name"):
            ensure_columns(conn, "items", [("bad-col", "TEXT")])


def test_migration_validation_and_upgrade_alias() -> None:
    def _noop(_conn: sqlite3.Connection) -> None:
        return None

    m1 = Migration(1, "v1", _noop)
    assert m1.up is _noop and m1.upgrade is _noop

    m2 = Migration(version=2, name="v2", upgrade=_noop)
    assert m2.up is _noop and m2.upgrade is _noop

    with pytest.raises(ValueError):
        Migration(0, "bad", _noop)
    with pytest.raises(ValueError):
        Migration(True, "bool", _noop)
    with pytest.raises(ValueError):
        Migration(1, "   ", _noop)
    with pytest.raises(ValueError):
        Migration(1, "missing_fn")
    with pytest.raises(ValueError):
        Migration(1, "conflict", up=_noop, upgrade=lambda _c: None)


def test_run_migrations_legacy_user_version_zero_backfill_and_fast_path(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    # Simulate an existing production DB created before user_version tracking (version == 0).
    init_wal_mode(db_path)
    with sqlite_connection(db_path) as conn:
        conn.execute("CREATE TABLE records (id TEXT PRIMARY KEY, title TEXT NOT NULL)")
        conn.execute("INSERT INTO records (id, title) VALUES ('r1', 'Demo item')")
        assert int(conn.execute("PRAGMA user_version").fetchone()[0]) == 0

    baseline_sql = """
    CREATE TABLE IF NOT EXISTS records (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        is_sample INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS settings (
        k TEXT PRIMARY KEY,
        v TEXT NOT NULL
    );
    """

    calls = {"v1": 0, "backfill": 0, "v2": 0}

    def _v1(conn: sqlite3.Connection) -> None:
        calls["v1"] += 1
        added = ensure_columns(conn, "records", [("is_sample", "INTEGER NOT NULL DEFAULT 0")])
        if "is_sample" in added:
            calls["backfill"] += 1
            conn.execute("UPDATE records SET is_sample = 1 WHERE title LIKE 'Demo%'")

    def _v2(conn: sqlite3.Connection) -> None:
        calls["v2"] += 1
        ensure_columns(conn, "records", [("notes", "TEXT NOT NULL DEFAULT ''")])

    db = SQLiteDatabase(db_path)
    migrations = [Migration(1, "legacy_catchup", _v1), Migration(2, "add_notes", _v2)]

    final_ver = run_migrations(db, migrations, baseline_sql=baseline_sql)
    assert final_ver == 2
    assert calls == {"v1": 1, "backfill": 1, "v2": 1}

    with db.connect() as conn:
        assert int(conn.execute("PRAGMA user_version").fetchone()[0]) == 2
        row = conn.execute("SELECT id, title, is_sample, notes FROM records WHERE id = 'r1'").fetchone()
        assert dict(row) == {"id": "r1", "title": "Demo item", "is_sample": 1, "notes": ""}

    # Fast-path: second run does NOT execute any migrations again.
    assert run_migrations(db, migrations, baseline_sql=baseline_sql) == 2
    assert calls == {"v1": 1, "backfill": 1, "v2": 1}


def test_run_migrations_refuses_downgrade_and_rolls_back_on_failure(tmp_path: Path) -> None:
    db = SQLiteDatabase(tmp_path / "rollback.db")

    def _v1(conn: sqlite3.Connection) -> None:
        conn.execute("CREATE TABLE items (id TEXT PRIMARY KEY)")

    def _v2_fails(conn: sqlite3.Connection) -> None:
        ensure_columns(conn, "items", [("broken_col", "TEXT NOT NULL DEFAULT ''")])
        conn.execute("INSERT INTO items (id, broken_col) VALUES ('i1', 'x')")
        raise RuntimeError("boom during v2")

    with pytest.raises(RuntimeError, match="boom during v2"):
        run_migrations(db, [Migration(1, "init", _v1), Migration(2, "fail", _v2_fails)])

    # v1 committed, v2 rolled back completely (both DDL and row), user_version stayed at 1.
    with db.connect() as conn:
        assert int(conn.execute("PRAGMA user_version").fetchone()[0]) == 1
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(items)").fetchall()}
        assert cols == {"id"}
        assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0

    # Downgrade refusal: bump DB version to 5 and try running migrations targeting v1.
    with db.connect() as conn:
        conn.execute("PRAGMA user_version = 5")
    with pytest.raises(RuntimeError, match="refusing downgrade"):
        run_migrations(db, [Migration(1, "init", _v1)])

    # Out-of-order / duplicate versions rejected before touching DB.
    with pytest.raises(ValueError, match="strictly ascending"):
        run_migrations(db, [Migration(2, "two", _v1), Migration(1, "one", _v1)])
    with pytest.raises(ValueError, match="strictly ascending"):
        run_migrations(db, [Migration(1, "a", _v1), Migration(1, "b", _v1)])


def test_run_migrations_concurrent_startups_execute_each_step_once(tmp_path: Path) -> None:
    db_path = tmp_path / "concurrent.db"
    db = SQLiteDatabase(db_path)
    lock = threading.Lock()
    run_count = {"v1": 0}
    barrier = threading.Barrier(6)

    def _v1(conn: sqlite3.Connection) -> None:
        with lock:
            run_count["v1"] += 1
        conn.execute("CREATE TABLE IF NOT EXISTS widgets (id TEXT PRIMARY KEY)")
        conn.execute("INSERT INTO widgets (id) VALUES ('seeded-once')")

    def _worker() -> int:
        barrier.wait(timeout=5.0)
        return run_migrations(db, [Migration(1, "seed", _v1)])

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = [fut.result() for fut in [pool.submit(_worker) for _ in range(6)]]

    assert results == [1] * 6
    assert run_count["v1"] == 1
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM widgets").fetchone()[0] == 1
