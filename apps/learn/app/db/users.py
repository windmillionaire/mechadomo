"""User accounts and domain preferences."""

from __future__ import annotations

import json
from typing import Any

from app.db.schema import BaseDatabase, _loads_json, new_id, utc_now_iso


class UsersMixin(BaseDatabase):
    def upsert_user(
        self,
        *,
        email: str,
        name: str = "",
        picture: str = "",
        role: str = "member",
    ) -> dict[str, Any]:
        norm_email = email.strip().lower()
        now = utc_now_iso()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm_email,)).fetchone()
            if row:
                uid = str(row["id"])
                conn.execute(
                    """UPDATE users
                       SET name = ?, picture = ?, role = ?, last_login_at = ?
                       WHERE id = ?""",
                    (name or row["name"], picture or row["picture"], role, now, uid),
                )
            else:
                uid = new_id("usr")
                conn.execute(
                    """INSERT INTO users (id, email, name, picture, role, created_at, last_login_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (uid, norm_email, name or norm_email.split("@")[0], picture, role, now, now),
                )
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        return dict(updated)

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def list_users(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM users ORDER BY LOWER(name) ASC, LOWER(email) ASC").fetchall()
        return [dict(r) for r in rows]

    def get_preferences(self, user_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM user_preferences WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        if not row:
            return {
                "fast_mode": False,
                "pinned_domains": [],
                "hidden_domains": [],
                "custom_domains": [],
            }
        return {
            "fast_mode": bool(row["fast_mode"]),
            "pinned_domains": _loads_json(row["pinned_domains_json"], []),
            "hidden_domains": _loads_json(row["hidden_domains_json"], []),
            "custom_domains": _loads_json(row["custom_domains_json"], []),
        }

    def update_preferences(
        self,
        user_id: str,
        *,
        fast_mode: bool | None = None,
        pinned_domains: list[str] | None = None,
        hidden_domains: list[str] | None = None,
        custom_domains: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        with self.transaction() as conn:
            cur = self.get_preferences(user_id)
            next_fast = cur["fast_mode"] if fast_mode is None else bool(fast_mode)
            next_pinned = (
                cur["pinned_domains"]
                if pinned_domains is None
                else [str(k).strip().lower() for k in pinned_domains if str(k).strip()][:24]
            )
            next_hidden = (
                cur["hidden_domains"]
                if hidden_domains is None
                else [str(k).strip().lower() for k in hidden_domains if str(k).strip()][:30]
            )
            next_custom = cur["custom_domains"] if custom_domains is None else custom_domains[:16]
            now = utc_now_iso()
            conn.execute(
                """INSERT INTO user_preferences
                   (user_id, fast_mode, pinned_domains_json, hidden_domains_json, custom_domains_json, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET
                     fast_mode = excluded.fast_mode,
                     pinned_domains_json = excluded.pinned_domains_json,
                     hidden_domains_json = excluded.hidden_domains_json,
                     custom_domains_json = excluded.custom_domains_json,
                     updated_at = excluded.updated_at""",
                (
                    user_id,
                    1 if next_fast else 0,
                    json.dumps(next_pinned),
                    json.dumps(next_hidden),
                    json.dumps(next_custom),
                    now,
                ),
            )
            return self.get_preferences(user_id)
