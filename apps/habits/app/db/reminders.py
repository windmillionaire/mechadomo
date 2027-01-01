from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from app.db.base import FocusDBBase
from app.db.schema import (
    VALID_REMINDER_TARGET_TYPES,
    _loads_json,
    new_id,
    utc_now_iso,
)

_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
MAX_REMINDERS_PER_USER = 12


def _default_url_for_target(target_type: str) -> str:
    if target_type == "habit":
        return "/#tab=habits"
    if target_type == "experiment":
        return "/#tab=experiments"
    if target_type == "checkin":
        return "/#tab=experiments&checkin=1"
    return "/#tab=experiments"


def _clean_time_hhmm(raw: Any) -> str:
    val = str(raw or "").strip()
    if not _HHMM_RE.match(val):
        raise ValueError("Reminder time must be in 24-hour HH:MM format (e.g. 07:30).")
    return val


def _clean_days_of_week(raw: Any) -> list[int]:
    if not isinstance(raw, list):
        return []
    days: set[int] = set()
    for item in raw:
        try:
            d = int(item)
        except (TypeError, ValueError):
            continue
        if 0 <= d <= 6:
            days.add(d)
    if len(days) == 7:
        return []
    return sorted(days)


def _clean_url(raw: Any, fallback: str) -> str:
    val = str(raw or "").strip()[:260]
    if val.startswith("/") and not val.startswith("//") and not val.startswith("/\\"):
        return val
    return fallback


class RemindersMixin(FocusDBBase):
    """Per-user scheduled reminders linked to habits, experiments, meds, or custom cues."""

    @staticmethod
    def _row_to_reminder(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        raw_days = _loads_json(d.pop("days_of_week_json", "[]"), [])
        d["days_of_week"] = _clean_days_of_week(raw_days)
        d["enabled"] = bool(int(d.get("enabled") or 0))
        d["skip_if_done"] = bool(int(d.get("skip_if_done") or 0))
        return d

    def list_reminders(self, user_id: str, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if enabled_only:
                rows = conn.execute(
                    """
                    SELECT * FROM reminders
                    WHERE user_id = ? AND enabled = 1
                    ORDER BY time_hhmm ASC, created_at ASC
                    """,
                    (user_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM reminders
                    WHERE user_id = ?
                    ORDER BY enabled DESC, time_hhmm ASC, created_at ASC
                    """,
                    (user_id,),
                ).fetchall()
            return [self._row_to_reminder(r) for r in rows]

    def get_reminder(self, user_id: str, reminder_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM reminders WHERE id = ? AND user_id = ?",
                (reminder_id, user_id),
            ).fetchone()
            return self._row_to_reminder(row) if row else None

    def find_reminder_by_target(
        self,
        user_id: str,
        target_type: str,
        target_id: str,
    ) -> dict[str, Any] | None:
        tid = str(target_id or "").strip()
        if not tid:
            return None
        ttype = str(target_type or "custom").strip().lower()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM reminders
                WHERE user_id = ? AND target_type = ? AND target_id = ?
                ORDER BY created_at ASC
                LIMIT 1
                """,
                (user_id, ttype, tid),
            ).fetchone()
            return self._row_to_reminder(row) if row else None

    def create_reminder(
        self,
        user_id: str,
        data: dict[str, Any],
        *,
        upsert_by_target: bool = False,
    ) -> dict[str, Any]:
        target_type = str(data.get("target_type") or "custom").strip().lower()
        if target_type not in VALID_REMINDER_TARGET_TYPES:
            target_type = "custom"
        target_id = str(data.get("target_id") or "").strip()[:80]
        title = str(data.get("title") or "").strip()[:120]
        if not title:
            raise ValueError("Reminder title is required.")
        body = str(data.get("body") or "").strip()[:260]
        time_hhmm = _clean_time_hhmm(data.get("time_hhmm") or data.get("time"))
        days = _clean_days_of_week(data.get("days_of_week"))
        enabled = 1 if bool(data.get("enabled", True)) else 0
        skip_if_done = 1 if bool(data.get("skip_if_done", True)) else 0
        url = _clean_url(data.get("url"), _default_url_for_target(target_type))
        now = utc_now_iso()

        with self.transaction() as conn:
            if upsert_by_target and target_id and target_type != "custom":
                existing = conn.execute(
                    """
                    SELECT id FROM reminders
                    WHERE user_id = ? AND target_type = ? AND target_id = ?
                    ORDER BY created_at ASC
                    LIMIT 1
                    """,
                    (user_id, target_type, target_id),
                ).fetchone()
                if existing is not None:
                    rid = str(existing["id"])
                    conn.execute(
                        """
                        UPDATE reminders
                        SET title = ?, body = ?, time_hhmm = ?, days_of_week_json = ?,
                            enabled = ?, skip_if_done = ?, url = ?, updated_at = ?
                        WHERE id = ? AND user_id = ?
                        """,
                        (
                            title,
                            body,
                            time_hhmm,
                            json.dumps(days),
                            enabled,
                            skip_if_done,
                            url,
                            now,
                            rid,
                            user_id,
                        ),
                    )
                    row = conn.execute(
                        "SELECT * FROM reminders WHERE id = ? AND user_id = ?",
                        (rid, user_id),
                    ).fetchone()
                    assert row is not None
                    return self._row_to_reminder(row)

            cnt_row = conn.execute(
                "SELECT COUNT(1) AS cnt FROM reminders WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            cnt = int(cnt_row["cnt"]) if cnt_row else 0
            if cnt >= MAX_REMINDERS_PER_USER:
                raise ValueError(
                    f"You can save up to {MAX_REMINDERS_PER_USER} reminders. Delete an unused one first."
                )

            rid = new_id("rem")
            conn.execute(
                """
                INSERT INTO reminders (
                    id, user_id, target_type, target_id, title, body,
                    time_hhmm, days_of_week_json, enabled, skip_if_done,
                    url, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rid,
                    user_id,
                    target_type,
                    target_id,
                    title,
                    body,
                    time_hhmm,
                    json.dumps(days),
                    enabled,
                    skip_if_done,
                    url,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM reminders WHERE id = ? AND user_id = ?",
                (rid, user_id),
            ).fetchone()
            assert row is not None
            return self._row_to_reminder(row)

    def update_reminder(
        self,
        user_id: str,
        reminder_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any] | None:
        with self.transaction() as conn:
            cur_row = conn.execute(
                "SELECT * FROM reminders WHERE id = ? AND user_id = ?",
                (reminder_id, user_id),
            ).fetchone()
            if not cur_row:
                return None
            cur = self._row_to_reminder(cur_row)

            cols: list[str] = []
            vals: list[Any] = []
            if "title" in updates:
                clean_title = str(updates["title"] or "").strip()[:120]
                if not clean_title:
                    raise ValueError("Reminder title is required.")
                cols.append("title = ?")
                vals.append(clean_title)
            if "body" in updates:
                cols.append("body = ?")
                vals.append(str(updates["body"] or "").strip()[:260])
            if "time_hhmm" in updates or "time" in updates:
                raw_t = updates.get("time_hhmm") if "time_hhmm" in updates else updates.get("time")
                cols.append("time_hhmm = ?")
                vals.append(_clean_time_hhmm(raw_t))
            if "days_of_week" in updates:
                cols.append("days_of_week_json = ?")
                vals.append(json.dumps(_clean_days_of_week(updates["days_of_week"])))
            if "enabled" in updates:
                cols.append("enabled = ?")
                vals.append(1 if bool(updates["enabled"]) else 0)
            if "skip_if_done" in updates:
                cols.append("skip_if_done = ?")
                vals.append(1 if bool(updates["skip_if_done"]) else 0)
            if "url" in updates:
                cols.append("url = ?")
                vals.append(_clean_url(updates["url"], str(cur.get("url") or "/#tab=experiments")))

            if not cols:
                return cur

            cols.append("updated_at = ?")
            vals.append(utc_now_iso())
            vals.extend([reminder_id, user_id])
            conn.execute(
                f"UPDATE reminders SET {', '.join(cols)} WHERE id = ? AND user_id = ?",
                vals,
            )
            row = conn.execute(
                "SELECT * FROM reminders WHERE id = ? AND user_id = ?",
                (reminder_id, user_id),
            ).fetchone()
            return self._row_to_reminder(row) if row else None

    def delete_reminder(self, user_id: str, reminder_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM reminders WHERE id = ? AND user_id = ?",
                (reminder_id, user_id),
            )
            return cur.rowcount > 0

    def delete_reminders_for_target(self, user_id: str, target_id: str) -> int:
        tid = str(target_id or "").strip()
        if not tid:
            return 0
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM reminders WHERE user_id = ? AND target_id = ?",
                (user_id, tid),
            )
            return cur.rowcount

    def disable_reminders_for_target(self, user_id: str, target_id: str) -> int:
        tid = str(target_id or "").strip()
        if not tid:
            return 0
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE reminders SET enabled = 0, updated_at = ? WHERE user_id = ? AND target_id = ? AND enabled = 1",
                (utc_now_iso(), user_id, tid),
            )
            return cur.rowcount

    def snapshot_reminders_state(self, user_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM reminders WHERE user_id = ?",
                    (user_id,),
                ).fetchall()
            ]
        return {"reminders": rows}

    def restore_reminders_state(self, user_id: str, snapshot: dict[str, Any]) -> list[dict[str, Any]]:
        now = utc_now_iso()
        with self.transaction() as conn:
            conn.execute("DELETE FROM reminders WHERE user_id = ?", (user_id,))
            for row in snapshot.get("reminders") or []:
                conn.execute(
                    """
                    INSERT INTO reminders (
                        id, user_id, target_type, target_id, title, body,
                        time_hhmm, days_of_week_json, enabled, skip_if_done,
                        url, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row["id"],
                        user_id,
                        row.get("target_type", "custom"),
                        row.get("target_id", ""),
                        row["title"],
                        row.get("body", ""),
                        row["time_hhmm"],
                        row.get("days_of_week_json", "[]"),
                        int(row.get("enabled", 1)),
                        int(row.get("skip_if_done", 1)),
                        row.get("url", "/#tab=habits"),
                        row.get("created_at") or now,
                        row.get("updated_at") or now,
                    ),
                )
            rows = conn.execute(
                """
                SELECT * FROM reminders
                WHERE user_id = ?
                ORDER BY enabled DESC, time_hhmm ASC, created_at ASC
                """,
                (user_id,),
            ).fetchall()
            return [self._row_to_reminder(r) for r in rows]
