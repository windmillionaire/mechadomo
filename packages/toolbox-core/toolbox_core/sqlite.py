"""Shared WAL-safe SQLite connection context manager with guaranteed close."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Generator
from contextlib import contextmanager, nullcontext
from pathlib import Path

DEFAULT_SQLITE_TIMEOUT = 30.0
DEFAULT_BUSY_TIMEOUT_MS = 10_000


def init_wal_mode(
    db_path: Path | str,
    *,
    timeout: float = DEFAULT_SQLITE_TIMEOUT,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
) -> None:
    """Ensure parent directory exists and enable SQLite WAL journal mode once."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=timeout, check_same_thread=False)
    try:
        conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)};")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
    finally:
        conn.close()


@contextmanager
def sqlite_connection(
    db_path: Path | str,
    *,
    timeout: float = DEFAULT_SQLITE_TIMEOUT,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    check_same_thread: bool = False,
    foreign_keys: bool = True,
) -> Generator[sqlite3.Connection, None, None]:
    """Open a SQLite connection, commit/rollback atomically, and always close the handle."""
    conn = sqlite3.connect(db_path, timeout=timeout, check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)};")
        if foreign_keys:
            conn.execute("PRAGMA foreign_keys = ON;")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


class SQLiteDatabase:
    """Group synchronous repository calls on one thread into a single write transaction."""

    def __init__(self, db_path: Path, *, serialize: bool = False) -> None:
        self.db_path = db_path
        # Some repositories serialize all accesses, including read-modify-write
        # methods outside explicit transactions. Preserve that contract.
        self._lock = threading.RLock() if serialize else nullcontext()
        self._local = threading.local()
        init_wal_mode(db_path)

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection, None, None]:
        current = getattr(self._local, "connection", None)
        if current is not None:
            yield current
        else:
            with self._lock, sqlite_connection(self.db_path) as conn:
                yield conn

    @contextmanager
    def transaction(self) -> Generator[sqlite3.Connection, None, None]:
        """Acquire the write lock before reading. Never hold this context across an await."""
        with self._connect() as conn:
            if conn.in_transaction:
                # A failed action in a batch rolls back just that action.
                conn.execute("SAVEPOINT nested_action")
                try:
                    yield conn
                except BaseException:
                    conn.execute("ROLLBACK TO nested_action")
                    raise
                finally:
                    conn.execute("RELEASE nested_action")
                return
            conn.execute("BEGIN IMMEDIATE")
            self._local.connection = conn
            try:
                yield conn
            finally:
                del self._local.connection


__all__ = [
    "DEFAULT_BUSY_TIMEOUT_MS",
    "DEFAULT_SQLITE_TIMEOUT",
    "SQLiteDatabase",
    "init_wal_mode",
    "sqlite_connection",
]
