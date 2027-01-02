"""Medications, medication events, and lab results persistence."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any

from app.db.schema import BaseDatabase, new_id, utc_now


class MedsLabsMixin(BaseDatabase):
    # ── Medications & Supplements ─────────────────────────────────────────────

    @staticmethod
    def _format_dose_step(row: Any) -> dict[str, Any]:
        d = dict(row)
        d["is_sample"] = bool(d.get("is_sample"))
        return d

    def create_med(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        mid = data.get("id") or new_id("med")
        slot = str(data.get("schedule_slot") or "morning").strip().lower()
        sched_day = str(data.get("schedule_day") or "").strip().lower() if slot == "weekly" else ""
        dose = str(data.get("dose") or "").strip()[:80]
        started_on = str(data.get("started_on") or date.today().isoformat())[:10]
        intended_effect = str(data.get("intended_effect") or "").strip()[:300]
        change_note = str(data.get("change_note") or "").strip()[:300]
        notes = str(data.get("notes") or "").strip()[:1000]
        is_sample = 1 if data.get("is_sample") else 0
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO med_regimen (
                    id, user_id, name, kind, dose, schedule_slot, schedule_day, active,
                    started_on, ended_on, intended_effect, change_note, notes, is_sample, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    user_id,
                    str(data.get("name") or "").strip()[:120],
                    str(data.get("kind") or "medication"),
                    dose,
                    slot,
                    sched_day[:16],
                    1 if data.get("active", True) else 0,
                    started_on,
                    str(data.get("ended_on") or "")[:10],
                    intended_effect,
                    change_note,
                    notes,
                    is_sample,
                    now,
                    now,
                ),
            )
            steps: list[dict[str, Any]] = []
            if dose or started_on:
                step_id = new_id("mdh")
                init_reason = change_note or (f"Started {dose}".strip() if dose else "Started")
                conn.execute(
                    """
                    INSERT INTO med_dose_history (
                        id, user_id, regimen_id, dose, effective_on, change_reason, is_sample, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (step_id, user_id, mid, dose, started_on, init_reason[:300], is_sample, now),
                )
                step_row = conn.execute("SELECT * FROM med_dose_history WHERE id = ?", (step_id,)).fetchone()
                if step_row:
                    steps.append(self._format_dose_step(step_row))
            row = conn.execute("SELECT * FROM med_regimen WHERE id = ? AND user_id = ?", (mid, user_id)).fetchone()
            d = dict(row)
            d["active"] = bool(d["active"])
            d["dose_history"] = steps
            return d

    def get_med(self, user_id: str, med_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM med_regimen WHERE id = ? AND user_id = ?", (med_id, user_id)).fetchone()
            if not row:
                return None
            step_rows = conn.execute(
                """
                SELECT * FROM med_dose_history
                WHERE user_id = ? AND regimen_id = ?
                ORDER BY effective_on ASC, created_at ASC
                """,
                (user_id, med_id),
            ).fetchall()
            d = dict(row)
            d["active"] = bool(d["active"])
            d["dose_history"] = [self._format_dose_step(s) for s in step_rows]
            return d

    def list_med_dose_history(self, user_id: str, regimen_id: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if regimen_id:
                rows = conn.execute(
                    """
                    SELECT * FROM med_dose_history
                    WHERE user_id = ? AND regimen_id = ?
                    ORDER BY effective_on ASC, created_at ASC
                    """,
                    (user_id, regimen_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM med_dose_history
                    WHERE user_id = ?
                    ORDER BY effective_on ASC, created_at ASC
                    """,
                    (user_id,),
                ).fetchall()
            return [self._format_dose_step(r) for r in rows]

    def list_meds(self, user_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM med_regimen WHERE user_id = ? ORDER BY active DESC, schedule_slot ASC, name ASC",
                (user_id,),
            ).fetchall()
            step_rows = conn.execute(
                """
                SELECT * FROM med_dose_history
                WHERE user_id = ?
                ORDER BY effective_on ASC, created_at ASC
                """,
                (user_id,),
            ).fetchall()
            steps_by_regimen: dict[str, list[dict[str, Any]]] = {}
            for sr in step_rows:
                sd = self._format_dose_step(sr)
                steps_by_regimen.setdefault(sd["regimen_id"], []).append(sd)
            out = []
            for r in rows:
                d = dict(r)
                d["active"] = bool(d["active"])
                d["dose_history"] = steps_by_regimen.get(d["id"], [])
                out.append(d)
            return out

    def update_med(self, user_id: str, med_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "name",
            "kind",
            "dose",
            "schedule_slot",
            "schedule_day",
            "active",
            "started_on",
            "ended_on",
            "intended_effect",
            "change_note",
            "notes",
        }
        cols: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed:
                continue
            if k == "active":
                cols.append("active = ?")
                vals.append(1 if v else 0)
            elif k == "intended_effect":
                cols.append("intended_effect = ?")
                vals.append(str(v or "").strip()[:300])
            elif k == "change_note":
                cols.append("change_note = ?")
                vals.append(str(v or "").strip()[:300])
            else:
                cols.append(f"{k} = ?")
                vals.append(v)
        if not cols:
            return self.get_med(user_id, med_id)
        cols.append("updated_at = ?")
        vals.append(utc_now())
        vals.extend([med_id, user_id])
        with self.connect() as conn:
            cur = conn.execute(f"UPDATE med_regimen SET {', '.join(cols)} WHERE id = ? AND user_id = ?", vals)
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM med_regimen WHERE id = ? AND user_id = ?", (med_id, user_id)).fetchone()
            step_rows = conn.execute(
                """
                SELECT * FROM med_dose_history
                WHERE user_id = ? AND regimen_id = ?
                ORDER BY effective_on ASC, created_at ASC
                """,
                (user_id, med_id),
            ).fetchall()
            d = dict(row)
            d["active"] = bool(d["active"])
            d["dose_history"] = [self._format_dose_step(s) for s in step_rows]
            return d

    def record_med_dose_change(
        self,
        user_id: str,
        med_id: str,
        *,
        dose: str,
        effective_on: str,
        change_reason: str = "",
        is_sample: bool = False,
    ) -> dict[str, Any] | None:
        """Append a dated dose-titration step to med_dose_history and update current med_regimen dose/change_note."""
        now = utc_now()
        clean_dose = str(dose or "").strip()[:80]
        eff_date = str(effective_on or date.today().isoformat())[:10]
        reason = str(change_reason or "").strip()[:300]
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM med_regimen WHERE id = ? AND user_id = ?",
                (med_id, user_id),
            ).fetchone()
            if not existing:
                return None
            prior_steps = conn.execute(
                "SELECT COUNT(*) FROM med_dose_history WHERE user_id = ? AND regimen_id = ?",
                (user_id, med_id),
            ).fetchone()[0]
            # Preserve pre-migration baseline dose before appending the new step
            if prior_steps == 0:
                old_dose = str(existing["dose"] or "").strip()
                old_start = str(existing["started_on"] or eff_date)[:10]
                if old_dose and (old_start < eff_date or old_dose != clean_dose):
                    base_reason = str(existing["change_note"] or "").strip() or f"Initial dose ({old_dose})"
                    conn.execute(
                        """
                        INSERT INTO med_dose_history (
                            id, user_id, regimen_id, dose, effective_on, change_reason, is_sample, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_id("mdh"),
                            user_id,
                            med_id,
                            old_dose,
                            old_start,
                            base_reason[:300],
                            1 if existing["is_sample"] else 0,
                            existing["created_at"] or now,
                        ),
                    )
            step_id = new_id("mdh")
            effective_reason = reason or f"Adjusted dose to {clean_dose}"
            conn.execute(
                """
                INSERT INTO med_dose_history (
                    id, user_id, regimen_id, dose, effective_on, change_reason, is_sample, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    step_id,
                    user_id,
                    med_id,
                    clean_dose,
                    eff_date,
                    effective_reason[:300],
                    1 if (is_sample or existing["is_sample"]) else 0,
                    now,
                ),
            )
            conn.execute(
                """
                UPDATE med_regimen
                SET dose = ?, change_note = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (clean_dose, effective_reason[:300], now, med_id, user_id),
            )
            row = conn.execute("SELECT * FROM med_regimen WHERE id = ? AND user_id = ?", (med_id, user_id)).fetchone()
            step_rows = conn.execute(
                """
                SELECT * FROM med_dose_history
                WHERE user_id = ? AND regimen_id = ?
                ORDER BY effective_on ASC, created_at ASC
                """,
                (user_id, med_id),
            ).fetchall()
            med_dict = dict(row)
            med_dict["active"] = bool(med_dict["active"])
            med_dict["dose_history"] = [self._format_dose_step(s) for s in step_rows]
            new_step = next((s for s in med_dict["dose_history"] if s["id"] == step_id), None)
            return {"med": med_dict, "step": new_step}

    def delete_med_dose_history_steps(self, user_id: str, step_ids: Sequence[str]) -> int:
        clean_ids = [str(s).strip() for s in step_ids if str(s).strip()]
        if not clean_ids:
            return 0
        placeholders = ", ".join("?" for _ in clean_ids)
        with self.connect() as conn:
            cur = conn.execute(
                f"DELETE FROM med_dose_history WHERE user_id = ? AND id IN ({placeholders})",
                [user_id, *clean_ids],
            )
            return cur.rowcount

    def delete_med_dose_history_step(self, user_id: str, med_id: str, step_id: str) -> dict[str, Any] | None:
        """Delete a single dose-history step scoped to user_id & regimen_id, syncing med_regimen to latest remaining step."""
        clean_step = str(step_id or "").strip()
        if not clean_step:
            return None
        with self.connect() as conn:
            med_row = conn.execute(
                "SELECT * FROM med_regimen WHERE id = ? AND user_id = ?",
                (med_id, user_id),
            ).fetchone()
            if not med_row:
                return None
            step_row = conn.execute(
                "SELECT * FROM med_dose_history WHERE id = ? AND user_id = ? AND regimen_id = ?",
                (clean_step, user_id, med_id),
            ).fetchone()
            if not step_row:
                return None
            conn.execute(
                "DELETE FROM med_dose_history WHERE id = ? AND user_id = ? AND regimen_id = ?",
                (clean_step, user_id, med_id),
            )
            remaining_rows = conn.execute(
                """
                SELECT * FROM med_dose_history
                WHERE user_id = ? AND regimen_id = ?
                ORDER BY effective_on ASC, created_at ASC
                """,
                (user_id, med_id),
            ).fetchall()
            remaining_steps = [self._format_dose_step(s) for s in remaining_rows]
            now = utc_now()
            if remaining_steps:
                latest = remaining_steps[-1]
                conn.execute(
                    """
                    UPDATE med_regimen
                    SET dose = ?, change_note = ?, updated_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (
                        str(latest.get("dose") or "").strip()[:80],
                        str(latest.get("change_reason") or "").strip()[:300],
                        now,
                        med_id,
                        user_id,
                    ),
                )
            else:
                conn.execute(
                    "UPDATE med_regimen SET updated_at = ? WHERE id = ? AND user_id = ?",
                    (now, med_id, user_id),
                )
            updated_row = conn.execute(
                "SELECT * FROM med_regimen WHERE id = ? AND user_id = ?",
                (med_id, user_id),
            ).fetchone()
            med_dict = dict(updated_row)
            med_dict["active"] = bool(med_dict["active"])
            med_dict["dose_history"] = remaining_steps
            return {
                "deleted_step": self._format_dose_step(step_row),
                "med": med_dict,
                "dose_history": remaining_steps,
            }

    def delete_med(self, user_id: str, med_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM med_regimen WHERE id = ? AND user_id = ?", (med_id, user_id))
            return cur.rowcount > 0

    def log_med_event(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        ev_id = data.get("id") or new_id("mev")
        local_date = str(data.get("local_date") or date.today().isoformat())[:10]
        taken_at = str(data.get("taken_at") or f"{local_date}T08:00")
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO med_events (
                    id, user_id, regimen_id, med_name, dose, schedule_slot,
                    local_date, taken_at, status, notes, is_sample, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ev_id,
                    user_id,
                    data.get("regimen_id"),
                    str(data.get("med_name") or "").strip()[:120],
                    str(data.get("dose") or "").strip()[:80],
                    str(data.get("schedule_slot") or "prn"),
                    local_date,
                    taken_at,
                    str(data.get("status") or "taken"),
                    str(data.get("notes") or "")[:500],
                    1 if data.get("is_sample") else 0,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM med_events WHERE id = ? AND user_id = ?", (ev_id, user_id)).fetchone()
            return dict(row)

    def log_med_stack(
        self,
        user_id: str,
        *,
        schedule_slot: str,
        local_date: str,
        taken_at: str,
        schedule_day: str = "",
    ) -> list[dict[str, Any]]:
        now = utc_now()
        created: list[dict[str, Any]] = []
        with self.connect() as conn:
            if schedule_slot == "weekly" and schedule_day:
                meds = conn.execute(
                    "SELECT * FROM med_regimen WHERE user_id = ? AND active = 1 "
                    "AND schedule_slot = 'weekly' AND lower(schedule_day) = ?",
                    (user_id, schedule_day.strip().lower()),
                ).fetchall()
            else:
                meds = conn.execute(
                    "SELECT * FROM med_regimen WHERE user_id = ? AND active = 1 AND schedule_slot = ?",
                    (user_id, schedule_slot),
                ).fetchall()
            for m in meds:
                exists = conn.execute(
                    "SELECT * FROM med_events WHERE user_id = ? AND regimen_id = ? AND local_date = ?",
                    (user_id, m["id"], local_date),
                ).fetchone()
                if exists:
                    created.append(dict(exists))
                    continue
                ev_id = new_id("mev")
                conn.execute(
                    """
                    INSERT INTO med_events (
                        id, user_id, regimen_id, med_name, dose, schedule_slot,
                        local_date, taken_at, status, notes, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'taken', '', ?)
                    """,
                    (ev_id, user_id, m["id"], m["name"], m["dose"], schedule_slot, local_date, taken_at, now),
                )
                row = conn.execute("SELECT * FROM med_events WHERE id = ?", (ev_id,)).fetchone()
                created.append(dict(row))
        return created

    def list_med_events(
        self,
        user_id: str,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if start_date:
            clauses.append("local_date >= ?")
            params.append(start_date)
        if end_date:
            clauses.append("local_date <= ?")
            params.append(end_date)
        params.append(max(1, min(limit, 2000)))
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM med_events WHERE {' AND '.join(clauses)} "
                "ORDER BY local_date DESC, taken_at DESC LIMIT ?",
                params,
            ).fetchall()
            return [dict(r) for r in rows]

    def get_med_event(self, user_id: str, event_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM med_events WHERE id = ? AND user_id = ?", (event_id, user_id)
            ).fetchone()
            return dict(row) if row else None

    def update_med_event(self, user_id: str, event_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"med_name", "dose", "schedule_slot", "local_date", "taken_at", "status", "notes"}
        cols: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed or v is None:
                continue
            if k == "med_name":
                clean = str(v).strip()[:120]
                if not clean:
                    continue
                cols.append("med_name = ?")
                vals.append(clean)
            elif k == "dose":
                cols.append("dose = ?")
                vals.append(str(v).strip()[:80])
            elif k == "schedule_slot":
                cols.append("schedule_slot = ?")
                vals.append(str(v).strip().lower()[:20])
            elif k == "local_date":
                clean_d = str(v).strip()[:10]
                if clean_d:
                    cols.append("local_date = ?")
                    vals.append(clean_d)
            elif k == "taken_at":
                clean_t = str(v).strip()[:32]
                if clean_t:
                    cols.append("taken_at = ?")
                    vals.append(clean_t)
                    if "local_date" not in updates and len(clean_t) >= 10:
                        cols.append("local_date = ?")
                        vals.append(clean_t[:10])
            elif k == "status":
                st = str(v).strip().lower()
                if st in {"taken", "skipped", "missed"}:
                    cols.append("status = ?")
                    vals.append(st)
            elif k == "notes":
                cols.append("notes = ?")
                vals.append(str(v).strip()[:500])
        if not cols:
            return self.get_med_event(user_id, event_id)
        vals.extend([event_id, user_id])
        with self.connect() as conn:
            cur = conn.execute(f"UPDATE med_events SET {', '.join(cols)} WHERE id = ? AND user_id = ?", vals)
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM med_events WHERE id = ? AND user_id = ?", (event_id, user_id)
            ).fetchone()
            return dict(row) if row else None

    def delete_med_event(self, user_id: str, event_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM med_events WHERE id = ? AND user_id = ?", (event_id, user_id))
            return cur.rowcount > 0

    # ── Labs ──────────────────────────────────────────────────────────────────

    def create_lab(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        lid = data.get("id") or new_id("lab")
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO lab_results (
                    id, user_id, test_date, panel_name, biomarker, value_num, value_text,
                    unit, ref_low, ref_high, flag, attachment_name, notes, is_sample, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lid,
                    user_id,
                    str(data.get("test_date") or date.today().isoformat())[:10],
                    str(data.get("panel_name") or "General")[:100],
                    str(data.get("biomarker") or "").strip()[:120],
                    data.get("value_num"),
                    str(data.get("value_text") or "")[:80],
                    str(data.get("unit") or "")[:40],
                    data.get("ref_low"),
                    data.get("ref_high"),
                    str(data.get("flag") or "normal"),
                    str(data.get("attachment_name") or "")[:200],
                    str(data.get("notes") or "")[:500],
                    1 if data.get("is_sample") else 0,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM lab_results WHERE id = ? AND user_id = ?", (lid, user_id)).fetchone()
            return dict(row)

    def list_labs(self, user_id: str, limit: int = 300) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM lab_results WHERE user_id = ? ORDER BY test_date DESC, panel_name ASC, biomarker ASC LIMIT ?",
                (user_id, max(1, min(limit, 1000))),
            ).fetchall()
            return [dict(r) for r in rows]

    def update_lab(self, user_id: str, lab_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "test_date",
            "panel_name",
            "biomarker",
            "value_num",
            "value_text",
            "unit",
            "ref_low",
            "ref_high",
            "flag",
            "attachment_name",
            "notes",
        }
        cols: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed:
                continue
            cols.append(f"{k} = ?")
            vals.append(v)
        if not cols:
            return None
        vals.extend([lab_id, user_id])
        with self.connect() as conn:
            cur = conn.execute(f"UPDATE lab_results SET {', '.join(cols)} WHERE id = ? AND user_id = ?", vals)
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM lab_results WHERE id = ? AND user_id = ?", (lab_id, user_id)).fetchone()
            return dict(row) if row else None

    def upsert_parsed_lab(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        """Insert a parsed lab result, updating in place if the exact (date, panel, biomarker) already exists."""
        test_date = str(data.get("test_date") or date.today().isoformat())[:10]
        panel_name = str(data.get("panel_name") or "General").strip()[:100]
        biomarker = str(data.get("biomarker") or "").strip()[:120]
        with self.connect() as conn:
            existing = conn.execute(
                """
                SELECT id FROM lab_results
                WHERE user_id = ? AND test_date = ? AND lower(biomarker) = lower(?)
                  AND (lower(panel_name) = lower(?) OR value_text = '')
                ORDER BY created_at DESC LIMIT 1
                """,
                (user_id, test_date, biomarker, panel_name),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE lab_results
                    SET panel_name = ?, biomarker = ?, value_num = ?, value_text = ?,
                        unit = ?, ref_low = ?, ref_high = ?, flag = ?,
                        attachment_name = CASE WHEN ? != '' THEN ? ELSE attachment_name END,
                        notes = ?, is_sample = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (
                        panel_name,
                        biomarker,
                        data.get("value_num"),
                        str(data.get("value_text") or "")[:80],
                        str(data.get("unit") or "")[:40],
                        data.get("ref_low"),
                        data.get("ref_high"),
                        str(data.get("flag") or "normal"),
                        str(data.get("attachment_name") or "")[:200],
                        str(data.get("attachment_name") or "")[:200],
                        str(data.get("notes") or "")[:500],
                        1 if data.get("is_sample") else 0,
                        existing["id"],
                        user_id,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM lab_results WHERE id = ? AND user_id = ?", (existing["id"], user_id)
                ).fetchone()
                return dict(row)
        return self.create_lab(user_id, data)

    def delete_lab(self, user_id: str, lab_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM lab_results WHERE id = ? AND user_id = ?", (lab_id, user_id))
            return cur.rowcount > 0
