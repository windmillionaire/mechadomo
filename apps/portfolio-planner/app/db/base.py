"""Core SQLite initialization and schema migration base class for Portfolio Planner."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from app.db.schema import SCHEMA_SQL
from toolbox_core.sqlite import SQLiteDatabase


class BasePortfolioDB(SQLiteDatabase):
    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path, serialize=True)
        self._init_db()

    _conn = SQLiteDatabase._connect

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(SCHEMA_SQL)
            self._migrate_schema(conn)

    @staticmethod
    def _migrate_schema(conn: sqlite3.Connection) -> None:
        migrations = [
            ("policy_settings", "legacy_handling_mode", "TEXT NOT NULL DEFAULT 'carve_out'"),
            ("policy_settings", "whatif_basis", "TEXT NOT NULL DEFAULT 'core'"),
            ("policy_settings", "current_age", "INTEGER"),
            ("policy_settings", "annual_spending_usd", "REAL"),
            ("policy_settings", "other_annual_income_usd", "REAL NOT NULL DEFAULT 0.0"),
            ("policy_settings", "outside_assets_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("accounts", "is_sample", "INTEGER NOT NULL DEFAULT 0"),
            ("account_snapshots", "is_sample", "INTEGER NOT NULL DEFAULT 0"),
            ("rebalance_actions", "interim_snapshot_id", "TEXT NOT NULL DEFAULT ''"),
            ("accounts", "is_auto_rebalancing", "INTEGER NOT NULL DEFAULT 0"),
            ("holdings", "rebalance_policy", "TEXT NOT NULL DEFAULT 'normal'"),
            ("holdings", "daf_priority", "INTEGER NOT NULL DEFAULT 0"),
            ("rebalance_plans", "daf_gift_usd", "REAL NOT NULL DEFAULT 0.0"),
            ("rebalance_plans", "cash_withdraw_usd", "REAL NOT NULL DEFAULT 0.0"),
            ("chat_proposals", "undo_payload_json", "TEXT NOT NULL DEFAULT ''"),
            ("chat_proposals", "meta_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("usage_logs", "cost_usd", "REAL NOT NULL DEFAULT 0.0"),
        ]
        for table, col, col_def in migrations:
            cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if col not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")
                if table == "account_snapshots" and col == "is_sample":
                    BasePortfolioDB._mark_legacy_demo_snapshots(conn)
                if col == "interim_snapshot_id":
                    # Older builds only recorded the time of the last application on the plan.
                    conn.execute("""
                        UPDATE rebalance_actions AS a SET interim_snapshot_id = 'legacy'
                        WHERE a.is_completed = 1 AND a.account_id IS NOT NULL AND EXISTS (
                            SELECT 1 FROM rebalance_plans p WHERE p.id = a.plan_id
                            AND p.interim_applied_at != '' AND a.completed_at <= p.interim_applied_at
                        )
                    """)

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
