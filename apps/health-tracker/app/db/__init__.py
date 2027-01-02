"""Cohesive SQLite database package for Health Tracker."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from app.db.advisor_push import AdvisorPushMixin
from app.db.sample_data import SampleDataMixin
from app.db.schema import (
    _SAMPLE_DOCTOR_QUESTIONS,
    _SAMPLE_GOALS_TEXT,
    _SAMPLE_HEALTH_NOTES,
    _SAMPLE_TABLES,
    SCHEMA_SQL,
    VALID_INTERVENTION_STATUSES,
    VALID_TRACKER_AGGREGATIONS,
    VALID_TRACKER_CADENCES,
    VALID_TRACKER_GOOD_DIRS,
    VALID_TRACKER_INPUT_TYPES,
    _clean_tags,
    _json_dumps,
    _json_loads,
    _row_to_daily_checkin,
    _row_to_entry,
    _row_to_profile,
    _row_to_proposal,
    _row_to_protocol,
    _row_to_tracker,
    _row_to_tracker_log,
    _row_to_vital,
    infer_outcome_lag_days,
    new_id,
    normalize_scale_labels,
    slugify_tracker_key,
    utc_now,
)
from app.db.trackers import TrackersMixin
from toolbox_core.sqlite import Migration, ensure_columns, run_migrations


def _migrate_v1_legacy_columns(conn: sqlite3.Connection) -> None:
    ensure_columns(conn, "med_regimen", (("schedule_day", "TEXT NOT NULL DEFAULT ''"),))
    ensure_columns(conn, "interventions", (("outcome_lag_days", "INTEGER NOT NULL DEFAULT 0"),))
    ensure_columns(conn, "user_profile", (("nudge_notes_json", "TEXT NOT NULL DEFAULT '[]'"),))
    ensure_columns(
        conn,
        "advisor_threads",
        (
            ("kind", "TEXT NOT NULL DEFAULT 'general'"),
            ("checkin_date", "TEXT NOT NULL DEFAULT ''"),
            ("checkin_completed_at", "TEXT NOT NULL DEFAULT ''"),
        ),
    )
    ensure_columns(
        conn,
        "advisor_proposals",
        (
            ("undo_payload_json", "TEXT NOT NULL DEFAULT ''"),
            ("meta_json", "TEXT NOT NULL DEFAULT '{}'"),
        ),
    )
    for tbl in _SAMPLE_TABLES:
        added = ensure_columns(conn, tbl, (("is_sample", "INTEGER NOT NULL DEFAULT 0"),))
        if "is_sample" in added and tbl in {"health_entries", "vitals"}:
            conn.execute(f"UPDATE {tbl} SET is_sample = 1 WHERE source = 'sample'")


def _migrate_v2_trial_ledger(conn: sqlite3.Connection) -> None:
    ensure_columns(conn, "med_regimen", (("intended_effect", "TEXT NOT NULL DEFAULT ''"),))
    ensure_columns(
        conn,
        "interventions",
        (
            ("regimen_id", "TEXT REFERENCES med_regimen(id) ON DELETE SET NULL"),
            ("target_biomarker", "TEXT NOT NULL DEFAULT ''"),
        ),
    )
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS med_dose_history (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            regimen_id TEXT NOT NULL REFERENCES med_regimen(id) ON DELETE CASCADE,
            dose TEXT NOT NULL DEFAULT '',
            effective_on TEXT NOT NULL,
            change_reason TEXT NOT NULL DEFAULT '',
            is_sample INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_med_dose_history_regimen
            ON med_dose_history(user_id, regimen_id, effective_on ASC, created_at ASC);
        """
    )


def _migrate_v3_trackers_and_checkins(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS custom_trackers (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            key TEXT NOT NULL,
            label TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            input_type TEXT NOT NULL DEFAULT 'scale',
            scale_min INTEGER NOT NULL DEFAULT 1,
            scale_max INTEGER NOT NULL DEFAULT 5,
            scale_labels_json TEXT NOT NULL DEFAULT '{}',
            unit TEXT NOT NULL DEFAULT '',
            cadence TEXT NOT NULL DEFAULT 'daily',
            aggregation TEXT NOT NULL DEFAULT 'avg',
            good_dir TEXT NOT NULL DEFAULT 'higher',
            prompt_in_checkin INTEGER NOT NULL DEFAULT 1,
            active INTEGER NOT NULL DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 100,
            is_sample INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(user_id, key)
        );
        CREATE INDEX IF NOT EXISTS idx_custom_trackers_user
            ON custom_trackers(user_id, active DESC, sort_order ASC, created_at ASC);

        CREATE TABLE IF NOT EXISTS custom_tracker_logs (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            tracker_id TEXT NOT NULL REFERENCES custom_trackers(id) ON DELETE CASCADE,
            local_date TEXT NOT NULL,
            occurred_at TEXT NOT NULL,
            value_num REAL NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'manual',
            is_sample INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_tracker_logs_user_date
            ON custom_tracker_logs(user_id, local_date DESC, occurred_at DESC);
        CREATE INDEX IF NOT EXISTS idx_tracker_logs_tracker_date
            ON custom_tracker_logs(user_id, tracker_id, local_date DESC, occurred_at DESC);

        CREATE TABLE IF NOT EXISTS daily_checkins (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            local_date TEXT NOT NULL,
            completed_at TEXT NOT NULL DEFAULT '',
            skipped_keys_json TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_id, local_date)
        );
        """
    )


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "legacy_column_catchup", _migrate_v1_legacy_columns),
    Migration(2, "trial_ledger_dose_history", _migrate_v2_trial_ledger),
    Migration(3, "custom_trackers_and_daily_checkins", _migrate_v3_trackers_and_checkins),
)


class Database(SampleDataMixin, AdvisorPushMixin, TrackersMixin):
    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path)
        self._init_schema()

    def _init_schema(self) -> None:
        run_migrations(self, MIGRATIONS, baseline_sql=SCHEMA_SQL)


__all__ = [
    "Database",
    "SCHEMA_SQL",
    "VALID_INTERVENTION_STATUSES",
    "VALID_TRACKER_AGGREGATIONS",
    "VALID_TRACKER_CADENCES",
    "VALID_TRACKER_GOOD_DIRS",
    "VALID_TRACKER_INPUT_TYPES",
    "_SAMPLE_DOCTOR_QUESTIONS",
    "_SAMPLE_GOALS_TEXT",
    "_SAMPLE_HEALTH_NOTES",
    "_SAMPLE_TABLES",
    "_clean_tags",
    "_json_dumps",
    "_json_loads",
    "_row_to_daily_checkin",
    "_row_to_entry",
    "_row_to_profile",
    "_row_to_proposal",
    "_row_to_protocol",
    "_row_to_tracker",
    "_row_to_tracker_log",
    "_row_to_vital",
    "infer_outcome_lag_days",
    "new_id",
    "normalize_scale_labels",
    "slugify_tracker_key",
    "utc_now",
]
