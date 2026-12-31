"""Cohesive SQLite database package for Giving Planner."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from app.db.sample_data import SampleDataMixin
from app.db.schema import (
    _SAMPLE_SETTINGS,
    _SAMPLE_TABLES,
    DEFAULT_CAUSE_BUCKETS,
    SCHEMA_SQL,
    VALID_ASSET_KINDS,
    VALID_CHANNELS,
    VALID_GRANT_STATUSES,
    VALID_ORG_STATUSES,
    VALID_VERDICTS,
    current_month_prefix,
    format_ein,
    new_id,
    normalize_ein,
    normalize_org_key,
    slugify_cause,
    utc_now_iso,
)
from toolbox_core.sqlite import Migration, ensure_columns, run_migrations


def _migrate_v1_legacy_columns(conn: sqlite3.Connection) -> None:
    ensure_columns(conn, "contributions", (("paired_fingerprint", "TEXT NOT NULL DEFAULT ''"),))
    for table in _SAMPLE_TABLES:
        ensure_columns(conn, table, (("is_sample", "INTEGER NOT NULL DEFAULT 0"),))


def _migrate_v2_grant_cwa_received(conn: sqlite3.Connection) -> None:
    ensure_columns(conn, "grants", (("cwa_received", "INTEGER NOT NULL DEFAULT 0"),))


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "legacy_column_catchup", _migrate_v1_legacy_columns),
    Migration(2, "grant_cwa_received", _migrate_v2_grant_cwa_received),
)


class Database(SampleDataMixin):
    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path, serialize=True)
        self._init_db()

    def _init_db(self) -> None:
        run_migrations(self, MIGRATIONS, baseline_sql=SCHEMA_SQL)


__all__ = [
    "DEFAULT_CAUSE_BUCKETS",
    "Database",
    "SCHEMA_SQL",
    "VALID_ASSET_KINDS",
    "VALID_CHANNELS",
    "VALID_GRANT_STATUSES",
    "VALID_ORG_STATUSES",
    "VALID_VERDICTS",
    "_SAMPLE_SETTINGS",
    "_SAMPLE_TABLES",
    "current_month_prefix",
    "format_ein",
    "new_id",
    "normalize_ein",
    "normalize_org_key",
    "slugify_cause",
    "utc_now_iso",
]
