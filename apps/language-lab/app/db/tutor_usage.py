"""AI Tutor threads, messages, proposals, and API usage persistence mixin."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from app.db.base import DatabaseBase
from app.db.schema import _json_loads
from toolbox_core.advisor_store import AdvisorStoreConfig, AdvisorStoreMixin


class TutorUsageMixin(AdvisorStoreMixin, DatabaseBase):
    """Tutor threads, chat messages, embedded proposal updates, and monthly usage accounting."""

    ADVISOR_STORE_CONFIG = AdvisorStoreConfig(
        owner_col="user_id",
        threads_table="advisor_threads",
        messages_table="advisor_messages",
        proposals_mode="inline_json",
        proposals_table=None,
        proposals_col="proposals_json",
        usage_table="usage_logs",
        conversation_id_col="conversation_id",
        steps_col="steps_json",
        model_col="model",
        message_has_owner_col=True,
        message_extra_cols=("duration_seconds",),
        default_thread_title="Language Tutor",
        thread_extra_cols=("profile_id",),
        usage_usd_col="estimated_usd",
        usage_has_workflow_col=True,
        usage_has_auth_mode_col=True,
        usage_has_cached_tokens_col=True,
        usage_has_total_tokens_col=False,
        usage_has_month_key_col=True,
    )

    # ── AI Tutor Threads & Messages ──

    def list_threads(
        self,
        owner: str,
        profile_id: str = "",
        *,
        limit: int = 40,
        filters: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        eff_profile = str(profile_id or (filters.get("profile_id") if filters else "") or "").strip()
        if eff_profile:
            norm_owner = self._norm_owner(owner)
            with self.connect() as conn:
                rows = conn.execute(
                    """SELECT * FROM advisor_threads
                       WHERE user_id = ? AND (profile_id = ? OR profile_id = '')
                       ORDER BY updated_at DESC, rowid DESC LIMIT ?""",
                    (norm_owner, eff_profile, max(1, int(limit))),
                ).fetchall()
            return [self._hydrate_thread_row(r) for r in rows]
        return super().list_threads(owner, limit=limit, filters=filters)

    def create_thread(
        self,
        owner: str,
        profile_id: str = "",
        title: str | None = None,
        *,
        thread_id: str | None = None,
        conversation_id: str = "",
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        merged_extra = dict(extra or {})
        if profile_id and "profile_id" not in merged_extra:
            merged_extra["profile_id"] = profile_id
        merged_extra.setdefault("profile_id", "")
        return super().create_thread(
            owner,
            title=title[:100] if title is not None else None,
            thread_id=thread_id,
            conversation_id=conversation_id,
            extra=merged_extra,
        )

    def add_message(
        self,
        user_id: str,
        thread_id: str,
        *,
        role: str,
        content: str,
        proposals: list[dict[str, Any]] | None = None,
        steps: list[dict[str, Any]] | None = None,
        model: str = "",
        duration_seconds: float = 0.0,
    ) -> dict[str, Any]:
        return self.append_message(
            user_id,
            thread_id,
            role=role,
            content=content,
            proposals=proposals,
            steps=steps,
            model=model,
            extra={"duration_seconds": round(float(duration_seconds or 0.0), 2)},
            auto_title=False,
        )

    def update_message_proposals(self, user_id: str, message_id: str, proposals: list[dict[str, Any]]) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE advisor_messages SET proposals_json = ? WHERE user_id = ? AND id = ?",
                (json.dumps(proposals, ensure_ascii=False), user_id, message_id),
            )

    def find_proposal(
        self,
        user_id: str,
        proposal_id: str,
        *,
        message_id: str = "",
    ) -> tuple[str, list[dict[str, Any]], int] | None:
        pid = (proposal_id or "").strip()
        if not pid:
            return None
        with self.connect() as conn:
            if message_id:
                rows = conn.execute(
                    "SELECT id, proposals_json FROM advisor_messages WHERE user_id = ? AND id = ?",
                    (user_id, message_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    """SELECT id, proposals_json FROM advisor_messages
                       WHERE user_id = ? AND proposals_json LIKE ?
                       ORDER BY created_at DESC LIMIT 20""",
                    (user_id, f"%{pid}%"),
                ).fetchall()
        for row in rows:
            proposals = _json_loads(row["proposals_json"], [])
            if not isinstance(proposals, list):
                continue
            for idx, item in enumerate(proposals):
                if isinstance(item, dict) and str(item.get("id") or "") == pid:
                    return str(row["id"]), proposals, idx
        return None

    def replace_proposal(
        self,
        user_id: str,
        proposal_id: str,
        updated: dict[str, Any],
        *,
        message_id: str = "",
    ) -> bool:
        if not message_id:
            return self.replace_advisor_proposal(user_id, proposal_id, updated)
        with self.transaction():
            found = self.find_proposal(user_id, proposal_id, message_id=message_id)
            if found is None:
                return False
            mid, proposals, idx = found
            proposals[idx] = updated
            self.update_message_proposals(user_id, mid, proposals)
            return True

    # ── Usage & Caps ──

    def log_usage(
        self,
        *,
        user_id: str,
        workflow: str,
        model: str,
        auth_mode: str = "api_key",
        input_tokens: int = 0,
        output_tokens: int = 0,
        cached_tokens: int = 0,
    ) -> None:
        self.record_usage(
            user_id,
            workflow=workflow,
            model=model,
            auth_mode=auth_mode,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
        )

    def get_monthly_usage(
        self,
        owner: str | None = None,
        *,
        month_key: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        from datetime import UTC, datetime

        target_owner = owner if owner is not None else user_id
        if target_owner is not None and str(target_owner).strip():
            out = super().get_monthly_usage(target_owner, month_key=month_key)
            mk = out["month"]
            with self.connect() as conn:
                by_wf = conn.execute(
                    """SELECT workflow, model, COUNT(*) AS calls,
                              SUM(input_tokens + output_tokens) AS total_tokens,
                              ROUND(SUM(estimated_usd), 4) AS estimated_usd
                       FROM usage_logs
                       WHERE month_key = ? AND user_id = ?
                       GROUP BY workflow, model
                       ORDER BY total_tokens DESC""",
                    (mk, self._norm_owner(target_owner)),
                ).fetchall()
            out["estimated_usd"] = round(float(out["cost_usd"]), 4)
            out["calls"] = int(out["events"])
            out["breakdown"] = [dict(r) for r in by_wf]
            return out

        mk = (month_key or datetime.now(UTC).strftime("%Y-%m")).strip()
        with self.connect() as conn:
            row = conn.execute(
                """SELECT COALESCE(SUM(l.input_tokens), 0) AS in_tok,
                          COALESCE(SUM(l.output_tokens), 0) AS out_tok,
                          COALESCE(SUM(l.cached_tokens), 0) AS cache_tok,
                          COALESCE(SUM(l.input_tokens + l.output_tokens), 0) AS tot_tok,
                          COALESCE(SUM(l.estimated_usd), 0.0) AS usd,
                          COUNT(*) AS cnt
                   FROM usage_logs l
                   LEFT JOIN users u ON u.id = l.user_id
                   WHERE l.month_key = ?
                     AND LOWER(COALESCE(u.email, '')) NOT LIKE '%+sample@%'
                     AND LOWER(COALESCE(u.email, '')) NOT LIKE '%-sample@%'""",
                (mk,),
            ).fetchone()
            by_wf = conn.execute(
                """SELECT l.workflow, l.model, COUNT(*) AS calls,
                          SUM(l.input_tokens + l.output_tokens) AS total_tokens,
                          ROUND(SUM(l.estimated_usd), 4) AS estimated_usd
                   FROM usage_logs l
                   LEFT JOIN users u ON u.id = l.user_id
                   WHERE l.month_key = ?
                     AND LOWER(COALESCE(u.email, '')) NOT LIKE '%+sample@%'
                     AND LOWER(COALESCE(u.email, '')) NOT LIKE '%-sample@%'
                   GROUP BY l.workflow, l.model
                   ORDER BY total_tokens DESC""",
                (mk,),
            ).fetchall()
        usd = round(float(row["usd"] or 0.0), 6) if row is not None else 0.0
        cnt = int(row["cnt"] or 0) if row is not None else 0
        return {
            "month": mk,
            "input_tokens": int(row["in_tok"] or 0) if row is not None else 0,
            "output_tokens": int(row["out_tok"] or 0) if row is not None else 0,
            "cached_tokens": int(row["cache_tok"] or 0) if row is not None else 0,
            "total_tokens": int(row["tot_tok"] or 0) if row is not None else 0,
            "cost_usd": usd,
            "total_usd": usd,
            "estimated_usd": round(usd, 4),
            "total_cost_usd": usd,
            "events": cnt,
            "calls": cnt,
            "breakdown": [dict(r) for r in by_wf],
        }

    def get_monthly_usage_by_user(self, month_key: str) -> list[dict[str, Any]]:
        mk = month_key.strip()
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    COALESCE(u.email, l.user_id) AS email,
                    COUNT(l.id) AS calls,
                    COALESCE(SUM(l.input_tokens + l.output_tokens), 0) AS total_tokens,
                    COALESCE(SUM(l.estimated_usd), 0.0) AS cost_usd
                FROM usage_logs l
                LEFT JOIN users u ON u.id = l.user_id
                WHERE l.month_key = ?
                  AND LOWER(COALESCE(u.email, l.user_id)) NOT LIKE '%+sample@%'
                  AND LOWER(COALESCE(u.email, l.user_id)) NOT LIKE '%-sample@%'
                GROUP BY COALESCE(u.email, l.user_id)
                ORDER BY total_tokens DESC, email ASC
                """,
                (mk,),
            ).fetchall()
        return [
            {
                "email": str(r["email"] or ""),
                "calls": int(r["calls"] or 0),
                "total_tokens": int(r["total_tokens"] or 0),
                "cost_usd": round(float(r["cost_usd"] or 0.0), 6),
            }
            for r in rows
        ]
