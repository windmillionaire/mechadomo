"""Guided planning sessions DB mixin."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from app.db.schema import (
    VALID_PLAN_STATUSES,
    BaseScheduleDB,
    _clamp_int,
    _clean_choice,
    _clean_date,
    _loads_json,
    new_id,
    utc_now_iso,
)


class PlanningMixin(BaseScheduleDB):
    def _plan_session_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "user_id": row["user_id"],
            "horizon_start": row["horizon_start"],
            "horizon_days": int(row["horizon_days"]),
            "current_step": int(row["current_step"]),
            "status": row["status"],
            "brain_dump": row["brain_dump"],
            "state": _loads_json(row["state_json"], {}),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def get_active_planning_session(self, user_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM planning_sessions
                WHERE user_id = ? AND status = 'draft'
                ORDER BY updated_at DESC LIMIT 1
                """,
                (user_id,),
            ).fetchone()
        return self._plan_session_dict(row) if row else None

    def get_planning_session(self, user_id: str, session_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM planning_sessions WHERE id = ? AND user_id = ?",
                (session_id, user_id),
            ).fetchone()
        return self._plan_session_dict(row) if row else None

    def create_planning_session(
        self,
        user_id: str,
        *,
        horizon_start: str,
        horizon_days: int = 3,
        brain_dump: str = "",
        state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_start = _clean_date(horizon_start)
        if not clean_start:
            raise ValueError("Invalid horizon_start date.")
        days = _clamp_int(horizon_days, 1, 7, 3)
        now = utc_now_iso()
        sid = new_id("pln")
        with self._connect() as conn:
            conn.execute(
                "UPDATE planning_sessions SET status = 'discarded', updated_at = ? WHERE user_id = ? AND status = 'draft'",
                (now, user_id),
            )
            conn.execute(
                """
                INSERT INTO planning_sessions (
                    id, user_id, horizon_start, horizon_days, current_step,
                    status, brain_dump, state_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 1, 'draft', ?, ?, ?, ?)
                """,
                (
                    sid,
                    user_id,
                    clean_start,
                    days,
                    str(brain_dump or "")[:6000],
                    json.dumps(state or {}),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM planning_sessions WHERE id = ?", (sid,)).fetchone()
        assert row is not None
        return self._plan_session_dict(row)

    def update_planning_session(self, user_id: str, session_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        cur = self.get_planning_session(user_id, session_id)
        if not cur:
            return None
        now = utc_now_iso()
        h_start = _clean_date(updates["horizon_start"]) if updates.get("horizon_start") else cur["horizon_start"]
        h_days = _clamp_int(updates["horizon_days"], 1, 7, cur["horizon_days"]) if updates.get("horizon_days") is not None else cur["horizon_days"]
        step = _clamp_int(updates["current_step"], 1, 4, cur["current_step"]) if updates.get("current_step") is not None else cur["current_step"]
        status = _clean_choice(updates["status"], VALID_PLAN_STATUSES, cur["status"]) if updates.get("status") is not None else cur["status"]
        dump = str(updates["brain_dump"])[:6000] if updates.get("brain_dump") is not None else cur["brain_dump"]
        if isinstance(updates.get("state"), dict):
            merged_state = {**cur["state"], **updates["state"]}
        else:
            merged_state = cur["state"]

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE planning_sessions
                SET horizon_start = ?, horizon_days = ?, current_step = ?, status = ?,
                    brain_dump = ?, state_json = ?, updated_at = ?
                WHERE id = ? AND user_id = ? AND status = 'draft'
                """,
                (h_start, h_days, step, status, dump, json.dumps(merged_state), now, session_id, user_id),
            )
            row = conn.execute("SELECT * FROM planning_sessions WHERE id = ?", (session_id,)).fetchone()
        return self._plan_session_dict(row) if row else None
