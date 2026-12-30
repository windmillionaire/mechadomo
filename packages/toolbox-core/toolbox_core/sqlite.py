"""Shared WAL-safe SQLite connection context manager, transactions, and versioned migrations."""

from __future__ import annotations

import re
import sqlite3
import threading
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path

DEFAULT_SQLITE_TIMEOUT = 30.0
DEFAULT_BUSY_TIMEOUT_MS = 10_000
VALID_SYNCHRONOUS_MODES: frozenset[str] = frozenset({"OFF", "NORMAL", "FULL", "EXTRA"})

_SQL_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _validate_synchronous(synchronous: str) -> str:
    mode = (synchronous or "NORMAL").strip().upper()
    if mode not in VALID_SYNCHRONOUS_MODES:
        valid = ", ".join(sorted(VALID_SYNCHRONOUS_MODES))
        raise ValueError(f"Invalid SQLite synchronous mode {synchronous!r} (expected one of: {valid}).")
    return mode


def _validate_sql_identifier(name: str, label: str = "identifier") -> str:
    clean = (name or "").strip()
    if not clean or not _SQL_IDENT_RE.match(clean):
        raise ValueError(f"Invalid SQL {label}: {name!r}")
    return clean


def init_wal_mode(
    db_path: Path | str,
    *,
    timeout: float = DEFAULT_SQLITE_TIMEOUT,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    synchronous: str = "NORMAL",
) -> None:
    """Ensure parent directory exists and enable SQLite WAL journal mode once."""
    sync_mode = _validate_synchronous(synchronous)
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=timeout, check_same_thread=False)
    try:
        conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)};")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute(f"PRAGMA synchronous = {sync_mode};")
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
    synchronous: str = "NORMAL",
) -> Generator[sqlite3.Connection, None, None]:
    """Open a SQLite connection, commit/rollback atomically, and always close the handle."""
    sync_mode = _validate_synchronous(synchronous)
    conn = sqlite3.connect(db_path, timeout=timeout, check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)};")
        conn.execute(f"PRAGMA synchronous = {sync_mode};")
        if foreign_keys:
            conn.execute("PRAGMA foreign_keys = ON;")
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


class SQLiteDatabase:
    """Group synchronous repository calls on one thread into a single write transaction."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        serialize: bool = False,
        timeout: float = DEFAULT_SQLITE_TIMEOUT,
        busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
        synchronous: str = "NORMAL",
    ) -> None:
        self.db_path = Path(db_path)
        self._timeout = float(timeout)
        self._busy_timeout_ms = int(busy_timeout_ms)
        self._synchronous = _validate_synchronous(synchronous)
        # Some repositories serialize all accesses, including read-modify-write
        # methods outside explicit transactions. Preserve that contract.
        self._lock = threading.RLock() if serialize else nullcontext()
        self._local = threading.local()
        init_wal_mode(
            self.db_path,
            timeout=self._timeout,
            busy_timeout_ms=self._busy_timeout_ms,
            synchronous=self._synchronous,
        )

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection, None, None]:
        current = getattr(self._local, "connection", None)
        if current is not None:
            yield current
        else:
            with self._lock, sqlite_connection(
                self.db_path,
                timeout=self._timeout,
                busy_timeout_ms=self._busy_timeout_ms,
                synchronous=self._synchronous,
            ) as conn:
                yield conn

    connect = _connect

    @contextmanager
    def transaction(self) -> Generator[sqlite3.Connection, None, None]:
        """Acquire the write lock before reading. Never hold this context across an await."""
        with self._connect() as conn:
            if conn.in_transaction:
                # Unique per-thread savepoint name so nested transactions roll back cleanly.
                seq = int(getattr(self._local, "savepoint_seq", 0)) + 1
                self._local.savepoint_seq = seq
                sp_name = f"tb_sp_{seq}"
                conn.execute(f"SAVEPOINT {sp_name}")
                try:
                    yield conn
                except BaseException:
                    if conn.in_transaction:
                        conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                    raise
                finally:
                    if conn.in_transaction:
                        conn.execute(f"RELEASE SAVEPOINT {sp_name}")
                return
            conn.execute("BEGIN IMMEDIATE")
            self._local.connection = conn
            try:
                yield conn
            finally:
                del self._local.connection


@dataclass(frozen=True)
class Migration:
    """Versioned SQLite schema migration step executed atomically under BEGIN IMMEDIATE."""

    version: int
    name: str
    up: Callable[[sqlite3.Connection], None] | None = None
    upgrade: Callable[[sqlite3.Connection], None] | None = None

    def __post_init__(self) -> None:
        if isinstance(self.version, bool) or not isinstance(self.version, int) or self.version <= 0:
            raise ValueError(f"Migration version must be a positive integer, got {self.version!r}.")
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Migration name must be a non-empty string.")
        if self.up is None and self.upgrade is None:
            raise ValueError(f"Migration v{self.version} ({self.name}) requires an 'up' callable.")
        if self.up is not None and self.upgrade is not None and self.up is not self.upgrade:
            raise ValueError("Specify only one of 'up' or 'upgrade' on Migration.")
        fn = self.up if self.up is not None else self.upgrade
        if not callable(fn):
            raise TypeError(f"Migration v{self.version} ({self.name}) step must be callable.")
        object.__setattr__(self, "up", fn)
        object.__setattr__(self, "upgrade", fn)


def ensure_columns(
    conn: sqlite3.Connection,
    table: str,
    columns: Sequence[tuple[str, str]] | Mapping[str, str],
) -> set[str]:
    """Idempotently add missing columns to ``table`` and return the set of newly added names."""
    clean_table = _validate_sql_identifier(table, "table name")
    items = list(columns.items()) if isinstance(columns, Mapping) else list(columns)
    rows = conn.execute(f"PRAGMA table_info({clean_table})").fetchall()
    existing = {str(r["name"] if isinstance(r, sqlite3.Row) else r[1]) for r in rows}
    added: set[str] = set()
    for col, col_def in items:
        clean_col = _validate_sql_identifier(col, "column name")
        clean_def = (col_def or "").strip()
        if not clean_def:
            raise ValueError(f"Column definition for {clean_table}.{clean_col} must be non-empty.")
        if clean_col not in existing:
            conn.execute(f"ALTER TABLE {clean_table} ADD COLUMN {clean_col} {clean_def}")
            added.add(clean_col)
            existing.add(clean_col)
    return added


def run_migrations(
    db: SQLiteDatabase,
    migrations: Sequence[Migration] = (),
    *,
    baseline_sql: str = "",
) -> int:
    """Apply optional baseline DDL and strictly ordered ``PRAGMA user_version`` migrations.

    - Handles legacy production databases starting at ``user_version == 0`` cleanly.
    - Refuses to downgrade when the live database ``user_version`` exceeds the highest
      known migration version.
    - Re-checks ``PRAGMA user_version`` inside a ``BEGIN IMMEDIATE`` transaction before
      executing each step and sets ``PRAGMA user_version = v`` atomically with the migration.
    """
    ordered = list(migrations)
    prev_version = 0
    for mig in ordered:
        if mig.version <= prev_version:
            raise ValueError(
                f"Migrations must be strictly ascending (got v{mig.version} after v{prev_version})."
            )
        prev_version = mig.version

    target_version = ordered[-1].version if ordered else 0

    with db._connect() as conn:
        current = int(conn.execute("PRAGMA user_version").fetchone()[0])

    if current > target_version:
        raise RuntimeError(
            f"Database schema version {current} is newer than code version {target_version}; "
            "refusing downgrade."
        )
    if current == target_version and target_version > 0:
        return current

    if current == 0 and baseline_sql.strip():
        with db._connect() as conn:
            conn.executescript(baseline_sql)

    for mig in ordered:
        if mig.version <= current:
            continue
        with db.transaction() as conn:
            live_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if live_version > target_version:
                raise RuntimeError(
                    f"Database schema version {live_version} is newer than code version "
                    f"{target_version}; refusing downgrade."
                )
            if live_version >= mig.version:
                current = live_version
                continue
            step = mig.up
            assert step is not None
            step(conn)
            conn.execute(f"PRAGMA user_version = {int(mig.version)}")
            current = mig.version

    return current


__all__ = [
    "DEFAULT_BUSY_TIMEOUT_MS",
    "DEFAULT_SQLITE_TIMEOUT",
    "Migration",
    "SQLiteDatabase",
    "VALID_SYNCHRONOUS_MODES",
    "ensure_columns",
    "init_wal_mode",
    "run_migrations",
    "sqlite_connection",
]
