from __future__ import annotations

import sqlite3
import threading
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from app.db.schema import SCHEMA_SQL
from toolbox_core.sqlite import init_wal_mode, sqlite_connection


class FocusDBBase:
    """SQLite connection, lock, schema initialization, and idempotent migrations."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._lock = threading.RLock()
        init_wal_mode(self.db_path)
        self._init_db()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)
            # Idempotent migrations for existing DBs
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(moment_pulses)").fetchall()}
            if "activity" not in cols:
                conn.execute("ALTER TABLE moment_pulses ADD COLUMN activity TEXT NOT NULL DEFAULT ''")
            if "med_id" not in cols:
                conn.execute("ALTER TABLE moment_pulses ADD COLUMN med_id TEXT NOT NULL DEFAULT ''")
            if "med_name" not in cols:
                conn.execute("ALTER TABLE moment_pulses ADD COLUMN med_name TEXT NOT NULL DEFAULT ''")
            if "med_events_json" not in cols:
                conn.execute("ALTER TABLE moment_pulses ADD COLUMN med_events_json TEXT NOT NULL DEFAULT '[]'")
            if "tz" not in cols:
                conn.execute("ALTER TABLE moment_pulses ADD COLUMN tz TEXT NOT NULL DEFAULT ''")
            prof_cols = {row["name"] for row in conn.execute("PRAGMA table_info(user_profile)").fetchall()}
            if "facet_config_json" not in prof_cols:
                conn.execute("ALTER TABLE user_profile ADD COLUMN facet_config_json TEXT NOT NULL DEFAULT ''")
            if "facet_history_json" not in prof_cols:
                conn.execute("ALTER TABLE user_profile ADD COLUMN facet_history_json TEXT NOT NULL DEFAULT '[]'")
            prop_cols = {row["name"] for row in conn.execute("PRAGMA table_info(coach_proposals)").fetchall()}
            if "undo_payload_json" not in prop_cols:
                conn.execute("ALTER TABLE coach_proposals ADD COLUMN undo_payload_json TEXT NOT NULL DEFAULT ''")
            if "meta_json" not in prop_cols:
                conn.execute("ALTER TABLE coach_proposals ADD COLUMN meta_json TEXT NOT NULL DEFAULT '{}'")
            if "applied_at" not in prop_cols:
                conn.execute("ALTER TABLE coach_proposals ADD COLUMN applied_at TEXT NOT NULL DEFAULT ''")
            usage_cols = {row["name"] for row in conn.execute("PRAGMA table_info(usage_events)").fetchall()}
            if "est_usd" not in usage_cols:
                conn.execute("ALTER TABLE usage_events ADD COLUMN est_usd REAL NOT NULL DEFAULT 0.0")

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection]:
        with sqlite_connection(self.db_path, timeout=30.0) as conn:
            yield conn
