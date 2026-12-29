"""SQLite connection lifecycle, migrations, and user persistence."""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app.db.schema import SCHEMA, _norm_email, utc_now


class DatabaseBase:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            self._migrate(conn)

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        migrations = (
            ("artifact_approvals", "vote", "TEXT NOT NULL DEFAULT 'yes'"),
            ("schedule_item_approvals", "vote", "TEXT NOT NULL DEFAULT 'yes'"),
            ("trip_legs", "timezone", "TEXT NOT NULL DEFAULT ''"),
        )
        for table, column, col_def in migrations:
            existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if column not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")

    @contextmanager
    def connect(self) -> Generator[sqlite3.Connection, None, None]:
        conn = sqlite3.connect(self.path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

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
