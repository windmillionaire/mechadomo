"""SQLite connection lifecycle, migrations, and user persistence."""

from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path
from typing import Any

from app.db.schema import API_USAGE_TABLE_SQL, SCHEMA, _norm_email, utc_now
from toolbox_core.sqlite import Migration, SQLiteDatabase, ensure_columns, run_migrations


def _migrate_v1_legacy_columns(conn: sqlite3.Connection) -> None:
    ensure_columns(conn, "artifact_approvals", (("vote", "TEXT NOT NULL DEFAULT 'yes'"),))
    ensure_columns(conn, "schedule_item_approvals", (("vote", "TEXT NOT NULL DEFAULT 'yes'"),))
    ensure_columns(conn, "trip_legs", (("timezone", "TEXT NOT NULL DEFAULT ''"),))


def _migrate_v2_api_usage_table(conn: sqlite3.Connection) -> None:
    for stmt in API_USAGE_TABLE_SQL.strip().split(";"):
        clean = stmt.strip()
        if clean:
            conn.execute(clean)


def _migrate_v3_schedule_local_address(conn: sqlite3.Connection) -> None:
    ensure_columns(conn, "schedule_items", (("local_address", "TEXT NOT NULL DEFAULT ''"),))


def _migrate_v4_turn_proposals(conn: sqlite3.Connection) -> None:
    ensure_columns(conn, "turns", (("proposals_json", "TEXT NOT NULL DEFAULT '[]'"),))


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "legacy_column_catchup", _migrate_v1_legacy_columns),
    Migration(2, "add_api_usage_table", _migrate_v2_api_usage_table),
    Migration(3, "add_schedule_local_address", _migrate_v3_schedule_local_address),
    Migration(4, "add_turn_proposals", _migrate_v4_turn_proposals),
)


class DatabaseBase(SQLiteDatabase):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.path = self.db_path
        self._init_schema()

    def _init_schema(self) -> None:
        run_migrations(self, MIGRATIONS, baseline_sql=SCHEMA)

    # ── Users ────────────────────────────────────────────────────────────

    def upsert_user(self, *, email: str, name: str, role: str, picture: str = "") -> dict[str, Any]:
        email = _norm_email(email)
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
            if row:
                conn.execute(
                    "UPDATE users SET name = ?, role = ?, picture = ? WHERE id = ?",
                    (name or row["name"], role, picture or row["picture"], row["id"]),
                )
                updated = conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()
                return dict(updated)
            user_id = uuid.uuid4().hex[:12]
            now = utc_now()
            conn.execute(
                "INSERT INTO users (id, email, name, role, picture, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, email, name or email.split("@")[0], role, picture, now),
            )
            created = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(created)

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def list_users_by_email(self) -> dict[str, dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM users").fetchall()
            return {r["email"]: dict(r) for r in rows}
