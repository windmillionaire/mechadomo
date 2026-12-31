from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from app.db.base import FocusDBBase
from app.db.schema import (
    VALID_CHECKIN_STATUS,
    VALID_EFFORT,
    VALID_EXP_KINDS,
    VALID_EXP_STATUS,
    VALID_GOALS,
    VALID_HELPED,
    VALID_HELPFUL_RATINGS,
    new_id,
    slugify_tag,
    utc_now_iso,
)
from app.presets import slugify_metric_key

_TIME_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def _clean_logged_time(raw: Any) -> str:
    val = str(raw or "").strip()[:5]
    return val if _TIME_HHMM_RE.match(val) else ""


def _clean_exp_kind(raw: Any) -> str:
    val = str(raw or "lever").strip().lower()
    return val if val in VALID_EXP_KINDS else "lever"


class ExperimentsMixin(FocusDBBase):
    """Custom Lab deck ideas, experiments/habits lifecycle, and daily check-ins."""

    def list_custom_ideas(
        self, user_id: str, *, include_archived: bool = False
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if include_archived:
                rows = conn.execute(
                    "SELECT * FROM catalog_ideas WHERE user_id = ? ORDER BY created_at DESC",
                    (user_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM catalog_ideas WHERE user_id = ? AND archived = 0 ORDER BY created_at DESC",
                    (user_id,),
                ).fetchall()
            return [dict(r) for r in rows]

    def create_custom_idea(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        title = str(data.get("title") or "").strip()[:140]
        if not title:
            raise ValueError("Idea title is required.")
        rule_text = str(data.get("rule_text") or title).strip()[:320]
        why = str(data.get("why_it_helps") or "").strip()[:360]
        goal = str(data.get("goal") or "custom").strip().lower()
        if goal not in VALID_GOALS:
            goal = "custom"
        effort = str(data.get("effort") or data.get("lift") or "low").strip().lower()
        if effort == "micro":
            effort = "low"
        elif effort == "light":
            effort = "medium"
        if effort not in {"low", "medium", "high"}:
            effort = "low"
        try:
            target_days = max(3, min(90, int(data.get("target_days") or 7)))
        except (TypeError, ValueError):
            target_days = 7
        source = str(data.get("source") or "user").strip().lower()
        if source not in {"user", "advisor", "research"}:
            source = "user"
        kind = _clean_exp_kind(data.get("kind"))
        target_metric = slugify_metric_key(str(data.get("target_metric") or ""))
        track_time = 1 if bool(data.get("track_time")) else 0
        base_key = slugify_tag(data.get("key") or title) or new_id("idea")
        key = f"custom_{base_key}" if not base_key.startswith("custom_") else base_key
        now = utc_now_iso()

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM catalog_ideas WHERE user_id = ? AND key = ?",
                (user_id, key),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE catalog_ideas
                    SET title = ?, rule_text = ?, why_it_helps = ?, goal = ?, effort = ?,
                        kind = ?, target_metric = ?, track_time = ?, target_days = ?, archived = 0
                    WHERE id = ?
                    """,
                    (
                        title,
                        rule_text,
                        why,
                        goal,
                        effort,
                        kind,
                        target_metric,
                        track_time,
                        target_days,
                        existing["id"],
                    ),
                )
                row = conn.execute("SELECT * FROM catalog_ideas WHERE id = ?", (existing["id"],)).fetchone()
                assert row is not None
                out = dict(row)
                out["track_time"] = bool(out.get("track_time"))
                return out
            iid = new_id("ida")
            conn.execute(
                """
                INSERT INTO catalog_ideas (
                    id, user_id, key, title, rule_text, why_it_helps,
                    goal, effort, kind, target_metric, track_time,
                    target_days, source, archived, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    iid,
                    user_id,
                    key,
                    title,
                    rule_text,
                    why,
                    goal,
                    effort,
                    kind,
                    target_metric,
                    track_time,
                    target_days,
                    source,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM catalog_ideas WHERE id = ?", (iid,)).fetchone()
            assert row is not None
            out = dict(row)
            out["track_time"] = bool(out.get("track_time"))
            return out

    def delete_custom_idea(self, user_id: str, idea_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM catalog_ideas WHERE id = ? AND user_id = ?",
                (idea_id, user_id),
            )
            return cur.rowcount > 0

    def get_custom_idea_by_key(self, user_id: str, key: str) -> dict[str, Any] | None:
        base_key = slugify_tag(key)
        if not base_key:
            return None
        norm_key = base_key if base_key.startswith("custom_") else f"custom_{base_key}"
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM catalog_ideas WHERE user_id = ? AND key = ?",
                (user_id, norm_key),
            ).fetchone()
            return dict(row) if row else None

    def restore_custom_idea_snapshot(self, user_id: str, previous: dict[str, Any]) -> dict[str, Any] | None:
        iid = str(previous.get("id") or "").strip()
        if not iid:
            return None
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE catalog_ideas
                SET title = ?, rule_text = ?, why_it_helps = ?, goal = ?, effort = ?,
                    target_days = ?, source = ?, archived = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    str(previous.get("title") or ""),
                    str(previous.get("rule_text") or ""),
                    str(previous.get("why_it_helps") or ""),
                    str(previous.get("goal") or "custom"),
                    str(previous.get("effort") or "low"),
                    int(previous.get("target_days") or 7),
                    str(previous.get("source") or "user"),
                    int(previous.get("archived") or 0),
                    iid,
                    user_id,
                ),
            )
            row = conn.execute(
                "SELECT * FROM catalog_ideas WHERE id = ? AND user_id = ?",
                (iid, user_id),
            ).fetchone()
            return dict(row) if row else None

    def create_experiment(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        eid = new_id("exp")
        title = str(data.get("title") or "").strip()[:140]
        rule_text = str(data.get("rule_text") or title).strip()[:320]
        why = str(data.get("why_it_helps") or "").strip()[:360]
        catalog_key = str(data.get("catalog_key") or "").strip()[:80]
        goal = str(data.get("goal") or "custom").strip().lower()
        if goal not in VALID_GOALS:
            goal = "custom"
        lift = str(data.get("effort") or data.get("lift") or "low").strip().lower()
        if lift == "micro":
            lift = "low"
        elif lift == "light":
            lift = "medium"
        if lift not in {"low", "medium", "high"}:
            lift = "low"
        status = str(data.get("status") or "active").strip().lower()
        if status not in VALID_EXP_STATUS:
            status = "active"
        kind = _clean_exp_kind(data.get("kind"))
        target_metric = slugify_metric_key(str(data.get("target_metric") or ""))
        track_time = 1 if bool(data.get("track_time")) else 0
        start_date = str(data.get("start_date") or date.today().isoformat())[:10]
        try:
            target_days = max(3, min(90, int(data.get("target_days") or 7)))
        except (TypeError, ValueError):
            target_days = 7

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO experiments (
                    id, user_id, catalog_key, title, rule_text, why_it_helps,
                    goal, lift, kind, target_metric, track_time,
                    status, start_date, target_days,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    user_id,
                    catalog_key,
                    title,
                    rule_text,
                    why,
                    goal,
                    lift,
                    kind,
                    target_metric,
                    track_time,
                    status,
                    start_date,
                    target_days,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM experiments WHERE id = ?", (eid,)).fetchone()
            assert row is not None
            out = dict(row)
            out["track_time"] = bool(out.get("track_time"))
            return out

    def list_experiments(self, user_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM experiments WHERE user_id = ?
                ORDER BY
                    CASE status
                        WHEN 'active' THEN 0
                        WHEN 'playbook' THEN 1
                        WHEN 'shelved' THEN 2
                        ELSE 3
                    END,
                    updated_at DESC
                """,
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_experiment(self, user_id: str, experiment_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM experiments WHERE id = ? AND user_id = ?",
                (experiment_id, user_id),
            ).fetchone()
            return dict(row) if row else None

    def update_experiment(
        self,
        user_id: str,
        experiment_id: str,
        updates: dict[str, Any],
        *,
        today_date: date | None = None,
    ) -> dict[str, Any] | None:
        with self.transaction() as conn:
            cur = self.get_experiment(user_id, experiment_id)
            if not cur:
                return None
            now = utc_now_iso()
            cols: list[str] = []
            vals: list[Any] = []

            if "title" in updates and str(updates["title"]).strip():
                cols.append("title = ?")
                vals.append(str(updates["title"]).strip()[:140])
            if "rule_text" in updates and str(updates["rule_text"]).strip():
                cols.append("rule_text = ?")
                vals.append(str(updates["rule_text"]).strip()[:320])
            if "why_it_helps" in updates:
                cols.append("why_it_helps = ?")
                vals.append(str(updates["why_it_helps"] or "").strip()[:360])
            if "goal" in updates and str(updates["goal"]).strip().lower() in VALID_GOALS:
                cols.append("goal = ?")
                vals.append(str(updates["goal"]).strip().lower())
            if "kind" in updates:
                cols.append("kind = ?")
                vals.append(_clean_exp_kind(updates["kind"]))
            if "target_metric" in updates:
                cols.append("target_metric = ?")
                vals.append(slugify_metric_key(str(updates["target_metric"] or "")))
            if "track_time" in updates:
                cols.append("track_time = ?")
                vals.append(1 if bool(updates["track_time"]) else 0)
            if "effort" in updates or "lift" in updates:
                raw_eff = str(updates.get("effort") or updates.get("lift") or "").strip().lower()
                if raw_eff == "micro":
                    raw_eff = "low"
                elif raw_eff == "light":
                    raw_eff = "medium"
                if raw_eff in {"low", "medium", "high"}:
                    cols.append("lift = ?")
                    vals.append(raw_eff)
            if "target_days" in updates:
                try:
                    td = max(3, min(90, int(updates["target_days"])))
                    cols.append("target_days = ?")
                    vals.append(td)
                except (TypeError, ValueError):
                    pass
            if "verdict_helped" in updates:
                vh = str(updates["verdict_helped"] or "").strip().lower()
                if vh in VALID_HELPED:
                    cols.append("verdict_helped = ?")
                    vals.append(vh)
            if "verdict_effort" in updates:
                ve = str(updates["verdict_effort"] or "").strip().lower()
                if ve in VALID_EFFORT:
                    cols.append("verdict_effort = ?")
                    vals.append(ve)
            if "verdict_note" in updates:
                cols.append("verdict_note = ?")
                vals.append(str(updates["verdict_note"] or "").strip()[:400])

            if "status" in updates:
                new_status = str(updates["status"]).strip().lower()
                if new_status in VALID_EXP_STATUS:
                    cols.append("status = ?")
                    vals.append(new_status)
                    if new_status == "playbook":
                        cols.append("graduated_at = ?")
                        vals.append(now)
                    elif new_status == "shelved":
                        cols.append("shelved_at = ?")
                        vals.append(now)
                        rotate_days = 30
                        try:
                            if updates.get("rotate_days"):
                                rotate_days = max(7, min(180, int(updates["rotate_days"])))
                        except (TypeError, ValueError):
                            pass
                        ref_today = today_date or date.today()
                        rotate_date = (ref_today + timedelta(days=rotate_days)).isoformat()
                        cols.append("rotate_after_date = ?")
                        vals.append(str(updates.get("rotate_after_date") or rotate_date)[:10])
                    elif new_status == "archived":
                        cols.append("archived_at = ?")
                        vals.append(now)
                    elif new_status == "active" and cur["status"] != "active":
                        ref_today = today_date or date.today()
                        cols.append("start_date = ?")
                        vals.append(str(updates.get("start_date") or ref_today.isoformat())[:10])
                        cols.append("rotated_count = ?")
                        vals.append(int(cur.get("rotated_count") or 0) + 1)

            if not cols:
                return cur
            cols.append("updated_at = ?")
            vals.append(now)
            vals.extend([experiment_id, user_id])
            conn.execute(f"UPDATE experiments SET {', '.join(cols)} WHERE id = ? AND user_id = ?", vals)
            row = conn.execute(
                "SELECT * FROM experiments WHERE id = ? AND user_id = ?",
                (experiment_id, user_id),
            ).fetchone()
            return dict(row) if row else None

    def extend_experiment(
        self,
        user_id: str,
        experiment_id: str,
        *,
        days: int = 7,
        today_date: date | None = None,
    ) -> dict[str, Any] | None:
        with self.transaction() as conn:
            cur = self.get_experiment(user_id, experiment_id)
            if not cur:
                return None
            if str(cur.get("status") or "") != "active":
                raise ValueError("Only active experiments can be extended.")
            add_days = max(1, min(30, int(days)))
            ref_today = today_date or date.today()
            try:
                start_d = date.fromisoformat(str(cur.get("start_date") or ref_today.isoformat())[:10])
            except ValueError:
                start_d = ref_today
            elapsed_days = max(1, (ref_today - start_d).days + 1)
            cur_target = int(cur.get("target_days") or 7)
            base_days = max(cur_target, elapsed_days)
            if base_days >= 90:
                raise ValueError("Experiment is already at the 90-day maximum duration.")
            new_target = min(90, base_days + add_days)
            now = utc_now_iso()
            conn.execute(
                "UPDATE experiments SET target_days = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (new_target, now, experiment_id, user_id),
            )
            row = conn.execute(
                "SELECT * FROM experiments WHERE id = ? AND user_id = ?",
                (experiment_id, user_id),
            ).fetchone()
            return dict(row) if row else None

    def delete_experiment(self, user_id: str, experiment_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM experiments WHERE id = ? AND user_id = ?",
                (experiment_id, user_id),
            )
            return cur.rowcount > 0

    def restore_experiment_snapshot(
        self,
        user_id: str,
        experiment_id: str,
        previous: dict[str, Any],
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE experiments
                SET title = ?, rule_text = ?, why_it_helps = ?, goal = ?, lift = ?,
                    status = ?, start_date = ?, target_days = ?,
                    verdict_helped = ?, verdict_effort = ?, verdict_note = ?,
                    rotated_count = ?, rotate_after_date = ?,
                    graduated_at = ?, shelved_at = ?, archived_at = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    str(previous.get("title") or ""),
                    str(previous.get("rule_text") or ""),
                    str(previous.get("why_it_helps") or ""),
                    str(previous.get("goal") or "custom"),
                    str(previous.get("lift") or "low"),
                    str(previous.get("status") or "active"),
                    str(previous.get("start_date") or ""),
                    int(previous.get("target_days") or 7),
                    str(previous.get("verdict_helped") or ""),
                    str(previous.get("verdict_effort") or ""),
                    str(previous.get("verdict_note") or ""),
                    int(previous.get("rotated_count") or 0),
                    str(previous.get("rotate_after_date") or ""),
                    str(previous.get("graduated_at") or ""),
                    str(previous.get("shelved_at") or ""),
                    str(previous.get("archived_at") or ""),
                    str(previous.get("updated_at") or utc_now_iso()),
                    experiment_id,
                    user_id,
                ),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM experiments WHERE id = ? AND user_id = ?",
                (experiment_id, user_id),
            ).fetchone()
            return dict(row) if row else None

    def upsert_experiment_checkin(
        self,
        user_id: str,
        experiment_id: str,
        local_date: str,
        status: str = "done",
        note: str = "",
        helpful: str = "",
        logged_time: str = "",
    ) -> dict[str, Any] | None:
        st = status.strip().lower()
        if st not in VALID_CHECKIN_STATUS:
            st = "done"
        hlp = str(helpful or "").strip().lower()
        if hlp not in VALID_HELPFUL_RATINGS:
            hlp = ""
        if st == "skipped":
            hlp = ""
        ltime = _clean_logged_time(logged_time) if st != "skipped" else ""
        day = str(local_date)[:10]
        now = utc_now_iso()
        with self._connect() as conn:
            owner = conn.execute(
                "SELECT 1 FROM experiments WHERE id = ? AND user_id = ?",
                (experiment_id, user_id),
            ).fetchone()
            if not owner:
                return None
            cid = new_id("chk")
            conn.execute(
                """
                INSERT INTO experiment_checkins (
                    id, user_id, experiment_id, local_date, status, helpful, logged_time, note, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(experiment_id, local_date) DO UPDATE SET
                    status = excluded.status,
                    helpful = excluded.helpful,
                    logged_time = excluded.logged_time,
                    note = excluded.note
                """,
                (cid, user_id, experiment_id, day, st, hlp, ltime, str(note or "").strip()[:300], now),
            )
            row = conn.execute(
                "SELECT * FROM experiment_checkins WHERE experiment_id = ? AND local_date = ?",
                (experiment_id, day),
            ).fetchone()
            return dict(row) if row else None

    def delete_experiment_checkin(self, user_id: str, experiment_id: str, local_date: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM experiment_checkins WHERE user_id = ? AND experiment_id = ? AND local_date = ?",
                (user_id, experiment_id, str(local_date)[:10]),
            )
            return cur.rowcount > 0

    def list_experiment_checkins(
        self, user_id: str, *, experiment_id: str = "", since_date: str = ""
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            clauses = ["user_id = ?"]
            params: list[Any] = [user_id]
            if experiment_id:
                clauses.append("experiment_id = ?")
                params.append(experiment_id)
            if since_date:
                clauses.append("local_date >= ?")
                params.append(since_date[:10])
            rows = conn.execute(
                f"SELECT * FROM experiment_checkins WHERE {' AND '.join(clauses)} ORDER BY local_date DESC",
                params,
            ).fetchall()
            return [dict(r) for r in rows]
