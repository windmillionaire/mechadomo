from __future__ import annotations

import sqlite3
from pathlib import Path

from app.db.schema import SCHEMA_SQL
from toolbox_core.push import build_push_schema_sql
from toolbox_core.sqlite import Migration, SQLiteDatabase, ensure_columns, run_migrations

PUSH_SCHEMA_SQL = build_push_schema_sql("user_email")


def _migrate_v1_legacy_columns(conn: sqlite3.Connection) -> None:
    ensure_columns(
        conn,
        "moment_pulses",
        (
            ("activity", "TEXT NOT NULL DEFAULT ''"),
            ("med_id", "TEXT NOT NULL DEFAULT ''"),
            ("med_name", "TEXT NOT NULL DEFAULT ''"),
            ("med_events_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("tz", "TEXT NOT NULL DEFAULT ''"),
        ),
    )
    ensure_columns(
        conn,
        "user_profile",
        (
            ("facet_config_json", "TEXT NOT NULL DEFAULT ''"),
            ("facet_history_json", "TEXT NOT NULL DEFAULT '[]'"),
        ),
    )
    ensure_columns(
        conn,
        "coach_proposals",
        (
            ("undo_payload_json", "TEXT NOT NULL DEFAULT ''"),
            ("meta_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("applied_at", "TEXT NOT NULL DEFAULT ''"),
        ),
    )
    ensure_columns(conn, "usage_events", (("est_usd", "REAL NOT NULL DEFAULT 0.0"),))


def _migrate_v2_push_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(PUSH_SCHEMA_SQL)


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "legacy_column_catchup", _migrate_v1_legacy_columns),
    Migration(2, "push_reminders_tables", _migrate_v2_push_tables),
)


class FocusDBBase(SQLiteDatabase):
    """SQLite connection, lock, schema initialization, and idempotent migrations."""

    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path, serialize=True)
        self._init_db()

    def _init_db(self) -> None:
        run_migrations(
            self,
            MIGRATIONS,
            baseline_sql=f"{SCHEMA_SQL}\n\n{PUSH_SCHEMA_SQL}",
        )
