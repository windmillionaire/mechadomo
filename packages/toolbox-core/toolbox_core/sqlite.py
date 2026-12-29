"""Shared WAL-safe SQLite connection context manager with guaranteed close."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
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
) -> Iterator[sqlite3.Connection]:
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


__all__ = [
    "DEFAULT_BUSY_TIMEOUT_MS",
    "DEFAULT_SQLITE_TIMEOUT",
    "init_wal_mode",
    "sqlite_connection",
]
