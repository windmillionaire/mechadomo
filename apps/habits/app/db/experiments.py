from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, timedelta
from typing import Any

from app.db.base import FocusDBBase
from app.db.schema import (
    VALID_CADENCES,
    VALID_CHECKIN_STATUS,
    VALID_EFFORT,
    VALID_EXP_STATUS,
    VALID_GOALS,
    VALID_HELPED,
    VALID_HELPFUL_RATINGS,
    VALID_SESSION_EXPOSURES,
    _loads_json,
    new_id,
    slugify_tag,
    utc_now_iso,
)
from app.presets import normalize_metric, normalize_variable_config, slugify_metric_key

_TIME_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def _clean_logged_time(raw: Any) -> str:
    val = str(raw or "").strip()[:5]
    return val if _TIME_HHMM_RE.match(val) else ""


def _clean_cadence(raw_cadence: Any, raw_kind: Any = "") -> str:
    val = str(raw_cadence or "").strip().lower()
    if val in VALID_CADENCES:
        return val
    # Legacy callers passing kind="tactic" map cleanly to per-session Variable -> Outcome trials
    if str(raw_kind or "").strip().lower() == "tactic":
        return "session"
    return "daily"


def _row_to_experiment(row: sqlite3.Row) -> dict[str, Any]:
    out = dict(row)
    raw_kind = str(out.get("kind") or "lever").strip().lower()
    cadence = _clean_cadence(out.get("cadence"), raw_kind)
    track_time = bool(out.get("track_time"))
    raw_var = _loads_json(out.get("variable_config_json"), {})
    var_cfg = normalize_variable_config(
        raw_var,
        title=str(out.get("title") or ""),
        track_time=track_time,
        cadence=cadence,
    )
    raw_out = _loads_json(out.get("outcome_config_json"), {})
    out_cfg = normalize_metric(raw_out) if isinstance(raw_out, dict) and raw_out else None
    out["kind"] = "lever"
    out["cadence"] = cadence
    out["track_time"] = track_time or var_cfg.get("type") in {"timed", "health_time"}
    out["variable_config"] = var_cfg
    out["outcome_config"] = out_cfg
    out["waiting_on_experiment_id"] = str(out.get("waiting_on_experiment_id") or "")
    out["parent_experiment_id"] = str(out.get("parent_experiment_id") or "")
    out["evidence_summary"] = str(out.get("evidence_summary") or "")
    return out


def _row_to_session(row: sqlite3.Row) -> dict[str, Any]:
    out = dict(row)
    out["outcome_num"] = float(out["outcome_num"])
    if out.get("variable_num") is not None:
        out["variable_num"] = float(out["variable_num"])
    return out


class ExperimentsMixin(FocusDBBase):
    """Custom Lab deck ideas, Variable -> Outcome experiments, daily check-ins, and per-session logs."""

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
        kind = "lever"
        cadence = _clean_cadence(data.get("cadence"), data.get("kind"))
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
                        kind = ?, cadence = ?, target_metric = ?, track_time = ?, target_days = ?, archived = 0
                    WHERE id = ?
                    """,
                    (
                        title,
                        rule_text,
                        why,
                        goal,
                        effort,
                        kind,
                        cadence,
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
                    goal, effort, kind, cadence, target_metric, track_time,
                    target_days, source, archived, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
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
                    cadence,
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

        cadence = _clean_cadence(data.get("cadence"), data.get("kind"))
        track_time_flag = bool(data.get("track_time"))
        raw_var = data.get("variable_config") or data.get("variable")
        var_cfg = normalize_variable_config(
            raw_var,
            title=title,
            track_time=track_time_flag,
            cadence=cadence,
        )
        track_time = 1 if (track_time_flag or var_cfg.get("type") in {"timed", "health_time"}) else 0

        raw_outcome = data.get("outcome_config") or data.get("outcome") or data.get("metric")
        norm_outcome = normalize_metric(raw_outcome) if isinstance(raw_outcome, dict) and raw_outcome else None
        target_metric = slugify_metric_key(
            str(data.get("target_metric") or (norm_outcome["key"] if norm_outcome else "") or "")
        )
        outcome_json = json.dumps(norm_outcome) if norm_outcome else "{}"

        waiting_on = str(data.get("waiting_on_experiment_id") or "").strip()[:64]
        parent_id = str(data.get("parent_experiment_id") or "").strip()[:64]
        evidence_summary = str(data.get("evidence_summary") or "").strip()[:240]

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
                    goal, lift, kind, cadence, variable_config_json, outcome_config_json,
                    target_metric, track_time, waiting_on_experiment_id, parent_experiment_id,
                    evidence_summary, status, start_date, target_days,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'lever', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    cadence,
                    json.dumps(var_cfg),
                    outcome_json,
                    target_metric,
                    track_time,
                    waiting_on,
                    parent_id,
                    evidence_summary,
                    status,
                    start_date,
                    target_days,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM experiments WHERE id = ?", (eid,)).fetchone()
            assert row is not None
            return _row_to_experiment(row)

    def list_experiments(self, user_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM experiments WHERE user_id = ?
                ORDER BY
                    CASE status
                        WHEN 'active' THEN 0
                        WHEN 'queued' THEN 1
                        WHEN 'playbook' THEN 2
                        WHEN 'shelved' THEN 3
                        ELSE 4
                    END,
                    updated_at DESC
                """,
                (user_id,),
            ).fetchall()
            return [_row_to_experiment(r) for r in rows]

    def get_experiment(self, user_id: str, experiment_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM experiments WHERE id = ? AND user_id = ?",
                (experiment_id, user_id),
            ).fetchone()
            return _row_to_experiment(row) if row else None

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

            next_title = str(updates.get("title") or cur["title"]).strip()[:140]
            if "title" in updates and str(updates["title"]).strip():
                cols.append("title = ?")
                vals.append(next_title)
            if "rule_text" in updates and str(updates["rule_text"]).strip():
                cols.append("rule_text = ?")
                vals.append(str(updates["rule_text"]).strip()[:320])
            if "why_it_helps" in updates:
                cols.append("why_it_helps = ?")
                vals.append(str(updates["why_it_helps"] or "").strip()[:360])
            if "goal" in updates and str(updates["goal"]).strip().lower() in VALID_GOALS:
                cols.append("goal = ?")
                vals.append(str(updates["goal"]).strip().lower())

            next_cadence = cur.get("cadence", "daily")
            if "cadence" in updates or "kind" in updates:
                next_cadence = _clean_cadence(
                    updates.get("cadence", cur.get("cadence")),
                    updates.get("kind"),
                )
                cols.append("cadence = ?")
                vals.append(next_cadence)
                cols.append("kind = 'lever'")

            next_track_time = bool(updates["track_time"]) if "track_time" in updates else bool(cur.get("track_time"))
            if "variable_config" in updates or "variable" in updates or "cadence" in updates or "track_time" in updates:
                raw_var = (
                    updates.get("variable_config")
                    if "variable_config" in updates
                    else updates.get("variable", cur.get("variable_config"))
                )
                norm_var = normalize_variable_config(
                    raw_var,
                    title=next_title,
                    track_time=next_track_time,
                    cadence=next_cadence,
                )
                cols.append("variable_config_json = ?")
                vals.append(json.dumps(norm_var))
                next_track_time = next_track_time or norm_var.get("type") in {"timed", "health_time"}
                cols.append("track_time = ?")
                vals.append(1 if next_track_time else 0)

            if "outcome_config" in updates or "outcome" in updates:
                raw_out = updates.get("outcome_config") if "outcome_config" in updates else updates.get("outcome")
                norm_out = normalize_metric(raw_out) if isinstance(raw_out, dict) and raw_out else None
                cols.append("outcome_config_json = ?")
                vals.append(json.dumps(norm_out) if norm_out else "{}")
                if norm_out and "target_metric" not in updates:
                    cols.append("target_metric = ?")
                    vals.append(norm_out["key"])

            if "target_metric" in updates:
                cols.append("target_metric = ?")
                vals.append(slugify_metric_key(str(updates["target_metric"] or "")))

            if "waiting_on_experiment_id" in updates:
                cols.append("waiting_on_experiment_id = ?")
                vals.append(str(updates.get("waiting_on_experiment_id") or "").strip()[:64])
            if "parent_experiment_id" in updates:
                cols.append("parent_experiment_id = ?")
                vals.append(str(updates.get("parent_experiment_id") or "").strip()[:64])
            if "evidence_summary" in updates:
                cols.append("evidence_summary = ?")
                vals.append(str(updates.get("evidence_summary") or "").strip()[:240])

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
                        cols.append("waiting_on_experiment_id = ''")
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
                        cols.append("waiting_on_experiment_id = ''")
                    elif new_status == "active" and cur["status"] != "active":
                        ref_today = today_date or date.today()
                        cols.append("start_date = ?")
                        vals.append(str(updates.get("start_date") or ref_today.isoformat())[:10])
                        cols.append("waiting_on_experiment_id = ''")
                        if cur["status"] != "queued":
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
            return _row_to_experiment(row) if row else None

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
            return _row_to_experiment(row) if row else None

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
                    cadence = ?, variable_config_json = ?, outcome_config_json = ?,
                    target_metric = ?, track_time = ?, waiting_on_experiment_id = ?,
                    parent_experiment_id = ?, evidence_summary = ?,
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
                    str(previous.get("cadence") or "daily"),
                    str(previous.get("variable_config_json") or "{}"),
                    str(previous.get("outcome_config_json") or "{}"),
                    str(previous.get("target_metric") or ""),
                    1 if previous.get("track_time") else 0,
                    str(previous.get("waiting_on_experiment_id") or ""),
                    str(previous.get("parent_experiment_id") or ""),
                    str(previous.get("evidence_summary") or ""),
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
            return _row_to_experiment(row) if row else None

    def upsert_experiment_checkin(
        self,
        user_id: str,
        experiment_id: str,
        local_date: str,
        status: str = "done",
        note: str = "",
        helpful: str = "",
        logged_time: str = "",
        variable_num: float | None = None,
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
        vnum = None if (st == "skipped" or variable_num is None) else float(variable_num)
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
                    id, user_id, experiment_id, local_date, status, helpful, logged_time, variable_num, note, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(experiment_id, local_date) DO UPDATE SET
                    status = excluded.status,
                    helpful = excluded.helpful,
                    logged_time = excluded.logged_time,
                    variable_num = excluded.variable_num,
                    note = excluded.note
                """,
                (cid, user_id, experiment_id, day, st, hlp, ltime, vnum, str(note or "").strip()[:300], now),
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

    # ── Per-Session (multiple×/day) Experiment Logs ──────────────────────────

    def create_experiment_session(
        self,
        user_id: str,
        experiment_id: str,
        *,
        local_date: str,
        exposure: str = "with",
        outcome_num: float,
        variable_num: float | None = None,
        occurred_at: str = "",
        time_label: str = "",
        note: str = "",
    ) -> dict[str, Any] | None:
        exp_val = str(exposure or "with").strip().lower()
        if exp_val not in VALID_SESSION_EXPOSURES:
            exp_val = "with"
        day = str(local_date or date.today().isoformat())[:10]
        now = utc_now_iso()
        occ = str(occurred_at or now)[:40]
        tlbl = _clean_logged_time(time_label) or (occ[11:16] if len(occ) >= 16 and occ[10] == "T" else "")
        vnum = None if variable_num is None else float(variable_num)
        onum = float(outcome_num)
        clean_note = str(note or "").strip()[:300]

        with self._connect() as conn:
            owner = conn.execute(
                "SELECT 1 FROM experiments WHERE id = ? AND user_id = ?",
                (experiment_id, user_id),
            ).fetchone()
            if not owner:
                return None
            sid = new_id("ses")
            conn.execute(
                """
                INSERT INTO experiment_sessions (
                    id, user_id, experiment_id, local_date, occurred_at, time_label,
                    exposure, variable_num, outcome_num, note, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (sid, user_id, experiment_id, day, occ, tlbl, exp_val, vnum, onum, clean_note, now),
            )
            row = conn.execute("SELECT * FROM experiment_sessions WHERE id = ?", (sid,)).fetchone()
            assert row is not None
            return _row_to_session(row)

    def list_experiment_sessions(
        self,
        user_id: str,
        *,
        experiment_id: str = "",
        since_date: str = "",
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if experiment_id:
            clauses.append("experiment_id = ?")
            params.append(experiment_id)
        if since_date:
            clauses.append("local_date >= ?")
            params.append(since_date[:10])
        params.append(max(1, min(10000, int(limit))))
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM experiment_sessions
                WHERE {' AND '.join(clauses)}
                ORDER BY local_date DESC, occurred_at DESC, created_at DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
            return [_row_to_session(r) for r in rows]

    def update_experiment_session(
        self,
        user_id: str,
        experiment_id: str,
        session_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any] | None:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM experiment_sessions WHERE id = ? AND experiment_id = ? AND user_id = ?",
                (session_id, experiment_id, user_id),
            ).fetchone()
            if not row:
                return None
            cur = _row_to_session(row)
            cols: list[str] = []
            vals: list[Any] = []

            if "exposure" in updates and updates["exposure"] is not None:
                exp_val = str(updates["exposure"]).strip().lower()
                if exp_val in VALID_SESSION_EXPOSURES:
                    cols.append("exposure = ?")
                    vals.append(exp_val)
            if "outcome_num" in updates and updates["outcome_num"] is not None:
                cols.append("outcome_num = ?")
                vals.append(float(updates["outcome_num"]))
            if "variable_num" in updates:
                vraw = updates["variable_num"]
                cols.append("variable_num = ?")
                vals.append(None if vraw is None else float(vraw))
            if "local_date" in updates and str(updates["local_date"] or "").strip():
                cols.append("local_date = ?")
                vals.append(str(updates["local_date"]).strip()[:10])
            if "time_label" in updates and updates["time_label"] is not None:
                tlbl = _clean_logged_time(updates["time_label"])
                cols.append("time_label = ?")
                vals.append(tlbl)
            if "note" in updates and updates["note"] is not None:
                cols.append("note = ?")
                vals.append(str(updates["note"]).strip()[:300])

            if not cols:
                return cur

            vals.extend([session_id, experiment_id, user_id])
            conn.execute(
                f"UPDATE experiment_sessions SET {', '.join(cols)} WHERE id = ? AND experiment_id = ? AND user_id = ?",
                vals,
            )
            updated = conn.execute(
                "SELECT * FROM experiment_sessions WHERE id = ? AND experiment_id = ? AND user_id = ?",
                (session_id, experiment_id, user_id),
            ).fetchone()
            return _row_to_session(updated) if updated else None

    def delete_experiment_session(self, user_id: str, session_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM experiment_sessions WHERE id = ? AND user_id = ?",
                (session_id, user_id),
            )
            return cur.rowcount > 0
