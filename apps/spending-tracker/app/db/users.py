from __future__ import annotations

import sqlite3
from typing import Any

from app.db.schema import DEFAULT_CATEGORIES, BaseDatabase, new_id, utc_now


class UsersMixin(BaseDatabase):
    """User accounts, per-user defaults, and preferences."""

    def upsert_user(self, *, email: str, name: str, picture: str, role: str) -> dict[str, Any]:
        now = utc_now()
        norm_email = email.strip().lower()
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm_email,)).fetchone()
            if row:
                user_id = row["id"]
                conn.execute(
                    "UPDATE users SET name = ?, picture = ?, role = ?, last_login_at = ? WHERE id = ?",
                    (name, picture, role, now, user_id),
                )
            else:
                user_id = new_id("usr")
                conn.execute(
                    """
                    INSERT INTO users (id, email, name, picture, role, created_at, last_login_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (user_id, norm_email, name, picture, role, now, now),
                )
            self._ensure_user_defaults_in_tx(conn, user_id, now)
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(updated)

    def _ensure_user_defaults_in_tx(self, conn: sqlite3.Connection, user_id: str, now: str) -> None:
        st = conn.execute("SELECT user_id FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
        if not st:
            conn.execute(
                "INSERT INTO user_settings (user_id, opaque_threshold_usd, llc_label, life_notes, updated_at) VALUES (?, 250.0, 'LLC', '', ?)",
                (user_id, now),
            )
        c_count = conn.execute(
            "SELECT COUNT(*) AS c FROM categories WHERE user_id = ?", (user_id,)
        ).fetchone()["c"]
        if c_count == 0:
            for idx, item in enumerate(DEFAULT_CATEGORIES):
                conn.execute(
                    """
                    INSERT INTO categories (id, user_id, slug, name, entity_scope, color, sort_order, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_id("cat"),
                        user_id,
                        item["slug"],
                        item["name"],
                        item["entity_scope"],
                        item["color"],
                        idx,
                        now,
                        now,
                    ),
                )
        t_count = conn.execute(
            "SELECT COUNT(*) AS c FROM chat_threads WHERE user_id = ?", (user_id,)
        ).fetchone()["c"]
        if t_count == 0:
            conn.execute(
                """
                INSERT INTO chat_threads (id, user_id, title, agy_conversation_id, created_at, updated_at)
                VALUES (?, ?, 'Finance Advisor', '', ?, ?)
                """,
                (new_id("thr"), user_id, now, now),
            )

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        norm = email.strip().lower()
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm,)).fetchone()
            return dict(row) if row else None

    def update_user_role(self, user_id: str, role: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))

    def get_settings(self, user_id: str) -> dict[str, Any]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
            if not row:
                now = utc_now()
                self._ensure_user_defaults_in_tx(conn, user_id, now)
                row = conn.execute("SELECT * FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
            return dict(row)

    def update_settings(self, user_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        filtered: dict[str, Any] = {}
        if "opaque_threshold_usd" in patch and patch["opaque_threshold_usd"] is not None:
            filtered["opaque_threshold_usd"] = round(max(0.0, float(patch["opaque_threshold_usd"])), 2)
        if "llc_label" in patch and patch["llc_label"] is not None:
            cleaned_lbl = " ".join(str(patch["llc_label"]).strip().split())[:40]
            filtered["llc_label"] = cleaned_lbl or "LLC"
        if "life_notes" in patch and patch["life_notes"] is not None:
            filtered["life_notes"] = str(patch["life_notes"])[:16000]
        filtered["updated_at"] = utc_now()
        with self._conn() as conn:
            self._ensure_user_defaults_in_tx(conn, user_id, filtered["updated_at"])
            cols = ", ".join(f"{k} = ?" for k in filtered)
            conn.execute(
                f"UPDATE user_settings SET {cols} WHERE user_id = ?",
                [*filtered.values(), user_id],
            )
            return dict(conn.execute("SELECT * FROM user_settings WHERE user_id = ?", (user_id,)).fetchone())
