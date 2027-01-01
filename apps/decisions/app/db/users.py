"""User accounts and profile preferences persistence."""

from __future__ import annotations

from typing import Any

from app.db.schema import DEFAULT_MODE, BaseDecisionsDB, new_id, normalize_mode, parse_mode, utc_now_iso


class UsersMixin(BaseDecisionsDB):
    def upsert_user(self, email: str, name: str, picture: str, role: str) -> dict[str, Any]:
        norm_email = email.strip().lower()
        now = utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute("SELECT * FROM users WHERE email = ?", (norm_email,)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE users
                       SET name = ?, picture = ?, role = ?, last_seen_at = ?
                     WHERE id = ?
                    """,
                    (name or existing["name"], picture or existing["picture"], role, now, existing["id"]),
                )
                uid = existing["id"]
            else:
                uid = new_id("usr")
                conn.execute(
                    """
                    INSERT INTO users (id, email, name, picture, role, created_at, last_seen_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (uid, norm_email, name or norm_email.split("@")[0], picture or "", role, now, now),
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO user_profiles (user_id, timezone, default_mode, notes, updated_at)
                    VALUES (?, '', 'guided', '', ?)
                    """,
                    (uid, now),
                )
            row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
            assert row is not None
            return dict(row)

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def get_profile(self, user_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
            if row:
                data = dict(row)
                data["default_mode"] = normalize_mode(data.get("default_mode"))
                return data
            now = utc_now_iso()
            conn.execute(
                """
                INSERT OR IGNORE INTO user_profiles (user_id, timezone, default_mode, notes, updated_at)
                VALUES (?, '', 'guided', '', ?)
                """,
                (user_id, now),
            )
            row = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
            return (
                dict(row)
                if row
                else {
                    "user_id": user_id,
                    "timezone": "",
                    "default_mode": DEFAULT_MODE,
                    "notes": "",
                    "updated_at": now,
                }
            )

    def update_profile(
        self,
        user_id: str,
        *,
        timezone: str | None = None,
        default_mode: str | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        cur = self.get_profile(user_id)
        tz_val = cur["timezone"] if timezone is None else timezone.strip()
        mode_val = cur["default_mode"]
        if default_mode is not None:
            parsed_mode = parse_mode(default_mode)
            if parsed_mode is not None:
                mode_val = parsed_mode
        notes_val = cur["notes"] if notes is None else notes.strip()[:2000]
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO user_profiles (user_id, timezone, default_mode, notes, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    timezone = excluded.timezone,
                    default_mode = excluded.default_mode,
                    notes = excluded.notes,
                    updated_at = excluded.updated_at
                """,
                (user_id, tz_val, mode_val, notes_val, now),
            )
        return self.get_profile(user_id)
