from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from app.db.schema import SCHEMA_SQL, new_id, utc_now_iso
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


def _migrate_v3_medication_changes(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS medication_changes (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            med_id TEXT NOT NULL DEFAULT '',
            med_name TEXT NOT NULL,
            change_type TEXT NOT NULL DEFAULT 'dose_changed',
            prev_dose TEXT NOT NULL DEFAULT '',
            next_dose TEXT NOT NULL DEFAULT '',
            effective_date TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_med_changes_user_date
            ON medication_changes(user_id, effective_date DESC, created_at DESC);
        """
    )


def _migrate_v4_capture_stamps(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS capture_stamps (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            focus INTEGER,
            mood INTEGER,
            energy INTEGER,
            med_event TEXT NOT NULL DEFAULT '',
            med_id TEXT NOT NULL DEFAULT '',
            med_name TEXT NOT NULL DEFAULT '',
            med_events_json TEXT NOT NULL DEFAULT '[]',
            tags_json TEXT NOT NULL DEFAULT '[]',
            note TEXT NOT NULL DEFAULT '',
            sort_order INTEGER NOT NULL DEFAULT 100,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_capture_stamps_user
            ON capture_stamps(user_id, sort_order ASC, created_at ASC);
        """
    )


def _migrate_v5_reminders(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS reminders (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            target_type TEXT NOT NULL DEFAULT 'custom',
            target_id TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL,
            body TEXT NOT NULL DEFAULT '',
            time_hhmm TEXT NOT NULL,
            days_of_week_json TEXT NOT NULL DEFAULT '[]',
            enabled INTEGER NOT NULL DEFAULT 1,
            skip_if_done INTEGER NOT NULL DEFAULT 1,
            url TEXT NOT NULL DEFAULT '/#tab=habits',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_reminders_user
            ON reminders(user_id, enabled DESC, time_hhmm ASC, created_at ASC);
        """
    )


def _migrate_v6_habits_metrics_and_trials(conn: sqlite3.Connection) -> None:
    ensure_columns(
        conn,
        "user_profile",
        (
            ("goal_preset", "TEXT NOT NULL DEFAULT 'focus'"),
            ("goal_statement", "TEXT NOT NULL DEFAULT ''"),
            ("metrics_config_json", "TEXT NOT NULL DEFAULT ''"),
        ),
    )
    ensure_columns(
        conn,
        "experiments",
        (
            ("kind", "TEXT NOT NULL DEFAULT 'lever'"),
            ("target_metric", "TEXT NOT NULL DEFAULT ''"),
            ("track_time", "INTEGER NOT NULL DEFAULT 0"),
        ),
    )
    ensure_columns(
        conn,
        "experiment_checkins",
        (
            ("helpful", "TEXT NOT NULL DEFAULT ''"),
            ("logged_time", "TEXT NOT NULL DEFAULT ''"),
        ),
    )
    ensure_columns(
        conn,
        "catalog_ideas",
        (
            ("kind", "TEXT NOT NULL DEFAULT 'lever'"),
            ("target_metric", "TEXT NOT NULL DEFAULT ''"),
            ("track_time", "INTEGER NOT NULL DEFAULT 0"),
        ),
    )
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS metric_values (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            local_date TEXT NOT NULL,
            occurred_at TEXT NOT NULL,
            metric_key TEXT NOT NULL,
            value_num REAL NOT NULL,
            source TEXT NOT NULL DEFAULT 'manual',
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_metric_values_user_date
            ON metric_values(user_id, local_date DESC, metric_key);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_metric_values_health_unique
            ON metric_values(user_id, local_date, metric_key, source)
            WHERE source = 'health';
        """
    )


def _migrate_v7_variable_outcome_and_sessions(conn: sqlite3.Connection) -> None:
    ensure_columns(
        conn,
        "user_profile",
        (("health_fields_json", "TEXT NOT NULL DEFAULT '[]'"),),
    )
    ensure_columns(
        conn,
        "experiments",
        (
            ("cadence", "TEXT NOT NULL DEFAULT 'daily'"),
            ("variable_config_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("outcome_config_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("waiting_on_experiment_id", "TEXT NOT NULL DEFAULT ''"),
            ("parent_experiment_id", "TEXT NOT NULL DEFAULT ''"),
            ("evidence_summary", "TEXT NOT NULL DEFAULT ''"),
        ),
    )
    ensure_columns(
        conn,
        "experiment_checkins",
        (("variable_num", "REAL"),),
    )
    ensure_columns(
        conn,
        "catalog_ideas",
        (("cadence", "TEXT NOT NULL DEFAULT 'daily'"),),
    )
    conn.execute("UPDATE catalog_ideas SET cadence = 'session', kind = 'lever' WHERE kind = 'tactic'")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS experiment_sessions (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            experiment_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
            local_date TEXT NOT NULL,
            occurred_at TEXT NOT NULL,
            time_label TEXT NOT NULL DEFAULT '',
            exposure TEXT NOT NULL DEFAULT 'with',
            variable_num REAL,
            outcome_num REAL NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_exp_sessions_exp_date
            ON experiment_sessions(user_id, experiment_id, local_date DESC, occurred_at DESC);

        CREATE TABLE IF NOT EXISTS health_daily_cache (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            local_date TEXT NOT NULL,
            data_json TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_id, local_date)
        );
        CREATE INDEX IF NOT EXISTS idx_health_daily_cache_user_date
            ON health_daily_cache(user_id, local_date DESC);
        """
    )

    # Auto-migrate legacy kind='tactic' experiments into per-session Variable -> Outcome trials
    now = utc_now_iso()
    tactic_rows = conn.execute(
        "SELECT id, user_id, title, target_metric FROM experiments WHERE kind = 'tactic'"
    ).fetchall()
    helpful_to_num = {"helped": 3.0, "meh": 2.0, "not_really": 1.0}
    for row in tactic_rows:
        eid = str(row["id"])
        uid = str(row["user_id"])
        title = str(row["title"] or "Session variable")[:64]
        tmetric = str(row["target_metric"] or "").strip() or "focus"
        var_cfg = json.dumps(
            {
                "label": title,
                "source": "manual",
                "type": "session_toggle",
                "health_field": "",
                "rule_op": "",
                "rule_value": None,
                "unit": "",
                "step": 1.0,
                "min_val": 0.0,
                "max_val": 100.0,
            }
        )
        conn.execute(
            """
            UPDATE experiments
            SET kind = 'lever', cadence = 'session', target_metric = ?,
                variable_config_json = CASE WHEN variable_config_json IN ('', '{}') THEN ? ELSE variable_config_json END
            WHERE id = ?
            """,
            (tmetric, var_cfg, eid),
        )
        existing_sessions = conn.execute(
            "SELECT COUNT(*) FROM experiment_sessions WHERE experiment_id = ?",
            (eid,),
        ).fetchone()[0]
        if existing_sessions == 0:
            c_rows = conn.execute(
                """
                SELECT local_date, status, helpful, logged_time, note, created_at
                FROM experiment_checkins
                WHERE experiment_id = ? AND status IN ('done', 'partial')
                ORDER BY local_date ASC
                """,
                (eid,),
            ).fetchall()
            for cr in c_rows:
                day = str(cr["local_date"])[:10]
                t_lbl = str(cr["logged_time"] or "12:00")[:5] or "12:00"
                outcome_val = helpful_to_num.get(str(cr["helpful"] or "").strip().lower(), 2.0)
                conn.execute(
                    """
                    INSERT INTO experiment_sessions (
                        id, user_id, experiment_id, local_date, occurred_at, time_label,
                        exposure, variable_num, outcome_num, note, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 'with', NULL, ?, ?, ?)
                    """,
                    (
                        new_id("ses"),
                        uid,
                        eid,
                        day,
                        f"{day}T{t_lbl}:00Z",
                        t_lbl,
                        outcome_val,
                        str(cr["note"] or "")[:300],
                        str(cr["created_at"] or now),
                    ),
                )


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "legacy_column_catchup", _migrate_v1_legacy_columns),
    Migration(2, "push_reminders_tables", _migrate_v2_push_tables),
    Migration(3, "medication_changes_table", _migrate_v3_medication_changes),
    Migration(4, "capture_stamps_table", _migrate_v4_capture_stamps),
    Migration(5, "reminders_table", _migrate_v5_reminders),
    Migration(6, "habits_metrics_and_trials", _migrate_v6_habits_metrics_and_trials),
    Migration(7, "variable_outcome_and_sessions", _migrate_v7_variable_outcome_and_sessions),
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
