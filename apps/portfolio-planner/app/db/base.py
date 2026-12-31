"""Core SQLite initialization and schema migration base class for Portfolio Planner."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from app.db.schema import SCHEMA_SQL
from toolbox_core.sqlite import Migration, SQLiteDatabase, ensure_columns, run_migrations


def _migrate_v1_legacy_columns(conn: sqlite3.Connection) -> None:
    ensure_columns(
        conn,
        "policy_settings",
        (
            ("legacy_handling_mode", "TEXT NOT NULL DEFAULT 'carve_out'"),
            ("whatif_basis", "TEXT NOT NULL DEFAULT 'core'"),
            ("current_age", "INTEGER"),
            ("annual_spending_usd", "REAL"),
            ("other_annual_income_usd", "REAL NOT NULL DEFAULT 0.0"),
            ("outside_assets_json", "TEXT NOT NULL DEFAULT '[]'"),
        ),
    )
    ensure_columns(
        conn,
        "accounts",
        (
            ("is_sample", "INTEGER NOT NULL DEFAULT 0"),
            ("is_auto_rebalancing", "INTEGER NOT NULL DEFAULT 0"),
        ),
    )
    added_snaps = ensure_columns(
        conn,
        "account_snapshots",
        (("is_sample", "INTEGER NOT NULL DEFAULT 0"),),
    )
    if "is_sample" in added_snaps:
        BasePortfolioDB._mark_legacy_demo_snapshots(conn)

    added_actions = ensure_columns(
        conn,
        "rebalance_actions",
        (("interim_snapshot_id", "TEXT NOT NULL DEFAULT ''"),),
    )
    if "interim_snapshot_id" in added_actions:
        # Older builds only recorded the time of the last application on the plan.
        conn.execute(
            """
            UPDATE rebalance_actions AS a SET interim_snapshot_id = 'legacy'
            WHERE a.is_completed = 1 AND a.account_id IS NOT NULL AND EXISTS (
                SELECT 1 FROM rebalance_plans p WHERE p.id = a.plan_id
                AND p.interim_applied_at != '' AND a.completed_at <= p.interim_applied_at
            )
            """
        )

    ensure_columns(
        conn,
        "holdings",
        (
            ("rebalance_policy", "TEXT NOT NULL DEFAULT 'normal'"),
            ("daf_priority", "INTEGER NOT NULL DEFAULT 0"),
        ),
    )
    ensure_columns(
        conn,
        "rebalance_plans",
        (
            ("daf_gift_usd", "REAL NOT NULL DEFAULT 0.0"),
            ("cash_withdraw_usd", "REAL NOT NULL DEFAULT 0.0"),
        ),
    )
    ensure_columns(
        conn,
        "chat_proposals",
        (
            ("undo_payload_json", "TEXT NOT NULL DEFAULT ''"),
            ("meta_json", "TEXT NOT NULL DEFAULT '{}'"),
        ),
    )
    ensure_columns(conn, "usage_logs", (("cost_usd", "REAL NOT NULL DEFAULT 0.0"),))


def _migrate_v2_review_logs(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS review_logs (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            reviewed_at TEXT NOT NULL,
            decision TEXT NOT NULL DEFAULT 'Stayed the Course',
            total_value_usd REAL NOT NULL DEFAULT 0.0,
            core_value_usd REAL NOT NULL DEFAULT 0.0,
            drift_count INTEGER NOT NULL DEFAULT 0,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_review_logs_user
            ON review_logs(user_id, reviewed_at DESC, created_at DESC);
        """
    )


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "legacy_column_catchup", _migrate_v1_legacy_columns),
    Migration(2, "add_review_logs_table", _migrate_v2_review_logs),
)


class BasePortfolioDB(SQLiteDatabase):
    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path, serialize=True)
        self._init_db()

    _conn = SQLiteDatabase._connect

    def _init_db(self) -> None:
        run_migrations(self, MIGRATIONS, baseline_sql=SCHEMA_SQL)

    @staticmethod
    def _mark_legacy_demo_snapshots(conn: sqlite3.Connection) -> None:
        # V1 marked only accounts. Require the exact original statement positions too.
        samples = {
            ("Fidelity Individual Brokerage", "****4821"): {
                "2025-12-31": [("SPAXX", 16000), ("VTI", 117600), ("VXUS", 25200)],
                "2026-11-30": [("SPAXX", 24000), ("VTI", 136500), ("VXUS", 26040)],
            },
            ("Fidelity Roth IRA", "****9034"): {
                "2025-12-31": [("NVDA", 6500), ("QQQ", 47500)],
                "2026-11-30": [("NVDA", 7400), ("QQQ", 53675)],
            },
            ("Employer 401(k)", "****1172"): {
                "2025-12-31": [("BND", 23040), ("VFIFX", 67600)],
                "2026-11-30": [("BND", 23520), ("VFIFX", 73450)],
            },
        }
        for snap in conn.execute("""
            SELECT s.id, s.account_id, s.as_of_date, a.name, a.account_mask
            FROM account_snapshots s JOIN accounts a ON a.id = s.account_id
            WHERE a.notes = '[sample]' AND s.source_type = 'manual' AND s.source_filename = ''
              AND s.raw_file_path = '' AND s.notes = ''
        """):
            expected = samples.get((snap["name"], snap["account_mask"]), {}).get(snap["as_of_date"])
            if not expected:
                continue
            positions = conn.execute(
                "SELECT ticker, market_value_usd FROM holdings WHERE snapshot_id = ? ORDER BY ticker",
                (snap["id"],),
            )
            if [tuple(row) for row in positions] == expected:
                conn.execute("UPDATE account_snapshots SET is_sample = 1 WHERE id = ?", (snap["id"],))
                conn.execute("UPDATE accounts SET is_sample = 1 WHERE id = ?", (snap["account_id"],))
