"""Tasks CRUD, ordering, rollover, split, rhythm calibration, and snapshot restore DB mixin."""

from __future__ import annotations

import math
import sqlite3
from datetime import date, timedelta
from typing import Any

from app.db.schema import (
    VALID_EFFORTS,
    VALID_SLOTS,
    VALID_TASK_STATUSES,
    VALID_TIERS,
    BaseScheduleDB,
    _clamp_int,
    _clean_choice,
    _clean_date,
    new_id,
    utc_now_iso,
)
from app.planner import WEEKDAY_NAMES, format_minutes_short


class TasksMixin(BaseScheduleDB):
    def _task_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "user_id": row["user_id"],
            "client_id": row["client_id"],
            "parent_id": row["parent_id"],
            "title": row["title"],
            "notes": row["notes"],
            "tier": row["tier"],
            "tag": row["tag"],
            "effort": row["effort"],
            "est_minutes": int(row["est_minutes"]),
            "due_date": row["due_date"],
            "scheduled_date": row["scheduled_date"],
            "time_slot": row["time_slot"],
            "status": row["status"],
            "sort_order": int(row["sort_order"]),
            "rollover_count": int(row["rollover_count"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "completed_at": row["completed_at"],
        }

    def get_task(self, user_id: str, task_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE id = ? AND user_id = ?",
                (task_id, user_id),
            ).fetchone()
        return self._task_dict(row) if row else None

    def list_tasks(
        self,
        user_id: str,
        *,
        statuses: tuple[str, ...] | None = None,
        scheduled_date: str | None = None,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM tasks WHERE user_id = ?"
        params: list[Any] = [user_id]
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            query += f" AND status IN ({placeholders})"
            params.extend(statuses)
        if scheduled_date is not None:
            query += " AND scheduled_date = ?"
            params.append(scheduled_date)
        query += " ORDER BY sort_order ASC, created_at ASC"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [self._task_dict(r) for r in rows]

    def create_task(
        self,
        user_id: str,
        *,
        title: str,
        notes: str = "",
        tier: str = "should",
        tag: str = "",
        effort: str = "medium",
        est_minutes: int = 30,
        due_date: str = "",
        scheduled_date: str = "",
        time_slot: str = "anytime",
        status: str = "todo",
        parent_id: str | None = None,
        sort_order: int | None = None,
        client_id: str = "",
    ) -> dict[str, Any]:
        clean_title = str(title or "").strip()[:240]
        if not clean_title:
            raise ValueError("Task title is required.")
        clean_client_id = str(client_id or "").strip()[:80]
        clean_sched = _clean_date(scheduled_date)
        clean_due = _clean_date(due_date)
        clean_tier = _clean_choice(tier, VALID_TIERS, "should")
        clean_effort = _clean_choice(effort, VALID_EFFORTS, "medium")
        clean_slot = _clean_choice(time_slot, VALID_SLOTS, "anytime")
        clean_status = _clean_choice(status, VALID_TASK_STATUSES, "todo")
        clean_mins = _clamp_int(est_minutes, 5, 480, 30)
        clean_tag = str(tag or "").strip()[:32]
        clean_notes = str(notes or "").strip()[:2000]
        now = utc_now_iso()
        completed_at = now if clean_status == "done" else ""

        with self.transaction() as conn:
            if clean_client_id:
                existing = conn.execute(
                    "SELECT * FROM tasks WHERE user_id = ? AND client_id = ?",
                    (user_id, clean_client_id),
                ).fetchone()
                if existing:
                    return self._task_dict(existing)

            valid_parent: str | None = None
            if parent_id:
                p_row = conn.execute(
                    "SELECT id FROM tasks WHERE id = ? AND user_id = ?",
                    (parent_id, user_id),
                ).fetchone()
                if p_row:
                    valid_parent = p_row["id"]

            if sort_order is None:
                mx = conn.execute(
                    "SELECT COALESCE(MAX(sort_order), 0) AS mx FROM tasks WHERE user_id = ? AND scheduled_date = ?",
                    (user_id, clean_sched),
                ).fetchone()
                order_val = int(mx["mx"]) + 10 if mx else 10
            else:
                order_val = int(sort_order)

            tid = new_id("tsk")
            conn.execute(
                """
                INSERT INTO tasks (
                    id, user_id, client_id, parent_id, title, notes, tier, tag, effort,
                    est_minutes, due_date, scheduled_date, time_slot, status, sort_order,
                    rollover_count, created_at, updated_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                """,
                (
                    tid,
                    user_id,
                    clean_client_id,
                    valid_parent,
                    clean_title,
                    clean_notes,
                    clean_tier,
                    clean_tag,
                    clean_effort,
                    clean_mins,
                    clean_due,
                    clean_sched,
                    clean_slot,
                    clean_status,
                    order_val,
                    now,
                    now,
                    completed_at,
                ),
            )
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
        assert row is not None
        return self._task_dict(row)

    def update_task(
        self,
        user_id: str,
        task_id: str,
        updates: dict[str, Any],
        *,
        today_iso: str = "",
        count_rollover: bool = True,
    ) -> dict[str, Any] | None:
        with self.transaction() as conn:
            # Edits queued before a quick-add synced still refer to its temporary ID.
            if task_id.startswith("qa_"):
                matched = conn.execute(
                    "SELECT id FROM tasks WHERE user_id = ? AND client_id = ?", (user_id, task_id)
                ).fetchone()
                if not matched:
                    return None
                task_id = matched["id"]
            cur = self.get_task(user_id, task_id)
            if not cur:
                return None
            now = utc_now_iso()

            title = str(updates["title"]).strip()[:240] if updates.get("title") is not None else cur["title"]
            title = title or cur["title"]
            notes = str(updates["notes"]).strip()[:2000] if updates.get("notes") is not None else cur["notes"]
            tier = _clean_choice(updates["tier"], VALID_TIERS, cur["tier"]) if updates.get("tier") is not None else cur["tier"]
            tag = str(updates["tag"]).strip()[:32] if updates.get("tag") is not None else cur["tag"]
            effort = _clean_choice(updates["effort"], VALID_EFFORTS, cur["effort"]) if updates.get("effort") is not None else cur["effort"]
            est_minutes = (
                _clamp_int(updates["est_minutes"], 5, 480, cur["est_minutes"])
                if updates.get("est_minutes") is not None
                else cur["est_minutes"]
            )
            due_date = _clean_date(updates["due_date"]) if updates.get("due_date") is not None else cur["due_date"]
            scheduled_date = (
                _clean_date(updates["scheduled_date"])
                if updates.get("scheduled_date") is not None
                else cur["scheduled_date"]
            )
            time_slot = (
                _clean_choice(updates["time_slot"], VALID_SLOTS, cur["time_slot"])
                if updates.get("time_slot") is not None
                else cur["time_slot"]
            )
            status = (
                _clean_choice(updates["status"], VALID_TASK_STATUSES, cur["status"])
                if updates.get("status") is not None
                else cur["status"]
            )
            sort_order = int(updates["sort_order"]) if updates.get("sort_order") is not None else cur["sort_order"]

            completed_at = cur["completed_at"]
            if status == "done" and cur["status"] != "done":
                completed_at = now
            elif status != "done":
                completed_at = ""

            rollover_count = int(cur["rollover_count"])
            if (
                count_rollover
                and cur["status"] == "todo"
                and status == "todo"
                and cur["scheduled_date"]
                and scheduled_date
                and scheduled_date > cur["scheduled_date"]
                and (not today_iso or cur["scheduled_date"] <= today_iso)
            ):
                rollover_count += 1

            if updates.get("scheduled_date") is not None and scheduled_date != cur["scheduled_date"] and updates.get("sort_order") is None:
                mx = conn.execute(
                    "SELECT COALESCE(MAX(sort_order), 0) AS mx FROM tasks WHERE user_id = ? AND scheduled_date = ?",
                    (user_id, scheduled_date),
                ).fetchone()
                sort_order = int(mx["mx"]) + 10 if mx else 10

            conn.execute(
                """
                UPDATE tasks
                SET title = ?, notes = ?, tier = ?, tag = ?, effort = ?, est_minutes = ?,
                    due_date = ?, scheduled_date = ?, time_slot = ?, status = ?,
                    sort_order = ?, rollover_count = ?, updated_at = ?, completed_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    title,
                    notes,
                    tier,
                    tag,
                    effort,
                    est_minutes,
                    due_date,
                    scheduled_date,
                    time_slot,
                    status,
                    sort_order,
                    rollover_count,
                    now,
                    completed_at,
                    task_id,
                    user_id,
                ),
            )
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            return self._task_dict(row) if row else None

    def delete_task(self, user_id: str, task_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM tasks WHERE id = ? AND user_id = ?", (task_id, user_id))
        return cur.rowcount > 0

    def restore_task_snapshot(
        self,
        user_id: str,
        task_id: str,
        snapshot: dict[str, Any],
    ) -> dict[str, Any] | None:
        with self.transaction() as conn:
            cur = self.get_task(user_id, task_id)
            if not cur:
                return None
            now = utc_now_iso()
            sdate = _clean_date(snapshot.get("scheduled_date")) if snapshot.get("scheduled_date") is not None else cur["scheduled_date"]
            slot = _clean_choice(snapshot.get("time_slot"), VALID_SLOTS, cur["time_slot"]) if snapshot.get("time_slot") is not None else cur["time_slot"]
            est_minutes = _clamp_int(snapshot.get("est_minutes"), 5, 480, cur["est_minutes"]) if snapshot.get("est_minutes") is not None else cur["est_minutes"]
            tier = _clean_choice(snapshot.get("tier"), VALID_TIERS, cur["tier"]) if snapshot.get("tier") is not None else cur["tier"]
            status = _clean_choice(snapshot.get("status"), VALID_TASK_STATUSES, cur["status"]) if snapshot.get("status") is not None else cur["status"]
            sort_order = int(snapshot["sort_order"]) if snapshot.get("sort_order") is not None else cur["sort_order"]
            rollover_count = max(0, int(snapshot["rollover_count"])) if snapshot.get("rollover_count") is not None else cur["rollover_count"]
            completed_at = str(snapshot.get("completed_at") or "") if snapshot.get("completed_at") is not None else cur["completed_at"]

            conn.execute(
                """
                UPDATE tasks
                SET scheduled_date = ?, time_slot = ?, est_minutes = ?, tier = ?, status = ?,
                    sort_order = ?, rollover_count = ?, completed_at = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (sdate, slot, est_minutes, tier, status, sort_order, rollover_count, completed_at, now, task_id, user_id),
            )
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            return self._task_dict(row) if row else None

    def reorder_tasks(
        self,
        user_id: str,
        *,
        scheduled_date: str,
        ordered_ids: list[str],
        time_slot: str | None = None,
        today_iso: str = "",
    ) -> list[dict[str, Any]]:
        clean_sched = _clean_date(scheduled_date)
        clean_slot = _clean_choice(time_slot, VALID_SLOTS, "") if time_slot else None
        now = utc_now_iso()
        updated: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        with self.transaction() as conn:
            for idx, raw_tid in enumerate(ordered_ids):
                tid = str(raw_tid or "").strip()
                if not tid:
                    continue
                if tid.startswith("qa_"):
                    matched = conn.execute(
                        "SELECT id FROM tasks WHERE user_id = ? AND client_id = ?",
                        (user_id, tid),
                    ).fetchone()
                    if not matched:
                        continue
                    tid = matched["id"]
                if tid in seen_ids:
                    continue
                seen_ids.add(tid)
                row = conn.execute(
                    "SELECT * FROM tasks WHERE id = ? AND user_id = ?",
                    (tid, user_id),
                ).fetchone()
                if not row:
                    continue
                old_date = row["scheduled_date"]
                rollover = int(row["rollover_count"])
                if (
                    row["status"] == "todo"
                    and old_date
                    and clean_sched
                    and clean_sched > old_date
                    and (not today_iso or old_date <= today_iso)
                ):
                    rollover += 1
                next_slot = clean_slot if clean_slot is not None else row["time_slot"]
                conn.execute(
                    """
                    UPDATE tasks
                    SET scheduled_date = ?, time_slot = ?, sort_order = ?, rollover_count = ?, updated_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (clean_sched, next_slot, (idx + 1) * 10, rollover, now, tid, user_id),
                )
                refreshed = conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
                if refreshed:
                    updated.append(self._task_dict(refreshed))
        return updated

    def rollover_tasks(
        self,
        user_id: str,
        *,
        task_ids: list[str],
        action: str,
        target_date: str = "",
        today_iso: str = "",
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for tid in task_ids:
            if action == "backlog":
                res = self.update_task(
                    user_id, tid, {"scheduled_date": "", "time_slot": "anytime"}, today_iso=today_iso, count_rollover=False
                )
            elif action == "drop":
                res = self.update_task(user_id, tid, {"status": "dropped"}, today_iso=today_iso, count_rollover=False)
            elif action == "done":
                res = self.update_task(user_id, tid, {"status": "done"}, today_iso=today_iso, count_rollover=False)
            elif target_date:
                res = self.update_task(user_id, tid, {"scheduled_date": target_date}, today_iso=today_iso, count_rollover=True)
            else:
                res = None
            if res:
                out.append(res)
        return out

    def split_task(
        self,
        user_id: str,
        task_id: str,
        chunks: list[dict[str, Any]],
        *,
        replace_original: bool = True,
    ) -> list[dict[str, Any]]:
        orig = self.get_task(user_id, task_id)
        if not orig:
            return []
        created: list[dict[str, Any]] = []
        for chunk in chunks:
            ctitle = str(chunk.get("title") or "").strip()
            if not ctitle:
                continue
            created.append(
                self.create_task(
                    user_id,
                    title=ctitle,
                    notes=str(chunk.get("notes") or f"Part of: {orig['title']}"),
                    tier=str(chunk.get("tier") or orig["tier"]),
                    tag=str(chunk.get("tag") or orig["tag"]),
                    effort=str(chunk.get("effort") or orig["effort"]),
                    est_minutes=_clamp_int(chunk.get("est_minutes"), 5, 240, 30),
                    due_date=_clean_date(chunk.get("due_date") or orig["due_date"]),
                    scheduled_date=_clean_date(chunk.get("scheduled_date") if chunk.get("scheduled_date") is not None else orig["scheduled_date"]),
                    time_slot=str(chunk.get("time_slot") or orig["time_slot"] or "anytime"),
                    parent_id=None if replace_original else orig["id"],
                )
            )
        if created and replace_original:
            self.update_task(user_id, task_id, {"status": "dropped"}, count_rollover=False)
        elif created and not replace_original and orig["scheduled_date"]:
            # Park parent container in Backlog so scheduled sub-chunks do not double-count day capacity.
            self.update_task(
                user_id,
                task_id,
                {"scheduled_date": "", "time_slot": "anytime"},
                count_rollover=False,
            )
        return created

    def get_rhythm_summary(
        self,
        user_id: str,
        *,
        today_iso: str,
        days: int = 14,
        profile: dict[str, Any] | None = None,
        active_preset: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Aggregate empirical planned/completed/rollover rhythm over a lookback window."""
        clean_days = _clamp_int(days, 7, 60, 14)
        end_dt = date.fromisoformat(today_iso)
        start_dt = end_dt - timedelta(days=clean_days - 1)
        window_start = start_dt.isoformat()
        window_end = end_dt.isoformat()

        prof = profile or {}
        preset = active_preset or {}
        raw_buffer = preset.get("buffer_pct") if preset.get("buffer_pct") is not None else prof.get("buffer_pct", 20)
        buffer_pct = _clamp_int(raw_buffer, 0, 50, 20)
        default_daily = _clamp_int(prof.get("default_daily_mins", 240), 0, 720, 240)
        raw_wd = preset.get("weekday_mins")
        preset_wd: dict[str, Any] = raw_wd if isinstance(raw_wd, dict) else {}

        with self._connect() as conn:
            window_rows = conn.execute(
                """
                SELECT id, title, tier, est_minutes, scheduled_date, status, rollover_count, completed_at
                FROM tasks
                WHERE user_id = ?
                  AND scheduled_date >= ?
                  AND scheduled_date <= ?
                  AND status IN ('todo', 'done', 'dropped')
                ORDER BY scheduled_date ASC, sort_order ASC
                """,
                (user_id, window_start, window_end),
            ).fetchall()
            dropped_rows = conn.execute(
                """
                SELECT id, title, notes, tier, tag, effort, est_minutes, due_date, scheduled_date, updated_at
                FROM tasks
                WHERE user_id = ? AND status = 'dropped'
                ORDER BY updated_at DESC
                LIMIT 10
                """,
                (user_id,),
            ).fetchall()

        day_planned: dict[str, int] = {}
        day_done: dict[str, int] = {}
        wd_rollovers: list[int] = [0] * 7
        tier_stats: dict[str, dict[str, int]] = {
            "must": {"done": 0, "total": 0},
            "should": {"done": 0, "total": 0},
            "want": {"done": 0, "total": 0},
        }
        rollover_friction_count = 0
        total_active_tasks = 0

        for row in window_rows:
            sdate = str(row["scheduled_date"] or "")
            if not sdate:
                continue
            try:
                wd = date.fromisoformat(sdate).weekday()
            except ValueError:
                continue
            status = str(row["status"] or "todo")
            mins = max(0, int(row["est_minutes"] or 0))
            roll = max(0, int(row["rollover_count"] or 0))
            tier = str(row["tier"] or "should")
            if tier not in tier_stats:
                tier = "should"

            if roll >= 2:
                rollover_friction_count += 1
            if roll >= 1:
                wd_rollovers[wd] += 1

            if status in ("todo", "done"):
                total_active_tasks += 1
                day_planned[sdate] = day_planned.get(sdate, 0) + mins
                tier_stats[tier]["total"] += 1
                if status == "done":
                    day_done[sdate] = day_done.get(sdate, 0) + mins
                    tier_stats[tier]["done"] += 1
                else:
                    day_done.setdefault(sdate, 0)

        dates_by_wd: list[list[str]] = [[] for _ in range(7)]
        for sdate in sorted(day_planned.keys()):
            dates_by_wd[date.fromisoformat(sdate).weekday()].append(sdate)

        usable_factor = max(0.5, (100 - buffer_pct) / 100.0)
        weekdays: list[dict[str, Any]] = []
        suggested_weekday_mins: dict[str, int] = {}

        for wd in range(7):
            current_raw = _clamp_int(preset_wd.get(str(wd), default_daily), 0, 720, default_daily)
            current_usable = 0 if current_raw == 0 else max(15, int(round(current_raw * usable_factor)))
            sample_dates = dates_by_wd[wd]
            sample_days = len(sample_dates)
            has_data = sample_days > 0

            if has_data:
                avg_done = int(round(sum(day_done.get(d, 0) for d in sample_dates) / sample_days))
                avg_plan = int(round(sum(day_planned.get(d, 0) for d in sample_dates) / sample_days))
                if avg_done > 0:
                    raw_needed = avg_done / usable_factor
                    suggested_raw = max(30, min(720, int(math.ceil(raw_needed / 15.0)) * 15))
                elif current_raw == 0:
                    suggested_raw = 0
                else:
                    suggested_raw = max(30, min(current_raw, int(math.ceil((current_raw * 0.75) / 15.0)) * 15))
            else:
                avg_done = 0
                avg_plan = 0
                suggested_raw = current_raw

            suggested_weekday_mins[str(wd)] = suggested_raw
            weekdays.append(
                {
                    "weekday": wd,
                    "name": WEEKDAY_NAMES[wd],
                    "sample_days": sample_days,
                    "avg_completed_mins": avg_done,
                    "avg_planned_mins": avg_plan,
                    "rollover_count": wd_rollovers[wd],
                    "current_raw_mins": current_raw,
                    "current_usable_mins": current_usable,
                    "suggested_raw_mins": suggested_raw,
                    "has_data": has_data,
                }
            )

        active_dates = sorted(day_planned.keys())
        active_days_count = len(active_dates)
        avg_completed_mins = (
            int(round(sum(day_done.get(d, 0) for d in active_dates) / active_days_count))
            if active_days_count > 0
            else 0
        )
        avg_planned_mins = (
            int(round(sum(day_planned.get(d, 0) for d in active_dates) / active_days_count))
            if active_days_count > 0
            else 0
        )
        avg_target_usable_mins = int(round(sum(w["current_usable_mins"] for w in weekdays) / 7.0))

        tier_completion: dict[str, dict[str, Any]] = {}
        for tier_key, counts in tier_stats.items():
            tot = counts["total"]
            dn = counts["done"]
            tier_completion[tier_key] = {
                "done": dn,
                "total": tot,
                "rate_pct": int(round((dn / tot) * 100)) if tot > 0 else None,
            }

        has_calibration_delta = active_days_count > 0 and any(
            w["has_data"] and w["suggested_raw_mins"] != w["current_raw_mins"] for w in weekdays
        )

        # Build calm factual summary
        if active_days_count == 0:
            summary = f"No scheduled task history in the last {clean_days} days yet."
        else:
            under_days = [
                w for w in weekdays if w["has_data"] and w["current_usable_mins"] > 0 and w["avg_completed_mins"] < w["current_usable_mins"] - 15
            ]
            over_days = [
                w for w in weekdays if w["has_data"] and w["avg_completed_mins"] > w["current_usable_mins"] + 15
            ]

            def _join_names(items: list[dict[str, Any]]) -> str:
                names = [str(w["name"]) for w in items]
                if len(names) <= 1:
                    return "".join(names)
                if len(names) == 2:
                    return f"{names[0]} and {names[1]}"
                return f"{', '.join(names[:-1])}, and {names[-1]}"

            if under_days:
                avg_u_done = int(round(sum(w["avg_completed_mins"] for w in under_days) / len(under_days)))
                avg_u_tgt = int(round(sum(w["current_usable_mins"] for w in under_days) / len(under_days)))
                roll_note = (
                    f" ({rollover_friction_count} item{'s' if rollover_friction_count != 1 else ''} rolled 2x+)"
                    if rollover_friction_count > 0
                    else ""
                )
                summary = (
                    f"{_join_names(under_days)} averaged {format_minutes_short(avg_u_done)} completed "
                    f"vs. {format_minutes_short(avg_u_tgt)} target{roll_note}."
                )
            elif over_days:
                avg_o_done = int(round(sum(w["avg_completed_mins"] for w in over_days) / len(over_days)))
                avg_o_tgt = int(round(sum(w["current_usable_mins"] for w in over_days) / len(over_days)))
                summary = (
                    f"{_join_names(over_days)} averaged {format_minutes_short(avg_o_done)} completed, "
                    f"above your {format_minutes_short(avg_o_tgt)} target."
                )
            else:
                summary = f"Completed pace tracks close to your routine targets over the last {clean_days} days."

        dropped_tasks = [
            {
                "id": str(r["id"]),
                "title": str(r["title"]),
                "notes": str(r["notes"]),
                "tier": str(r["tier"]),
                "tag": str(r["tag"]),
                "effort": str(r["effort"]),
                "est_minutes": int(r["est_minutes"]),
                "due_date": str(r["due_date"]),
                "scheduled_date": str(r["scheduled_date"]),
                "updated_at": str(r["updated_at"]),
            }
            for r in dropped_rows
        ]

        return {
            "days_window": clean_days,
            "window_start": window_start,
            "window_end": window_end,
            "active_preset_id": str(preset.get("id") or ""),
            "active_preset_name": str(preset.get("name") or "Routine"),
            "buffer_pct": buffer_pct,
            "active_days_count": active_days_count,
            "total_tasks": total_active_tasks,
            "avg_completed_mins": avg_completed_mins,
            "avg_planned_mins": avg_planned_mins,
            "avg_target_usable_mins": avg_target_usable_mins,
            "tier_completion": tier_completion,
            "rollover_friction_count": rollover_friction_count,
            "weekdays": weekdays,
            "suggested_weekday_mins": suggested_weekday_mins,
            "has_calibration_delta": has_calibration_delta,
            "summary": summary,
            "dropped_tasks": dropped_tasks,
        }
