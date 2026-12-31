"""Users and language profiles persistence mixin for Language Lab."""

from __future__ import annotations

import json
import sqlite3
from typing import TYPE_CHECKING, Any

from app.db.base import DatabaseBase
from app.db.schema import _json_loads, _new_id, utc_now
from app.fsrs import to_iso_utc, utc_now_dt
from app.starter_decks import PRESET_CATALOG, get_starter_cards, get_starter_drills
from toolbox_core.sample_workspace import is_sample_email
from toolbox_core.tz import local_day_bounds_utc, today_in_tz


class UsersProfilesMixin(DatabaseBase):
    """CRUD operations for users and language profiles."""

    if TYPE_CHECKING:

        def add_cards_bulk(
            self,
            user_id: str,
            profile_id: str,
            items: list[dict[str, Any]],
            *,
            source: str = "ai",
        ) -> list[dict[str, Any]]: ...

        def add_speak_drill(
            self,
            user_id: str,
            profile_id: str,
            *,
            title: str,
            category: str = "scenario",
            difficulty: str = "A2",
            prompt: str,
            target_phrase: str = "",
            focus_sounds: list[str] | None = None,
            source: str = "manual",
        ) -> dict[str, Any]: ...

    # ── Users ──

    def upsert_user(self, *, email: str, name: str, picture: str, role: str) -> dict[str, Any]:
        norm_email = email.strip().lower()
        now = utc_now()
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm_email,)).fetchone()
            if row:
                conn.execute(
                    "UPDATE users SET name = ?, picture = ?, role = ?, updated_at = ? WHERE id = ?",
                    (name or row["name"], picture or row["picture"], role, now, row["id"]),
                )
                uid = str(row["id"])
            else:
                uid = _new_id("usr")
                conn.execute(
                    """INSERT INTO users (id, email, name, picture, role, active_profile_id, accent_mode, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, '', 'neon', ?, ?)""",
                    (uid, norm_email, name or norm_email.split("@")[0], picture or "", role, now, now),
                )
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
            assert updated is not None
            user = dict(updated)
            user["accent_mode"] = "fast" if user.get("accent_mode") == "fast" else "deep"

            # Seed neutral starter profile on first sign-in so the app is immediately usable
            # (skip for virtual +sample users whose data is seeded by SampleWorkspaceProvider).
            profiles = self.list_profiles(user["id"])
            if not profiles and not is_sample_email(norm_email):
                created = self.create_profile_from_preset(user["id"], "spanish_travel")
                user["active_profile_id"] = created["id"]
            elif profiles and not user.get("active_profile_id"):
                self.set_active_profile(user["id"], profiles[0]["id"])
                user["active_profile_id"] = profiles[0]["id"]
            return user

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row:
                return None
            user = dict(row)
            user["accent_mode"] = "fast" if user.get("accent_mode") == "fast" else "deep"
            return user

    def set_active_profile(self, user_id: str, profile_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE users SET active_profile_id = ?, updated_at = ? WHERE id = ?",
                (profile_id, utc_now(), user_id),
            )

    def set_user_accent_mode(self, user_id: str, mode: str) -> str:
        clean = "fast" if str(mode or "").strip().lower() == "fast" else "deep"
        with self.connect() as conn:
            conn.execute(
                "UPDATE users SET accent_mode = ?, updated_at = ? WHERE id = ?",
                (clean, utc_now(), user_id),
            )
        return clean

    # ── Language Profiles ──

    def _hydrate_profile(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["interests"] = _json_loads(d.pop("interests_json", "[]"), [])
        d["placement"] = _json_loads(d.pop("placement_json", "{}"), {})
        return d

    def list_profiles(self, user_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM language_profiles WHERE user_id = ? ORDER BY created_at ASC",
                (user_id,),
            ).fetchall()
            return [self._hydrate_profile(r) for r in rows]

    def list_profiles_with_stats(self, user_id: str, *, tz_name: str = "UTC") -> list[dict[str, Any]]:
        """List all profiles for a user enriched with card, deck, due counts, and active state."""
        now_iso = to_iso_utc(utc_now_dt())
        today_local = today_in_tz(tz_name)
        day_start_utc, _ = local_day_bounds_utc(today_local, tz_name)
        day_start_iso = to_iso_utc(day_start_utc)

        with self.connect() as conn:
            user_row = conn.execute(
                "SELECT active_profile_id FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            active_id = str(user_row["active_profile_id"]) if user_row else ""

            profile_rows = conn.execute(
                "SELECT * FROM language_profiles WHERE user_id = ? ORDER BY created_at ASC",
                (user_id,),
            ).fetchall()
            card_stats_rows = conn.execute(
                """SELECT c.profile_id,
                          SUM(CASE WHEN c.suspended = 0 THEN 1 ELSE 0 END) AS card_count,
                          COUNT(DISTINCT CASE WHEN c.suspended = 0 AND c.deck != '' THEN c.deck END) AS deck_count,
                          SUM(CASE WHEN c.suspended = 0 AND r.state != 'new' AND r.due_at <= ? THEN 1 ELSE 0 END) AS due_review_count,
                          SUM(CASE WHEN c.suspended = 0 AND r.state = 'new' THEN 1 ELSE 0 END) AS new_card_count
                   FROM cards c
                   JOIN card_reviews r ON r.card_id = c.id
                   WHERE c.user_id = ?
                   GROUP BY c.profile_id""",
                (now_iso, user_id),
            ).fetchall()
            new_today_rows = conn.execute(
                """SELECT rl.profile_id, COUNT(DISTINCT rl.card_id) AS introduced_today
                   FROM review_logs rl
                   JOIN card_reviews r ON r.card_id = rl.card_id
                   WHERE rl.user_id = ? AND rl.reviewed_at >= ? AND r.reps = 1
                   GROUP BY rl.profile_id""",
                (user_id, day_start_iso),
            ).fetchall()

        stats_by_pid = {str(r["profile_id"]): r for r in card_stats_rows}
        introduced_by_pid = {str(r["profile_id"]): int(r["introduced_today"] or 0) for r in new_today_rows}

        enriched: list[dict[str, Any]] = []
        for row in profile_rows:
            prof = self._hydrate_profile(row)
            pid = str(prof["id"])
            st = stats_by_pid.get(pid)
            card_count = int(st["card_count"] or 0) if st else 0
            deck_count = int(st["deck_count"] or 0) if st else 0
            due_review = int(st["due_review_count"] or 0) if st else 0
            new_cards = int(st["new_card_count"] or 0) if st else 0
            daily_cap = int(prof.get("daily_new_limit") or 12)
            remaining_new = max(0, daily_cap - introduced_by_pid.get(pid, 0))
            new_available = min(new_cards, remaining_new)
            prof["card_count"] = card_count
            prof["deck_count"] = deck_count
            prof["due_review_count"] = due_review
            prof["new_available_count"] = new_available
            prof["due_count"] = due_review + new_available
            prof["is_active"] = pid == active_id
            enriched.append(prof)
        return enriched

    def get_profile(self, user_id: str, profile_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM language_profiles WHERE user_id = ? AND id = ?",
                (user_id, profile_id),
            ).fetchone()
            return self._hydrate_profile(row) if row else None

    def get_active_profile(self, user_id: str) -> dict[str, Any]:
        user = self.get_user(user_id)
        if user and user.get("active_profile_id"):
            prof = self.get_profile(user_id, user["active_profile_id"])
            if prof:
                return prof
        profiles = self.list_profiles(user_id)
        if profiles:
            self.set_active_profile(user_id, profiles[0]["id"])
            return profiles[0]
        if user and is_sample_email(str(user.get("email") or "")):
            return self.create_blank_profile(user_id)
        return self.create_profile_from_preset(user_id, "spanish_travel")

    def create_blank_profile(
        self,
        user_id: str,
        *,
        name: str = "Spanish",
        target_lang: str = "es",
        spoken_dialect: str = "es-MX",
        listening_dialect: str = "es-MX",
        secondary_lang: str = "",
        cefr_level: str = "A2",
        goal_title: str = "",
        goal_date: str = "",
        interests: list[str] | None = None,
        notes: str = "",
        daily_new_limit: int = 12,
        activate: bool = True,
    ) -> dict[str, Any]:
        """Create a profile without auto-seeding starter cards or drills."""
        pid = _new_id("prof")
        now = utc_now()
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO language_profiles (
                    id, user_id, name, preset_key, target_lang, spoken_dialect, listening_dialect,
                    secondary_lang, cefr_level, goal_title, goal_date, interests_json, notes,
                    daily_new_limit, placement_json, created_at, updated_at
                ) VALUES (?, ?, ?, 'custom', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?)""",
                (
                    pid,
                    user_id,
                    str(name).strip()[:80] or "Language Profile",
                    str(target_lang).strip().lower()[:12] or "es",
                    str(spoken_dialect).strip()[:20] or "es-MX",
                    str(listening_dialect or spoken_dialect).strip()[:20] or "es-MX",
                    str(secondary_lang).strip().lower()[:12],
                    str(cefr_level).strip().upper()[:12] or "A2",
                    str(goal_title).strip()[:80],
                    str(goal_date).strip()[:20],
                    json.dumps(interests or [], ensure_ascii=False),
                    str(notes).strip()[:1200],
                    max(1, min(100, int(daily_new_limit or 12))),
                    now,
                    now,
                ),
            )
            cur_user = conn.execute("SELECT active_profile_id FROM users WHERE id = ?", (user_id,)).fetchone()
            has_active = bool(cur_user and str(cur_user["active_profile_id"] or "").strip())
            if activate or not has_active:
                conn.execute(
                    "UPDATE users SET active_profile_id = ?, updated_at = ? WHERE id = ?",
                    (pid, now, user_id),
                )
            prof = self.get_profile(user_id, pid)
            assert prof is not None
            return prof

    def create_profile_from_preset(
        self,
        user_id: str,
        preset_key: str,
        overrides: dict[str, Any] | None = None,
        *,
        activate: bool = True,
    ) -> dict[str, Any]:
        preset = PRESET_CATALOG.get(preset_key)
        base = (
            dict(preset["profile"])
            if preset
            else {
                "name": "New Language",
                "target_lang": "es",
                "spoken_dialect": "es-MX",
                "listening_dialect": "es-MX",
                "secondary_lang": "",
                "cefr_level": "A2",
                "goal_title": "",
                "goal_date": "",
                "interests": [],
                "notes": "",
                "daily_new_limit": 12,
            }
        )
        if overrides:
            for k, v in overrides.items():
                if v is not None and k in base:
                    base[k] = v
            if not preset:
                spoken_override = str(overrides.get("spoken_dialect") or "").strip()
                if spoken_override:
                    if not str(overrides.get("listening_dialect") or "").strip():
                        base["listening_dialect"] = spoken_override
                    if not str(overrides.get("target_lang") or "").strip():
                        derived = spoken_override.replace("_", "-").split("-", 1)[0].strip().lower()
                        if derived:
                            base["target_lang"] = derived

        pid = _new_id("prof")
        now = utc_now()
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO language_profiles (
                    id, user_id, name, preset_key, target_lang, spoken_dialect, listening_dialect,
                    secondary_lang, cefr_level, goal_title, goal_date, interests_json, notes,
                    daily_new_limit, placement_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?)""",
                (
                    pid,
                    user_id,
                    str(base["name"]).strip()[:80] or "Language Profile",
                    preset_key if preset else "custom",
                    str(base["target_lang"]).strip().lower()[:12] or "es",
                    str(base["spoken_dialect"]).strip()[:20] or "es-MX",
                    str(base["listening_dialect"]).strip()[:20]
                    or str(base["spoken_dialect"]).strip()[:20]
                    or "es-MX",
                    str(base["secondary_lang"]).strip().lower()[:12],
                    str(base["cefr_level"]).strip().upper()[:12] or "A2",
                    str(base["goal_title"]).strip()[:80],
                    str(base["goal_date"]).strip()[:20],
                    json.dumps(base.get("interests") or [], ensure_ascii=False),
                    str(base["notes"]).strip()[:1200],
                    max(1, min(100, int(base.get("daily_new_limit") or 12))),
                    now,
                    now,
                ),
            )
            cur_user = conn.execute("SELECT active_profile_id FROM users WHERE id = ?", (user_id,)).fetchone()
            has_active = bool(cur_user and str(cur_user["active_profile_id"] or "").strip())
            if activate or not has_active:
                conn.execute(
                    "UPDATE users SET active_profile_id = ?, updated_at = ? WHERE id = ?",
                    (pid, now, user_id),
                )

            # Seed starter cards and drills for the preset
            starter_cards = get_starter_cards(preset_key)
            if starter_cards:
                self.add_cards_bulk(user_id, pid, starter_cards, source="starter")
            starter_drills = get_starter_drills(preset_key)
            for drill in starter_drills:
                self.add_speak_drill(
                    user_id,
                    pid,
                    title=drill["title"],
                    category=drill.get("category", "scenario"),
                    difficulty=drill.get("difficulty", "A2"),
                    prompt=drill["prompt"],
                    target_phrase=drill.get("target_phrase", ""),
                    focus_sounds=drill.get("focus_sounds") or [],
                    source="starter",
                )

            prof = self.get_profile(user_id, pid)
            assert prof is not None
            return prof

    def update_profile(self, user_id: str, profile_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        with self.transaction() as conn:
            existing = self.get_profile(user_id, profile_id)
            if not existing:
                return None
            allowed = {
                "name",
                "target_lang",
                "spoken_dialect",
                "listening_dialect",
                "secondary_lang",
                "cefr_level",
                "goal_title",
                "goal_date",
                "notes",
                "daily_new_limit",
            }
            updates: dict[str, Any] = {}
            for key in allowed:
                if key in patch and patch[key] is not None:
                    if key == "daily_new_limit":
                        updates[key] = max(1, min(100, int(patch[key])))
                    else:
                        updates[key] = str(patch[key]).strip()
            if "interests" in patch and isinstance(patch["interests"], list):
                updates["interests_json"] = json.dumps(
                    [str(x).strip()[:80] for x in patch["interests"] if str(x).strip()][:15],
                    ensure_ascii=False,
                )
            if "placement" in patch and isinstance(patch["placement"], dict):
                updates["placement_json"] = json.dumps(patch["placement"], ensure_ascii=False)
            if not updates:
                return existing
            updates["updated_at"] = utc_now()
            cols = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(
                f"UPDATE language_profiles SET {cols} WHERE user_id = ? AND id = ?",
                (*updates.values(), user_id, profile_id),
            )
            return self.get_profile(user_id, profile_id)

    def delete_profile(self, user_id: str, profile_id: str) -> bool:
        with self.transaction() as conn:
            profiles = self.list_profiles(user_id)
            if len(profiles) <= 1:
                return False
            user_row = conn.execute("SELECT active_profile_id FROM users WHERE id = ?", (user_id,)).fetchone()
            was_active = bool(user_row and str(user_row["active_profile_id"] or "") == profile_id)
            cur = conn.execute(
                "DELETE FROM language_profiles WHERE user_id = ? AND id = ?",
                (user_id, profile_id),
            )
            deleted = cur.rowcount > 0
            if deleted and was_active:
                remaining = self.list_profiles(user_id)
                if remaining:
                    self.set_active_profile(user_id, remaining[0]["id"])
            return deleted
