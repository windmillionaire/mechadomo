"""Cohesive SQLite database package for Health Tracker."""

from __future__ import annotations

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
    _clean_tags,
    _json_dumps,
    _json_loads,
    _row_to_entry,
    _row_to_profile,
    _row_to_proposal,
    _row_to_protocol,
    _row_to_vital,
    infer_outcome_lag_days,
    new_id,
    utc_now,
)


class Database(SampleDataMixin, AdvisorPushMixin):
    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path)
        self._init_schema()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)
            # Safe additive migrations for existing DBs
            med_cols = {r["name"] for r in conn.execute("PRAGMA table_info(med_regimen)").fetchall()}
            if "schedule_day" not in med_cols:
                conn.execute("ALTER TABLE med_regimen ADD COLUMN schedule_day TEXT NOT NULL DEFAULT ''")
            int_cols = {r["name"] for r in conn.execute("PRAGMA table_info(interventions)").fetchall()}
            if "outcome_lag_days" not in int_cols:
                conn.execute("ALTER TABLE interventions ADD COLUMN outcome_lag_days INTEGER NOT NULL DEFAULT 0")
            prof_cols = {r["name"] for r in conn.execute("PRAGMA table_info(user_profile)").fetchall()}
            if "nudge_notes_json" not in prof_cols:
                conn.execute("ALTER TABLE user_profile ADD COLUMN nudge_notes_json TEXT NOT NULL DEFAULT '[]'")
            thr_cols = {r["name"] for r in conn.execute("PRAGMA table_info(advisor_threads)").fetchall()}
            if "kind" not in thr_cols:
                conn.execute("ALTER TABLE advisor_threads ADD COLUMN kind TEXT NOT NULL DEFAULT 'general'")
            if "checkin_date" not in thr_cols:
                conn.execute("ALTER TABLE advisor_threads ADD COLUMN checkin_date TEXT NOT NULL DEFAULT ''")
            if "checkin_completed_at" not in thr_cols:
                conn.execute("ALTER TABLE advisor_threads ADD COLUMN checkin_completed_at TEXT NOT NULL DEFAULT ''")
            prop_cols = {r["name"] for r in conn.execute("PRAGMA table_info(advisor_proposals)").fetchall()}
            if "undo_payload_json" not in prop_cols:
                conn.execute("ALTER TABLE advisor_proposals ADD COLUMN undo_payload_json TEXT NOT NULL DEFAULT ''")
            if "meta_json" not in prop_cols:
                conn.execute("ALTER TABLE advisor_proposals ADD COLUMN meta_json TEXT NOT NULL DEFAULT '{}'")
            for tbl in _SAMPLE_TABLES:
                cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
                if "is_sample" not in cols:
                    conn.execute(f"ALTER TABLE {tbl} ADD COLUMN is_sample INTEGER NOT NULL DEFAULT 0")
                    if tbl in {"health_entries", "vitals"}:
                        conn.execute(f"UPDATE {tbl} SET is_sample = 1 WHERE source = 'sample'")


__all__ = [
    "Database",
    "SCHEMA_SQL",
    "VALID_INTERVENTION_STATUSES",
    "_SAMPLE_DOCTOR_QUESTIONS",
    "_SAMPLE_GOALS_TEXT",
    "_SAMPLE_HEALTH_NOTES",
    "_SAMPLE_TABLES",
    "_clean_tags",
    "_json_dumps",
    "_json_loads",
    "_row_to_entry",
    "_row_to_profile",
    "_row_to_proposal",
    "_row_to_protocol",
    "_row_to_vital",
    "infer_outcome_lag_days",
    "new_id",
    "utc_now",
]
