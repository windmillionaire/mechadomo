"""Cohesive SQLite database package for Giving Planner."""

from __future__ import annotations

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


class Database(SampleDataMixin):
    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path, serialize=True)
        self._init_db()

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(SCHEMA_SQL)
            if not any(
                r["name"] == "paired_fingerprint"
                for r in conn.execute("PRAGMA table_info(contributions)")
            ):
                conn.execute(
                    "ALTER TABLE contributions ADD COLUMN paired_fingerprint TEXT NOT NULL DEFAULT ''"
                )
            for table in _SAMPLE_TABLES:
                cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
                if "is_sample" not in cols:
                    conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN is_sample INTEGER NOT NULL DEFAULT 0"
                    )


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
