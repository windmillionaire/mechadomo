"""Base SQLite connection and schema initialization for Language Lab."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from app.db.schema import SCHEMA_SQL
from toolbox_core.sqlite import Migration, SQLiteDatabase, run_migrations


def _migrate_v1_baseline(_conn: sqlite3.Connection) -> None:
    return None


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "initial_baseline", _migrate_v1_baseline),
)


class DatabaseBase(SQLiteDatabase):
    """SQLite connection management and schema bootstrap."""

    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path)
        self._init_schema()

    def _init_schema(self) -> None:
        run_migrations(self, MIGRATIONS, baseline_sql=SCHEMA_SQL)
