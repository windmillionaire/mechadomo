from __future__ import annotations

import json
import sqlite3
from datetime import date
from typing import Any

from app.db.base import FocusDBBase
from app.db.schema import (
    VALID_MED_EVENTS,
    VALID_MED_SLOTS,
    VALID_MED_STATUS,
    VALID_MED_TYPES,
    _clean_scale,
    _clean_tags,
    _loads_json,
    new_id,
    utc_now_iso,
)


class LogsPulsesMixin(FocusDBBase):
    """Legacy daily logs, anytime timestamped moment pulses, and recent activities."""

    @staticmethod
    def _row_to_daily(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["med_feel_tags"] = _loads_json(d.pop("med_feel_tags_json", "[]"), [])
        d["context_tags"] = _loads_json(d.pop("context_tags_json", "[]"), [])
        return d

    def upsert_daily_log(self, user_id: str, local_date: str, data: dict[str, Any]) -> dict[str, Any]:
        day = str(local_date)[:10]
        now = utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM daily_logs WHERE user_id = ? AND local_date = ?", (user_id, day)
            ).fetchone()
            cur = self._row_to_daily(existing) if existing else {}

            focus = _clean_scale(data["focus"]) if "focus" in data else cur.get("focus")
            mood = _clean_scale(data["mood"]) if "mood" in data else cur.get("mood")
            energy = _clean_scale(data["energy"]) if "energy" in data else cur.get("energy")

            med_status = str(data.get("med_status", cur.get("med_status", ""))).strip().lower()
            if med_status not in VALID_MED_STATUS:
                med_status = cur.get("med_status", "")

            med_time_slot = str(data.get("med_time_slot", cur.get("med_time_slot", ""))).strip().lower()
            if med_time_slot not in VALID_MED_SLOTS:
                med_time_slot = ""
            if med_status == "none":
                med_time_slot = ""

            med_feel_tags = (
                _clean_tags(data["med_feel_tags"])
                if "med_feel_tags" in data
                else list(cur.get("med_feel_tags") or [])
            )
            if med_status == "none":
                med_feel_tags = []

            context_tags = (
                _clean_tags(data["context_tags"])
                if "context_tags" in data
                else list(cur.get("context_tags") or [])
            )
            note = (
                str(data["note"] or "").strip()[:500]
                if "note" in data
                else str(cur.get("note") or "")
            )

            lid = str(existing["id"]) if existing else new_id("day")
            conn.execute(
                """
                INSERT INTO daily_logs (
                    id, user_id, local_date, focus, mood, energy,
                    med_status, med_time_slot, med_feel_tags_json, context_tags_json,
                    note, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, local_date) DO UPDATE SET
                    focus = excluded.focus,
                    mood = excluded.mood,
                    energy = excluded.energy,
                    med_status = excluded.med_status,
                    med_time_slot = excluded.med_time_slot,
                    med_feel_tags_json = excluded.med_feel_tags_json,
                    context_tags_json = excluded.context_tags_json,
                    note = excluded.note,
                    updated_at = excluded.updated_at
                """,
                (
                    lid,
                    user_id,
                    day,
                    focus,
                    mood,
                    energy,
                    med_status,
                    med_time_slot,
                    json.dumps(med_feel_tags),
                    json.dumps(context_tags),
                    note,
                    now,
                    now,
                ),
            )
            saved = conn.execute(
                "SELECT * FROM daily_logs WHERE user_id = ? AND local_date = ?", (user_id, day)
            ).fetchone()
            assert saved is not None
            return self._row_to_daily(saved)

    def get_daily_log(self, user_id: str, local_date: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM daily_logs WHERE user_id = ? AND local_date = ?",
                (user_id, str(local_date)[:10]),
            ).fetchone()
            return self._row_to_daily(row) if row else None

    def list_daily_logs(self, user_id: str, *, since_date: str = "", limit: int = 120) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if since_date:
                rows = conn.execute(
                    "SELECT * FROM daily_logs WHERE user_id = ? AND local_date >= ? ORDER BY local_date DESC LIMIT ?",
                    (user_id, since_date[:10], limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM daily_logs WHERE user_id = ? ORDER BY local_date DESC LIMIT ?",
                    (user_id, limit),
                ).fetchall()
            return [self._row_to_daily(r) for r in rows]

    @staticmethod
    def _row_to_pulse(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["tags"] = _loads_json(d.pop("tags_json", "[]"), [])
        raw_me = _loads_json(d.pop("med_events_json", "[]"), [])
        med_events: list[dict[str, str]] = []
        if isinstance(raw_me, list):
            for item in raw_me:
                if not isinstance(item, dict):
                    continue
                ev = str(item.get("event") or item.get("med_event") or "").strip().lower()
                if not ev or ev not in VALID_MED_EVENTS:
                    continue
                med_events.append(
                    {
                        "med_id": str(item.get("med_id") or "").strip()[:60],
                        "med_name": str(item.get("med_name") or "").strip()[:120],
                        "med_type": str(item.get("med_type") or "").strip().lower()[:40],
                        "event": ev,
                    }
                )
        if not med_events and str(d.get("med_event") or "").strip():
            legacy_ev = str(d.get("med_event") or "").strip().lower()
            if legacy_ev in VALID_MED_EVENTS and legacy_ev:
                med_events = [
                    {
                        "med_id": str(d.get("med_id") or "").strip()[:60],
                        "med_name": str(d.get("med_name") or "").strip()[:120],
                        "med_type": "",
                        "event": legacy_ev,
                    }
                ]
        d["med_events"] = med_events
        return d

    @staticmethod
    def _pick_primary_med_event(med_events: list[dict[str, str]]) -> dict[str, str] | None:
        if not med_events:
            return None
        for item in med_events:
            if item.get("med_type") == "stimulant":
                return item
        return med_events[0]

    @staticmethod
    def _normalize_med_events(
        conn: sqlite3.Connection,
        user_id: str,
        raw_med_events: Any,
    ) -> list[dict[str, str]]:
        if not isinstance(raw_med_events, list):
            return []
        med_rows = conn.execute(
            "SELECT id, name, dose, med_type FROM medications WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        meds_by_id = {str(r["id"]): r for r in med_rows}

        out: list[dict[str, str]] = []
        idx_by_key: dict[str, int] = {}
        for item in raw_med_events:
            if not isinstance(item, dict):
                continue
            ev = str(item.get("event") or item.get("med_event") or "").strip().lower()
            if not ev or ev not in VALID_MED_EVENTS:
                continue
            mid = str(item.get("med_id") or "").strip()[:60]
            mname = str(item.get("med_name") or "").strip()[:120]
            mtype = str(item.get("med_type") or "").strip().lower()[:40]
            if mid:
                mrow = meds_by_id.get(mid)
                if mrow is not None:
                    if not mname:
                        mname = f"{mrow['name']} {mrow['dose']}".strip()[:120]
                    if not mtype or mtype not in VALID_MED_TYPES:
                        mtype = str(mrow["med_type"] or "").strip().lower()
                else:
                    mid = ""
            if mtype and mtype not in VALID_MED_TYPES:
                mtype = ""

            entry = {
                "med_id": mid,
                "med_name": mname,
                "med_type": mtype,
                "event": ev,
            }
            dedupe_key = f"id:{mid}" if mid else (f"name:{mname.lower()}" if mname else "generic")
            if dedupe_key in idx_by_key:
                out[idx_by_key[dedupe_key]] = entry
            else:
                if len(out) >= 24:
                    continue
                idx_by_key[dedupe_key] = len(out)
                out.append(entry)
        return out

    def create_pulse(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        client_id = str(data.get("client_id") or "").strip()[:80]
        with self._connect() as conn:
            if client_id:
                dup = conn.execute(
                    "SELECT * FROM moment_pulses WHERE user_id = ? AND client_id = ?",
                    (user_id, client_id),
                ).fetchone()
                if dup:
                    return self._row_to_pulse(dup)

            local_date = str(data.get("local_date") or date.today().isoformat())[:10]
            occurred_at = str(data.get("occurred_at") or now)[:40]
            time_label = str(data.get("time_label") or "")[:16]
            tz = str(data.get("tz") or "").strip()[:64]
            focus = _clean_scale(data.get("focus"))
            mood = _clean_scale(data.get("mood"))
            energy = _clean_scale(data.get("energy"))

            med_events = self._normalize_med_events(conn, user_id, data.get("med_events"))
            if med_events:
                primary = self._pick_primary_med_event(med_events)
                assert primary is not None
                med_event = primary["event"]
                med_id = primary["med_id"]
                med_name = primary["med_name"]
            else:
                med_event = str(data.get("med_event") or "").strip().lower()
                if med_event not in VALID_MED_EVENTS:
                    med_event = ""
                med_id = str(data.get("med_id") or "").strip()[:60]
                med_name = str(data.get("med_name") or "").strip()[:120]
                med_type = ""
                if med_id:
                    mrow = conn.execute(
                        "SELECT name, dose, med_type FROM medications WHERE id = ? AND user_id = ?",
                        (med_id, user_id),
                    ).fetchone()
                    if mrow:
                        if not med_name:
                            med_name = f"{mrow['name']} {mrow['dose']}".strip()[:120]
                        med_type = str(mrow["med_type"] or "").strip().lower()
                    else:
                        med_id = ""
                if not med_event:
                    med_id = ""
                    med_name = ""
                    med_events = []
                else:
                    if med_event == "no_med" and not med_id and not med_name:
                        med_id = ""
                        med_name = ""
                    med_events = [
                        {
                            "med_id": med_id,
                            "med_name": med_name,
                            "med_type": med_type if med_type in VALID_MED_TYPES else "",
                            "event": med_event,
                        }
                    ]

            tags = _clean_tags(data.get("tags"))
            activity = str(data.get("activity") or "").strip()[:120]
            note = str(data.get("note") or "").strip()[:300]

            pid = new_id("pls")
            conn.execute(
                """
                INSERT INTO moment_pulses (
                    id, user_id, local_date, occurred_at, time_label, tz,
                    focus, mood, energy, med_event, med_id, med_name,
                    med_events_json, tags_json, activity, note, client_id, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    user_id,
                    local_date,
                    occurred_at,
                    time_label,
                    tz,
                    focus,
                    mood,
                    energy,
                    med_event,
                    med_id,
                    med_name,
                    json.dumps(med_events),
                    json.dumps(tags),
                    activity,
                    note,
                    client_id,
                    now,
                ),
            )
            saved = conn.execute("SELECT * FROM moment_pulses WHERE id = ?", (pid,)).fetchone()
            assert saved is not None
            return self._row_to_pulse(saved)

    def list_pulses(
        self,
        user_id: str,
        *,
        local_date: str = "",
        since_date: str = "",
        limit: int = 300,
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if local_date:
                rows = conn.execute(
                    "SELECT * FROM moment_pulses WHERE user_id = ? AND local_date = ? ORDER BY occurred_at ASC LIMIT ?",
                    (user_id, local_date[:10], limit),
                ).fetchall()
            elif since_date:
                rows = conn.execute(
                    "SELECT * FROM moment_pulses WHERE user_id = ? AND local_date >= ? ORDER BY occurred_at DESC LIMIT ?",
                    (user_id, since_date[:10], limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM moment_pulses WHERE user_id = ? ORDER BY occurred_at DESC LIMIT ?",
                    (user_id, limit),
                ).fetchall()
            return [self._row_to_pulse(r) for r in rows]

    def get_pulse(self, user_id: str, pulse_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM moment_pulses WHERE id = ? AND user_id = ?",
                (pulse_id, user_id),
            ).fetchone()
            return self._row_to_pulse(row) if row else None

    def update_pulse(
        self, user_id: str, pulse_id: str, updates: dict[str, Any]
    ) -> dict[str, Any] | None:
        with self.transaction() as conn:
            cur = self.get_pulse(user_id, pulse_id)
            if not cur:
                return None

            local_date = (
                str(updates["local_date"])[:10]
                if "local_date" in updates and str(updates["local_date"] or "").strip()
                else cur["local_date"]
            )
            time_label = (
                str(updates["time_label"] or "").strip()[:16]
                if "time_label" in updates
                else cur["time_label"]
            )
            if "occurred_at" in updates and str(updates["occurred_at"] or "").strip():
                occurred_at = str(updates["occurred_at"]).strip()[:40]
            elif (
                ("local_date" in updates and local_date != cur["local_date"])
                or ("time_label" in updates and time_label != cur["time_label"])
            ):
                hhmm = time_label if (len(time_label) == 5 and time_label[2] == ":") else "12:00"
                occurred_at = f"{local_date}T{hhmm}:00+00:00"
            else:
                occurred_at = cur["occurred_at"]

            focus = _clean_scale(updates["focus"]) if "focus" in updates else cur["focus"]
            mood = _clean_scale(updates["mood"]) if "mood" in updates else cur["mood"]
            energy = _clean_scale(updates["energy"]) if "energy" in updates else cur["energy"]

            tags = _clean_tags(updates["tags"]) if "tags" in updates else list(cur["tags"])
            activity = (
                str(updates["activity"] or "").strip()[:120]
                if "activity" in updates
                else cur["activity"]
            )
            note = str(updates["note"] or "").strip()[:300] if "note" in updates else cur["note"]

            has_med_events_update = "med_events" in updates and updates["med_events"] is not None
            has_legacy_med_update = any(k in updates for k in ("med_event", "med_id", "med_name"))

            if has_med_events_update:
                med_events = self._normalize_med_events(conn, user_id, updates["med_events"])
                if med_events:
                    primary = self._pick_primary_med_event(med_events)
                    assert primary is not None
                    med_event = primary["event"]
                    med_id = primary["med_id"]
                    med_name = primary["med_name"]
                else:
                    legacy_ev = (
                        str(updates.get("med_event") or "").strip().lower()
                        if "med_event" in updates
                        else ""
                    )
                    if legacy_ev in VALID_MED_EVENTS and legacy_ev:
                        med_event = legacy_ev
                        med_id = str(updates.get("med_id") or "").strip()[:60]
                        med_name = str(updates.get("med_name") or "").strip()[:120]
                        med_type = ""
                        if med_id:
                            mrow = conn.execute(
                                "SELECT name, dose, med_type FROM medications WHERE id = ? AND user_id = ?",
                                (med_id, user_id),
                            ).fetchone()
                            if mrow:
                                if not med_name:
                                    med_name = f"{mrow['name']} {mrow['dose']}".strip()[:120]
                                med_type = str(mrow["med_type"] or "").strip().lower()
                            else:
                                med_id = ""
                        med_events = [
                            {
                                "med_id": med_id,
                                "med_name": med_name,
                                "med_type": med_type if med_type in VALID_MED_TYPES else "",
                                "event": med_event,
                            }
                        ]
                    else:
                        med_event = ""
                        med_id = ""
                        med_name = ""
                        med_events = []
            elif has_legacy_med_update:
                if "med_event" in updates:
                    med_event = str(updates["med_event"] or "").strip().lower()
                    if med_event not in VALID_MED_EVENTS:
                        med_event = ""
                else:
                    med_event = cur["med_event"]

                med_id = str(updates["med_id"] or "").strip()[:60] if "med_id" in updates else cur["med_id"]
                med_name = (
                    str(updates["med_name"] or "").strip()[:120]
                    if "med_name" in updates
                    else cur["med_name"]
                )
                med_type = ""
                if not med_event:
                    med_id = ""
                    med_name = ""
                    med_events = []
                else:
                    if med_id:
                        mrow = conn.execute(
                            "SELECT name, dose, med_type FROM medications WHERE id = ? AND user_id = ?",
                            (med_id, user_id),
                        ).fetchone()
                        if mrow:
                            if "med_id" in updates and not ("med_name" in updates and med_name):
                                med_name = f"{mrow['name']} {mrow['dose']}".strip()[:120]
                            elif not med_name:
                                med_name = f"{mrow['name']} {mrow['dose']}".strip()[:120]
                            med_type = str(mrow["med_type"] or "").strip().lower()
                        else:
                            med_id = ""
                            if not ("med_name" in updates and med_name):
                                med_name = ""
                    if med_event == "no_med" and "med_id" not in updates and "med_name" not in updates:
                        if not cur.get("med_id") and not cur.get("med_name"):
                            med_id = ""
                            med_name = ""
                    med_events = [
                        {
                            "med_id": med_id,
                            "med_name": med_name,
                            "med_type": med_type if med_type in VALID_MED_TYPES else "",
                            "event": med_event,
                        }
                    ]
            else:
                med_event = cur["med_event"]
                med_id = cur["med_id"]
                med_name = cur["med_name"]
                med_events = list(cur.get("med_events") or [])

            if (
                focus is None
                and mood is None
                and energy is None
                and not med_event
                and not med_events
                and not tags
                and not activity
                and not note
            ):
                raise ValueError("Select at least one facet, tag, activity, or note.")

            conn.execute(
                """
                UPDATE moment_pulses
                SET local_date = ?, occurred_at = ?, time_label = ?,
                    focus = ?, mood = ?, energy = ?,
                    med_event = ?, med_id = ?, med_name = ?, med_events_json = ?,
                    tags_json = ?, activity = ?, note = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    local_date,
                    occurred_at,
                    time_label,
                    focus,
                    mood,
                    energy,
                    med_event,
                    med_id,
                    med_name,
                    json.dumps(med_events),
                    json.dumps(tags),
                    activity,
                    note,
                    pulse_id,
                    user_id,
                ),
            )
            row = conn.execute(
                "SELECT * FROM moment_pulses WHERE id = ? AND user_id = ?",
                (pulse_id, user_id),
            ).fetchone()
            return self._row_to_pulse(row) if row else None

    def delete_pulse(self, user_id: str, pulse_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM moment_pulses WHERE id = ? AND user_id = ?",
                (pulse_id, user_id),
            )
            return cur.rowcount > 0

    def list_recent_activities(self, user_id: str, *, limit: int = 24) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT activity, COUNT(1) AS cnt, MAX(occurred_at) AS last_seen
                FROM moment_pulses
                WHERE user_id = ? AND TRIM(activity) != ''
                GROUP BY LOWER(TRIM(activity))
                ORDER BY cnt DESC, last_seen DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
            return [str(r["activity"]).strip() for r in rows if str(r["activity"]).strip()]
