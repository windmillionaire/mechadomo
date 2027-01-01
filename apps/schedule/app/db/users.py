"""Users, profiles, routine presets, and per-day settings DB mixin."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from app.db.schema import (
    DEFAULT_TAGS,
    STARTER_PRESETS,
    VALID_ENERGIES,
    VALID_PRESET_KINDS,
    BaseScheduleDB,
    _clamp_int,
    _clean_anchors,
    _clean_choice,
    _clean_date,
    _clean_day_anchors,
    _clean_tags,
    _clean_weekday_mins,
    _loads_json,
    new_id,
    utc_now_iso,
)


class UsersPresetsMixin(BaseScheduleDB):
    # ── Users & Profiles ─────────────────────────────────────────────────────

    def upsert_user(self, email: str, name: str, picture: str, role: str) -> dict[str, Any]:
        clean_email = email.strip().lower()
        now = utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute("SELECT * FROM users WHERE email = ?", (clean_email,)).fetchone()
            if existing:
                uid = existing["id"]
                conn.execute(
                    "UPDATE users SET name = ?, picture = ?, role = ?, last_seen_at = ? WHERE id = ?",
                    (name or existing["name"], picture or existing["picture"], role, now, uid),
                )
            else:
                uid = new_id("usr")
                conn.execute(
                    """
                    INSERT INTO users (id, email, name, picture, role, created_at, last_seen_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (uid, clean_email, name or "", picture or "", role, now, now),
                )
            self._ensure_profile_and_presets(conn, uid, now)
            row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        return dict(row) if row else {}

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def _ensure_profile_and_presets(self, conn: sqlite3.Connection, user_id: str, now: str) -> None:
        existing_presets = conn.execute(
            "SELECT id FROM routine_presets WHERE user_id = ? ORDER BY created_at ASC",
            (user_id,),
        ).fetchall()
        default_preset_id = existing_presets[0]["id"] if existing_presets else ""
        if not existing_presets:
            for item in STARTER_PRESETS:
                pid = new_id("pre")
                conn.execute(
                    """
                    INSERT INTO routine_presets (
                        id, user_id, name, kind, weekday_mins_json, anchors_json,
                        buffer_pct, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        user_id,
                        item["name"],
                        item["kind"],
                        json.dumps(item["weekday_mins"]),
                        json.dumps(item["anchors"]),
                        int(item["buffer_pct"]),
                        now,
                        now,
                    ),
                )
                if item.get("is_default") and not default_preset_id:
                    default_preset_id = pid

        prof = conn.execute("SELECT user_id, active_preset_id FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
        if not prof:
            conn.execute(
                """
                INSERT INTO user_profiles (
                    user_id, timezone, buffer_pct, default_daily_mins, active_preset_id,
                    tags_json, notes, updated_at
                ) VALUES (?, '', 20, 240, ?, ?, '', ?)
                """,
                (user_id, default_preset_id, json.dumps(list(DEFAULT_TAGS)), now),
            )
        elif not prof["active_preset_id"] and default_preset_id:
            conn.execute(
                "UPDATE user_profiles SET active_preset_id = ?, updated_at = ? WHERE user_id = ?",
                (default_preset_id, now, user_id),
            )

    def _profile_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "user_id": row["user_id"],
            "timezone": row["timezone"],
            "buffer_pct": int(row["buffer_pct"]),
            "default_daily_mins": int(row["default_daily_mins"]),
            "active_preset_id": row["active_preset_id"],
            "tags": _clean_tags(_loads_json(row["tags_json"], list(DEFAULT_TAGS))),
            "notes": row["notes"],
            "updated_at": row["updated_at"],
        }

    def get_profile(self, user_id: str) -> dict[str, Any]:
        now = utc_now_iso()
        with self._connect() as conn:
            self._ensure_profile_and_presets(conn, user_id, now)
            row = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
        assert row is not None
        return self._profile_dict(row)

    def update_profile(self, user_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_profile(user_id)
        now = utc_now_iso()
        tz_val = str(updates["timezone"]).strip()[:80] if updates.get("timezone") is not None else cur["timezone"]
        buffer_pct = (
            _clamp_int(updates["buffer_pct"], 0, 50, cur["buffer_pct"])
            if updates.get("buffer_pct") is not None
            else cur["buffer_pct"]
        )
        default_daily = (
            _clamp_int(updates["default_daily_mins"], 30, 720, cur["default_daily_mins"])
            if updates.get("default_daily_mins") is not None
            else cur["default_daily_mins"]
        )
        active_preset_id = (
            str(updates["active_preset_id"]).strip()
            if updates.get("active_preset_id") is not None
            else cur["active_preset_id"]
        )
        tags = _clean_tags(updates["tags"]) if updates.get("tags") is not None else cur["tags"]
        notes = str(updates["notes"]).strip()[:2000] if updates.get("notes") is not None else cur["notes"]

        with self._connect() as conn:
            if active_preset_id:
                exists = conn.execute(
                    "SELECT id FROM routine_presets WHERE id = ? AND user_id = ?",
                    (active_preset_id, user_id),
                ).fetchone()
                if not exists:
                    active_preset_id = cur["active_preset_id"]
            conn.execute(
                """
                UPDATE user_profiles
                SET timezone = ?, buffer_pct = ?, default_daily_mins = ?,
                    active_preset_id = ?, tags_json = ?, notes = ?, updated_at = ?
                WHERE user_id = ?
                """,
                (
                    tz_val,
                    buffer_pct,
                    default_daily,
                    active_preset_id,
                    json.dumps(tags),
                    notes,
                    now,
                    user_id,
                ),
            )
            row = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
        assert row is not None
        return self._profile_dict(row)

    # ── Routine Presets ──────────────────────────────────────────────────────

    def _preset_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "user_id": row["user_id"],
            "name": row["name"],
            "kind": row["kind"],
            "weekday_mins": _clean_weekday_mins(_loads_json(row["weekday_mins_json"], {})),
            "anchors": _clean_anchors(_loads_json(row["anchors_json"], [])),
            "buffer_pct": int(row["buffer_pct"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_presets(self, user_id: str) -> list[dict[str, Any]]:
        now = utc_now_iso()
        with self._connect() as conn:
            self._ensure_profile_and_presets(conn, user_id, now)
            rows = conn.execute(
                "SELECT * FROM routine_presets WHERE user_id = ? ORDER BY created_at ASC",
                (user_id,),
            ).fetchall()
        return [self._preset_dict(r) for r in rows]

    def get_preset(self, user_id: str, preset_id: str) -> dict[str, Any] | None:
        if not preset_id:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM routine_presets WHERE id = ? AND user_id = ?",
                (preset_id, user_id),
            ).fetchone()
        return self._preset_dict(row) if row else None

    def create_preset(
        self,
        user_id: str,
        *,
        name: str,
        kind: str = "custom",
        weekday_mins: dict[str, Any] | None = None,
        anchors: list[dict[str, Any]] | None = None,
        buffer_pct: int = 20,
        activate: bool = False,
    ) -> dict[str, Any]:
        clean_name = name.strip()[:80] or "Custom Routine"
        clean_kind = _clean_choice(kind, VALID_PRESET_KINDS, "custom")
        clean_wmins = _clean_weekday_mins(weekday_mins, 240)
        clean_anc = _clean_anchors(anchors or [])
        clean_buf = _clamp_int(buffer_pct, 0, 50, 20)
        now = utc_now_iso()
        pid = new_id("pre")
        with self._connect() as conn:
            self._ensure_profile_and_presets(conn, user_id, now)
            conn.execute(
                """
                INSERT INTO routine_presets (
                    id, user_id, name, kind, weekday_mins_json, anchors_json,
                    buffer_pct, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    user_id,
                    clean_name,
                    clean_kind,
                    json.dumps(clean_wmins),
                    json.dumps(clean_anc),
                    clean_buf,
                    now,
                    now,
                ),
            )
            if activate:
                conn.execute(
                    "UPDATE user_profiles SET active_preset_id = ?, buffer_pct = ?, updated_at = ? WHERE user_id = ?",
                    (pid, clean_buf, now, user_id),
                )
            row = conn.execute("SELECT * FROM routine_presets WHERE id = ?", (pid,)).fetchone()
        assert row is not None
        return self._preset_dict(row)

    def update_preset(self, user_id: str, preset_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        cur = self.get_preset(user_id, preset_id)
        if not cur:
            return None
        now = utc_now_iso()
        name = str(updates["name"]).strip()[:80] if updates.get("name") is not None else cur["name"]
        name = name or cur["name"]
        kind = _clean_choice(updates["kind"], VALID_PRESET_KINDS, cur["kind"]) if updates.get("kind") is not None else cur["kind"]
        wmins = (
            _clean_weekday_mins(updates["weekday_mins"], 240)
            if updates.get("weekday_mins") is not None
            else cur["weekday_mins"]
        )
        anc = _clean_anchors(updates["anchors"]) if updates.get("anchors") is not None else cur["anchors"]
        buf = _clamp_int(updates["buffer_pct"], 0, 50, cur["buffer_pct"]) if updates.get("buffer_pct") is not None else cur["buffer_pct"]

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE routine_presets
                SET name = ?, kind = ?, weekday_mins_json = ?, anchors_json = ?, buffer_pct = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (name, kind, json.dumps(wmins), json.dumps(anc), buf, now, preset_id, user_id),
            )
            prof = conn.execute(
                "SELECT active_preset_id FROM user_profiles WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            if prof and prof["active_preset_id"] == preset_id:
                conn.execute(
                    "UPDATE user_profiles SET buffer_pct = ?, updated_at = ? WHERE user_id = ?",
                    (buf, now, user_id),
                )
            row = conn.execute("SELECT * FROM routine_presets WHERE id = ?", (preset_id,)).fetchone()
        return self._preset_dict(row) if row else None

    def delete_preset(self, user_id: str, preset_id: str) -> bool:
        presets = self.list_presets(user_id)
        if len(presets) <= 1:
            return False
        now = utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM routine_presets WHERE id = ? AND user_id = ?",
                (preset_id, user_id),
            )
            if cur.rowcount == 0:
                return False
            prof = conn.execute("SELECT active_preset_id FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
            if prof and prof["active_preset_id"] == preset_id:
                nxt = conn.execute(
                    "SELECT id, buffer_pct FROM routine_presets WHERE user_id = ? ORDER BY created_at ASC LIMIT 1",
                    (user_id,),
                ).fetchone()
                conn.execute(
                    "UPDATE user_profiles SET active_preset_id = ?, buffer_pct = ?, updated_at = ? WHERE user_id = ?",
                    (nxt["id"] if nxt else "", int(nxt["buffer_pct"]) if nxt else 20, now, user_id),
                )
        return True

    def activate_preset(self, user_id: str, preset_id: str) -> dict[str, Any] | None:
        preset = self.get_preset(user_id, preset_id)
        if not preset:
            return None
        self.update_profile(user_id, {"active_preset_id": preset_id, "buffer_pct": preset["buffer_pct"]})
        return preset

    # ── Day Settings ─────────────────────────────────────────────────────────

    def _day_setting_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "date": row["date"],
            "available_mins": int(row["available_mins"]) if row["available_mins"] is not None else None,
            "energy": row["energy"],
            "anchors": _clean_day_anchors(_loads_json(row["anchors_json"], [])),
            "note": row["note"],
            "updated_at": row["updated_at"],
        }

    def get_day_setting(self, user_id: str, date_iso: str) -> dict[str, Any] | None:
        clean_date = _clean_date(date_iso)
        if not clean_date:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM day_settings WHERE user_id = ? AND date = ?",
                (user_id, clean_date),
            ).fetchone()
        return self._day_setting_dict(row) if row else None

    def delete_day_setting(self, user_id: str, date_iso: str) -> bool:
        clean_date = _clean_date(date_iso)
        if not clean_date:
            return False
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM day_settings WHERE user_id = ? AND date = ?",
                (user_id, clean_date),
            )
        return cur.rowcount > 0

    def list_day_settings(self, user_id: str, *, start_date: str = "", end_date: str = "") -> dict[str, dict[str, Any]]:
        query = "SELECT * FROM day_settings WHERE user_id = ?"
        params: list[Any] = [user_id]
        if start_date:
            query += " AND date >= ?"
            params.append(start_date)
        if end_date:
            query += " AND date <= ?"
            params.append(end_date)
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return {r["date"]: self._day_setting_dict(r) for r in rows}

    def upsert_day_setting(
        self,
        user_id: str,
        date_iso: str,
        *,
        available_mins: int | None = None,
        clear_available_mins: bool = False,
        energy: str | None = None,
        anchors: list[str] | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        clean_date = _clean_date(date_iso)
        if not clean_date:
            raise ValueError("Invalid date format; expected YYYY-MM-DD.")
        now = utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM day_settings WHERE user_id = ? AND date = ?",
                (user_id, clean_date),
            ).fetchone()
            cur = self._day_setting_dict(existing) if existing else {
                "date": clean_date,
                "available_mins": None,
                "energy": "normal",
                "anchors": [],
                "note": "",
            }
            if clear_available_mins:
                new_mins: int | None = None
            elif available_mins is not None:
                new_mins = _clamp_int(available_mins, 0, 720, 240)
            else:
                new_mins = cur["available_mins"]

            new_energy = _clean_choice(energy, VALID_ENERGIES, cur["energy"]) if energy is not None else cur["energy"]
            new_anchors = _clean_day_anchors(anchors) if anchors is not None else cur["anchors"]
            new_note = str(note).strip()[:300] if note is not None else cur["note"]

            conn.execute(
                """
                INSERT INTO day_settings (user_id, date, available_mins, energy, anchors_json, note, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, date) DO UPDATE SET
                    available_mins = excluded.available_mins,
                    energy = excluded.energy,
                    anchors_json = excluded.anchors_json,
                    note = excluded.note,
                    updated_at = excluded.updated_at
                """,
                (user_id, clean_date, new_mins, new_energy, json.dumps(new_anchors), new_note, now),
            )
            row = conn.execute(
                "SELECT * FROM day_settings WHERE user_id = ? AND date = ?",
                (user_id, clean_date),
            ).fetchone()
        assert row is not None
        return self._day_setting_dict(row)
