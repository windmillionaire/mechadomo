"""Health entries and vitals persistence."""

from __future__ import annotations

from datetime import date
from typing import Any

from app.db.schema import (
    BaseDatabase,
    _json_dumps,
    _row_to_entry,
    _row_to_vital,
    new_id,
    utc_now,
)


class EntriesMixin(BaseDatabase):
    # ── Health Entries ────────────────────────────────────────────────────────

    def create_entry(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        eid = data.get("id") or new_id("ent")
        local_date = str(data.get("local_date") or date.today().isoformat())[:10]
        occurred_at = str(data.get("occurred_at") or f"{local_date}T12:00")
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO health_entries (
                    id, user_id, entry_type, local_date, occurred_at, title, raw_input,
                    meal_slot, tags_json, metrics_json, confidence, needs_review, source,
                    parse_status, batch_id, notes, is_sample, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    user_id,
                    str(data.get("entry_type") or "note"),
                    local_date,
                    occurred_at,
                    str(data.get("title") or "Entry").strip()[:200],
                    str(data.get("raw_input") or "")[:1000],
                    str(data.get("meal_slot") or ""),
                    _json_dumps(data.get("tags") or []),
                    _json_dumps(data.get("metrics") or {}),
                    str(data.get("confidence") or "high"),
                    1 if data.get("needs_review") else 0,
                    str(data.get("source") or "manual"),
                    str(data.get("parse_status") or "ready"),
                    str(data.get("batch_id") or ""),
                    str(data.get("notes") or "")[:2000],
                    1 if data.get("is_sample") else 0,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM health_entries WHERE id = ? AND user_id = ?", (eid, user_id)
            ).fetchone()
            return _row_to_entry(row)

    def list_entries(
        self,
        user_id: str,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
        entry_type: str | None = None,
        needs_review_only: bool = False,
        search: str = "",
        limit: int = 400,
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if start_date:
            clauses.append("local_date >= ?")
            params.append(start_date)
        if end_date:
            clauses.append("local_date <= ?")
            params.append(end_date)
        if entry_type and entry_type != "all":
            clauses.append("entry_type = ?")
            params.append(entry_type)
        if needs_review_only:
            clauses.append("needs_review = 1")
        if search.strip():
            like = f"%{search.strip()}%"
            clauses.append("(title LIKE ? OR tags_json LIKE ? OR raw_input LIKE ? OR notes LIKE ?)")
            params.extend([like, like, like, like])
        params.append(max(1, min(limit, 2000)))
        sql = (
            f"SELECT * FROM health_entries WHERE {' AND '.join(clauses)} "
            "ORDER BY local_date DESC, occurred_at DESC, created_at DESC LIMIT ?"
        )
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [_row_to_entry(r) for r in rows]

    def get_entry(self, user_id: str, entry_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM health_entries WHERE id = ? AND user_id = ?", (entry_id, user_id)
            ).fetchone()
            return _row_to_entry(row) if row else None

    def update_entry(self, user_id: str, entry_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "entry_type",
            "local_date",
            "occurred_at",
            "title",
            "meal_slot",
            "tags",
            "metrics",
            "confidence",
            "needs_review",
            "parse_status",
            "notes",
        }
        cols: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed:
                continue
            if k == "tags":
                cols.append("tags_json = ?")
                vals.append(_json_dumps(v if isinstance(v, list) else []))
            elif k == "metrics":
                cols.append("metrics_json = ?")
                vals.append(_json_dumps(v if isinstance(v, dict) else {}))
            elif k == "needs_review":
                cols.append("needs_review = ?")
                vals.append(1 if v else 0)
            else:
                cols.append(f"{k} = ?")
                vals.append(v)
        if not cols:
            return self.get_entry(user_id, entry_id)
        cols.append("updated_at = ?")
        vals.append(utc_now())
        vals.extend([entry_id, user_id])
        with self.connect() as conn:
            cur = conn.execute(
                f"UPDATE health_entries SET {', '.join(cols)} WHERE id = ? AND user_id = ?", vals
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM health_entries WHERE id = ? AND user_id = ?", (entry_id, user_id)
            ).fetchone()
            return _row_to_entry(row) if row else None

    def delete_entry(self, user_id: str, entry_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM health_entries WHERE id = ? AND user_id = ?", (entry_id, user_id)
            )
            return cur.rowcount > 0

    # ── Vitals ────────────────────────────────────────────────────────────────

    def create_vital(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        vid = data.get("id") or new_id("vit")
        local_date = str(data.get("local_date") or date.today().isoformat())[:10]
        recorded_at = str(data.get("recorded_at") or f"{local_date}T08:00")
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO vitals (
                    id, user_id, vital_type, local_date, recorded_at, time_of_day,
                    weight_lb, body_fat_pct, systolic, diastolic, pulse,
                    sleep_hours, sleep_quality, bedtime, wake_time, awakenings, hrv_ms, resting_hr,
                    energy, mood, stress, source, needs_review, notes, is_sample, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    vid,
                    user_id,
                    str(data.get("vital_type") or "weight"),
                    local_date,
                    recorded_at,
                    str(data.get("time_of_day") or ""),
                    data.get("weight_lb"),
                    data.get("body_fat_pct"),
                    data.get("systolic"),
                    data.get("diastolic"),
                    data.get("pulse"),
                    data.get("sleep_hours"),
                    data.get("sleep_quality"),
                    str(data.get("bedtime") or "").strip()[:10],
                    str(data.get("wake_time") or "").strip()[:10],
                    data.get("awakenings"),
                    data.get("hrv_ms"),
                    data.get("resting_hr"),
                    data.get("energy"),
                    data.get("mood"),
                    data.get("stress"),
                    str(data.get("source") or "manual"),
                    1 if data.get("needs_review") else 0,
                    str(data.get("notes") or "")[:1000],
                    1 if data.get("is_sample") else 0,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM vitals WHERE id = ? AND user_id = ?", (vid, user_id)).fetchone()
            return _row_to_vital(row)

    def list_vitals(
        self,
        user_id: str,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
        vital_type: str | None = None,
        limit: int = 600,
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if start_date:
            clauses.append("local_date >= ?")
            params.append(start_date)
        if end_date:
            clauses.append("local_date <= ?")
            params.append(end_date)
        if vital_type and vital_type != "all":
            clauses.append("vital_type = ?")
            params.append(vital_type)
        params.append(max(1, min(limit, 3000)))
        sql = (
            f"SELECT * FROM vitals WHERE {' AND '.join(clauses)} "
            "ORDER BY local_date DESC, recorded_at DESC, created_at DESC LIMIT ?"
        )
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [_row_to_vital(r) for r in rows]

    def get_vital(self, user_id: str, vital_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM vitals WHERE id = ? AND user_id = ?", (vital_id, user_id)
            ).fetchone()
            return _row_to_vital(row) if row else None

    def get_daily_checkin(self, user_id: str, local_date: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM vitals WHERE user_id = ? AND vital_type = 'checkin' AND local_date = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (user_id, local_date[:10]),
            ).fetchone()
            return _row_to_vital(row) if row else None

    def upsert_daily_checkin(
        self,
        user_id: str,
        *,
        local_date: str,
        recorded_at: str,
        energy: int | None = None,
        mood: int | None = None,
        stress: int | None = None,
        notes: str = "",
    ) -> dict[str, Any]:
        """Create or update today's single subjective check-in row without overwriting unset ratings."""
        now = utc_now()
        ld = local_date[:10]
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM vitals WHERE user_id = ? AND vital_type = 'checkin' AND local_date = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (user_id, ld),
            ).fetchone()
            if existing:
                new_e = energy if energy is not None else existing["energy"]
                new_m = mood if mood is not None else existing["mood"]
                new_s = stress if stress is not None else existing["stress"]
                new_notes = notes if notes else existing["notes"]
                conn.execute(
                    "UPDATE vitals SET recorded_at = ?, energy = ?, mood = ?, stress = ?, notes = ?, updated_at = ? "
                    "WHERE id = ?",
                    (recorded_at, new_e, new_m, new_s, new_notes[:1000], now, existing["id"]),
                )
                row = conn.execute("SELECT * FROM vitals WHERE id = ?", (existing["id"],)).fetchone()
                return _row_to_vital(row)
        return self.create_vital(
            user_id,
            {
                "vital_type": "checkin",
                "local_date": ld,
                "recorded_at": recorded_at,
                "energy": energy,
                "mood": mood,
                "stress": stress,
                "notes": notes,
            },
        )

    def update_vital(self, user_id: str, vital_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "local_date",
            "recorded_at",
            "time_of_day",
            "weight_lb",
            "body_fat_pct",
            "systolic",
            "diastolic",
            "pulse",
            "sleep_hours",
            "sleep_quality",
            "bedtime",
            "wake_time",
            "awakenings",
            "hrv_ms",
            "resting_hr",
            "energy",
            "mood",
            "stress",
            "needs_review",
            "notes",
        }
        cols: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed:
                continue
            if k in {"local_date", "recorded_at"}:
                clean_s = str(v or "").strip()
                if not clean_s:
                    continue
                cols.append(f"{k} = ?")
                vals.append(clean_s[:10] if k == "local_date" else clean_s[:32])
            elif k in {"bedtime", "wake_time"}:
                cols.append(f"{k} = ?")
                vals.append(str(v or "").strip()[:10])
            elif k == "time_of_day":
                cols.append("time_of_day = ?")
                vals.append(str(v or "").strip()[:16])
            elif k == "notes":
                cols.append("notes = ?")
                vals.append(str(v or "").strip()[:1000])
            elif k == "needs_review":
                if v is None:
                    continue
                cols.append("needs_review = ?")
                vals.append(1 if v else 0)
            else:
                cols.append(f"{k} = ?")
                vals.append(v)
        if not cols:
            return self.get_vital(user_id, vital_id)
        cols.append("updated_at = ?")
        vals.append(utc_now())
        vals.extend([vital_id, user_id])
        with self.connect() as conn:
            cur = conn.execute(f"UPDATE vitals SET {', '.join(cols)} WHERE id = ? AND user_id = ?", vals)
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM vitals WHERE id = ? AND user_id = ?", (vital_id, user_id)).fetchone()
            return _row_to_vital(row) if row else None

    def delete_vital(self, user_id: str, vital_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM vitals WHERE id = ? AND user_id = ?", (vital_id, user_id))
            return cur.rowcount > 0
