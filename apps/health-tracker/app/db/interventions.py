"""Interventions, check-ins, and saved protocols persistence."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.db.schema import (
    VALID_INTERVENTION_STATUSES,
    BaseDatabase,
    _clean_tags,
    _json_dumps,
    _row_to_protocol,
    infer_outcome_lag_days,
    new_id,
    utc_now,
)


class InterventionsMixin(BaseDatabase):
    # ── Interventions & Playbook ──────────────────────────────────────────────

    def create_intervention(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        iid = data.get("id") or new_id("int")
        start_dt = str(data.get("start_date") or date.today().isoformat())[:10]
        raw_status = str(data.get("status") or "testing").strip().lower()
        status = raw_status if raw_status in VALID_INTERVENTION_STATUSES else "testing"
        planned_end = str(data.get("planned_end_date") or "")[:10]
        if not planned_end and status in {"testing", "idea"}:
            dur = max(3, min(180, int(data.get("duration_days") or 14)))
            try:
                planned_end = (date.fromisoformat(start_dt) + timedelta(days=dur)).isoformat()
            except ValueError:
                planned_end = ""
        graduated_at = str(data.get("graduated_at") or (now if status == "playbook" else ""))
        archived_at = str(data.get("archived_at") or (now if status == "archived" else ""))
        title = str(data.get("title") or "").strip()[:140]
        rule_text = str(data.get("rule_text") or data.get("title") or "").strip()[:240]
        hypothesis = str(data.get("hypothesis") or "")[:600]
        target_metric = str(data.get("target_metric") or "sleep_hours")
        auto_detect_rule = str(data.get("auto_detect_rule") or "")
        raw_lag = data.get("outcome_lag_days")
        if raw_lag is None or raw_lag == "":
            outcome_lag_days = infer_outcome_lag_days(
                target_metric=target_metric,
                auto_detect_rule=auto_detect_rule,
                title=title,
                rule_text=rule_text,
                hypothesis=hypothesis,
            )
        else:
            outcome_lag_days = max(0, min(3, int(raw_lag)))
        regimen_id_raw = str(data.get("regimen_id") or "").strip()
        regimen_id = regimen_id_raw if regimen_id_raw else None
        target_biomarker = str(data.get("target_biomarker") or "").strip()[:120]
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO interventions (
                    id, user_id, title, rule_text, hypothesis, status,
                    target_metric, target_direction, auto_detect_rule, outcome_lag_days,
                    start_date, planned_end_date, graduated_at, archived_at,
                    baseline_days, proven_effect_summary, outcome_notes,
                    regimen_id, target_biomarker, is_sample, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    iid,
                    user_id,
                    title,
                    rule_text,
                    hypothesis,
                    status,
                    target_metric,
                    str(data.get("target_direction") or "higher"),
                    auto_detect_rule,
                    outcome_lag_days,
                    start_dt,
                    planned_end,
                    graduated_at,
                    archived_at,
                    max(5, min(60, int(data.get("baseline_days") or 14))),
                    str(data.get("proven_effect_summary") or "")[:300],
                    str(data.get("outcome_notes") or "")[:1200],
                    regimen_id,
                    target_biomarker,
                    1 if data.get("is_sample") else 0,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM interventions WHERE id = ? AND user_id = ?", (iid, user_id)
            ).fetchone()
            return dict(row)

    def list_interventions(self, user_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM interventions WHERE user_id = ?
                ORDER BY
                  CASE status
                    WHEN 'playbook' THEN 0
                    WHEN 'testing' THEN 1
                    WHEN 'idea' THEN 2
                    WHEN 'paused' THEN 3
                    ELSE 4
                  END,
                  updated_at DESC
                """,
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_intervention(self, user_id: str, intervention_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM interventions WHERE id = ? AND user_id = ?", (intervention_id, user_id)
            ).fetchone()
            return dict(row) if row else None

    def update_intervention(
        self,
        user_id: str,
        intervention_id: str,
        updates: dict[str, Any],
        *,
        today_date: date | None = None,
    ) -> dict[str, Any] | None:
        allowed = {
            "title",
            "rule_text",
            "hypothesis",
            "status",
            "target_metric",
            "target_direction",
            "auto_detect_rule",
            "outcome_lag_days",
            "start_date",
            "planned_end_date",
            "graduated_at",
            "archived_at",
            "baseline_days",
            "proven_effect_summary",
            "outcome_notes",
            "regimen_id",
            "target_biomarker",
        }
        now = utc_now()
        data = dict(updates)
        if "status" in data:
            norm_status = str(data["status"] or "").strip().lower()
            if norm_status in VALID_INTERVENTION_STATUSES:
                data["status"] = norm_status
            else:
                data.pop("status", None)
        if "outcome_lag_days" in data and data["outcome_lag_days"] is not None:
            data["outcome_lag_days"] = max(0, min(3, int(data["outcome_lag_days"])))
        if "baseline_days" in data and data["baseline_days"] is not None:
            data["baseline_days"] = max(5, min(60, int(data["baseline_days"])))
        if "regimen_id" in data:
            raw_rid = str(data["regimen_id"] or "").strip()
            data["regimen_id"] = raw_rid if raw_rid else None
        if "target_biomarker" in data:
            data["target_biomarker"] = str(data["target_biomarker"] or "").strip()[:120]
        if data.get("status") == "playbook" and "graduated_at" not in data:
            data["graduated_at"] = now
        if data.get("status") == "archived" and "archived_at" not in data:
            data["archived_at"] = now
        with self.connect() as conn:
            if data.get("status") == "testing":
                existing = conn.execute(
                    "SELECT status, start_date, planned_end_date FROM interventions WHERE id = ? AND user_id = ?",
                    (intervention_id, user_id),
                ).fetchone()
                if existing and existing["status"] == "idea":
                    planned_days = 14
                    if existing["start_date"] and existing["planned_end_date"]:
                        try:
                            diff = (
                                date.fromisoformat(str(existing["planned_end_date"])[:10])
                                - date.fromisoformat(str(existing["start_date"])[:10])
                            ).days
                            if 3 <= diff <= 180:
                                planned_days = diff
                        except ValueError:
                            planned_days = 14
                    ref_today = today_date or date.today()
                    if not str(data.get("start_date") or "").strip():
                        data["start_date"] = ref_today.isoformat()
                    if not str(data.get("planned_end_date") or "").strip():
                        try:
                            data["planned_end_date"] = (
                                date.fromisoformat(str(data["start_date"])[:10]) + timedelta(days=planned_days)
                            ).isoformat()
                        except ValueError:
                            data["planned_end_date"] = (ref_today + timedelta(days=planned_days)).isoformat()
            cols: list[str] = []
            vals: list[Any] = []
            for k, v in data.items():
                if k not in allowed:
                    continue
                cols.append(f"{k} = ?")
                vals.append(v)
            if not cols:
                row = conn.execute(
                    "SELECT * FROM interventions WHERE id = ? AND user_id = ?", (intervention_id, user_id)
                ).fetchone()
                return dict(row) if row else None
            cols.append("updated_at = ?")
            vals.append(now)
            vals.extend([intervention_id, user_id])
            cur = conn.execute(
                f"UPDATE interventions SET {', '.join(cols)} WHERE id = ? AND user_id = ?", vals
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM interventions WHERE id = ? AND user_id = ?", (intervention_id, user_id)
            ).fetchone()
            return dict(row) if row else None

    def delete_intervention(self, user_id: str, intervention_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM interventions WHERE id = ? AND user_id = ?", (intervention_id, user_id)
            )
            return cur.rowcount > 0

    def upsert_intervention_checkin(
        self,
        user_id: str,
        intervention_id: str,
        *,
        local_date: str,
        status: str = "done",
        source: str = "manual",
        notes: str = "",
        is_sample: bool = False,
    ) -> dict[str, Any]:
        now = utc_now()
        cid = new_id("ichk")
        with self.connect() as conn:
            owner = conn.execute(
                "SELECT 1 FROM interventions WHERE id = ? AND user_id = ?", (intervention_id, user_id)
            ).fetchone()
            if not owner:
                raise KeyError("Intervention not found.")
            conn.execute(
                """
                INSERT INTO intervention_checkins (
                    id, user_id, intervention_id, local_date, status, source, notes, is_sample, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(intervention_id, local_date) DO UPDATE SET
                    status = excluded.status,
                    source = excluded.source,
                    notes = excluded.notes,
                    is_sample = excluded.is_sample
                """,
                (
                    cid,
                    user_id,
                    intervention_id,
                    local_date[:10],
                    status,
                    source,
                    notes[:400],
                    1 if is_sample else 0,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM intervention_checkins WHERE intervention_id = ? AND local_date = ?",
                (intervention_id, local_date[:10]),
            ).fetchone()
            return dict(row)

    def get_intervention_checkin(
        self, user_id: str, intervention_id: str, local_date: str
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM intervention_checkins WHERE user_id = ? AND intervention_id = ? AND local_date = ?",
                (user_id, intervention_id, local_date[:10]),
            ).fetchone()
            return dict(row) if row else None

    def delete_intervention_checkin(self, user_id: str, intervention_id: str, local_date: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM intervention_checkins WHERE user_id = ? AND intervention_id = ? AND local_date = ?",
                (user_id, intervention_id, local_date[:10]),
            )
            return cur.rowcount > 0

    def list_intervention_checkins(
        self,
        user_id: str,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if start_date:
            clauses.append("local_date >= ?")
            params.append(start_date)
        if end_date:
            clauses.append("local_date <= ?")
            params.append(end_date)
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM intervention_checkins WHERE {' AND '.join(clauses)} ORDER BY local_date DESC",
                params,
            ).fetchall()
            return [dict(r) for r in rows]

    # ── Saved Protocols & Reference Guides ────────────────────────────────────

    def create_protocol(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        pid = data.get("id") or new_id("pro")
        tags = _clean_tags(data.get("tags"))
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO protocols (
                    id, user_id, title, when_to_use, body_md, tags_json, source, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    user_id,
                    str(data.get("title") or "Saved Protocol").strip()[:160],
                    str(data.get("when_to_use") or "").strip()[:240],
                    str(data.get("body_md") or "").strip()[:20000],
                    _json_dumps(tags),
                    str(data.get("source") or "manual").strip()[:40],
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM protocols WHERE id = ? AND user_id = ?", (pid, user_id)).fetchone()
            return _row_to_protocol(row)

    def list_protocols(self, user_id: str, limit: int = 200) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM protocols WHERE user_id = ? ORDER BY updated_at DESC, created_at DESC LIMIT ?",
                (user_id, max(1, min(limit, 500))),
            ).fetchall()
            return [_row_to_protocol(r) for r in rows]

    def get_protocol(self, user_id: str, protocol_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM protocols WHERE id = ? AND user_id = ?", (protocol_id, user_id)
            ).fetchone()
            return _row_to_protocol(row) if row else None

    def update_protocol(
        self, user_id: str, protocol_id: str, updates: dict[str, Any]
    ) -> dict[str, Any] | None:
        allowed = {"title", "when_to_use", "body_md", "tags"}
        cols: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed:
                continue
            if k == "tags":
                cols.append("tags_json = ?")
                vals.append(_json_dumps(_clean_tags(v)))
            elif k == "title":
                cols.append("title = ?")
                vals.append(str(v or "").strip()[:160])
            elif k == "when_to_use":
                cols.append("when_to_use = ?")
                vals.append(str(v or "").strip()[:240])
            elif k == "body_md":
                cols.append("body_md = ?")
                vals.append(str(v or "").strip()[:20000])
        if not cols:
            return self.get_protocol(user_id, protocol_id)
        cols.append("updated_at = ?")
        vals.append(utc_now())
        vals.extend([protocol_id, user_id])
        with self.connect() as conn:
            cur = conn.execute(f"UPDATE protocols SET {', '.join(cols)} WHERE id = ? AND user_id = ?", vals)
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM protocols WHERE id = ? AND user_id = ?", (protocol_id, user_id)
            ).fetchone()
            return _row_to_protocol(row) if row else None

    def delete_protocol(self, user_id: str, protocol_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM protocols WHERE id = ? AND user_id = ?", (protocol_id, user_id))
            return cur.rowcount > 0
