"""AI Advisor threads, messages, proposals, and usage DB mixin."""

from __future__ import annotations

import sqlite3
from typing import Any

from app.db.schema import BaseScheduleDB, new_id, utc_now_iso
from toolbox_core.advisor_store import AdvisorStoreConfig, AdvisorStoreMixin


class AdvisorMixin(AdvisorStoreMixin, BaseScheduleDB):
    ADVISOR_STORE_CONFIG = AdvisorStoreConfig(
        owner_col="user_id",
        threads_table="advisor_threads",
        messages_table="advisor_messages",
        proposals_mode="table",
        proposals_table="advisor_proposals",
        usage_table="usage_events",
        conversation_id_col="conversation_id",
        steps_col="steps_json",
        model_col="model",
        message_has_owner_col=True,
        proposal_action_col="action_type",
        proposal_has_undo_col=False,
        proposal_has_meta_col=False,
        proposal_has_applied_result_col=True,
        proposal_has_applied_at_col=False,
        proposal_has_updated_at_col=True,
        proposal_has_envelope_col=True,
        default_thread_title="New planning chat",
        usage_usd_col="estimated_usd",
        usage_has_workflow_col=True,
        usage_has_auth_mode_col=True,
        usage_has_cached_tokens_col=False,
        usage_has_total_tokens_col=True,
        usage_has_month_key_col=False,
    )

    def _hydrate_proposal_row(self, row: sqlite3.Row) -> dict[str, Any]:
        out = super()._hydrate_proposal_row(row)
        out.setdefault("applied_result", {})
        return out

    def get_thread(self, owner: str, thread_id: str) -> dict[str, Any] | None:
        thread = super().get_thread(owner, thread_id)
        if thread is None:
            return None
        thread["messages"] = self.list_messages(owner, thread_id)
        thread["proposals"] = self.list_proposals(owner, thread_id)
        return thread

    # ── Legacy route/test aliases ────────────────────────────────────────────

    def add_message(
        self,
        user_id: str,
        thread_id: str,
        *,
        role: str,
        content: str,
        steps: list[dict[str, Any]] | None = None,
        model: str = "",
    ) -> dict[str, Any]:
        return self.append_message(
            user_id,
            thread_id,
            role=role,
            content=content,
            steps=steps,
            model=model,
            auto_title=False,
        )

    def create_proposals(
        self,
        user_id: str,
        thread_id: str,
        message_id: str,
        proposals: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        now = utc_now_iso()
        norm_owner = self._norm_owner(user_id)
        saved: list[dict[str, Any]] = []
        with self.transaction() as conn:
            for item in proposals:
                if not isinstance(item, dict):
                    continue
                action = str(item.get("action") or item.get("action_type") or "").strip()
                if not action:
                    continue
                raw_pid = str(item.get("id") or "").strip()
                pid = (
                    raw_pid
                    if raw_pid
                    and not conn.execute(
                        "SELECT 1 FROM advisor_proposals WHERE id = ?",
                        (raw_pid,),
                    ).fetchone()
                    else new_id("prp")
                )
                prop_dict = {
                    **item,
                    "id": pid,
                    "action": action,
                    "title": str(item.get("title") or action or "Schedule update").strip()[:160],
                    "summary": str(item.get("summary") or "").strip()[:500],
                    "payload": item.get("payload") if isinstance(item.get("payload"), dict) else {},
                }
                saved.append(
                    self._insert_table_proposal(
                        conn,
                        norm_owner=norm_owner,
                        thread_id=thread_id,
                        message_id=message_id,
                        proposal=prop_dict,
                        now=now,
                    )
                )
        return saved

    def get_proposal(self, user_id: str, proposal_id: str) -> dict[str, Any] | None:
        found = self.find_advisor_proposal(user_id, proposal_id)
        return found[1] if found is not None else None

    def save_proposal_envelope(
        self,
        user_id: str,
        proposal_id: str,
        envelope: dict[str, Any],
        applied_result: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        with self.transaction():
            found = self.find_advisor_proposal(user_id, proposal_id)
            if found is None:
                return None
            existing = found[1]
            clean_env = dict(existing)
            clean_env.update(envelope)
            clean_env["id"] = proposal_id
            eff_result = applied_result if applied_result is not None else existing.get("applied_result")
            self.replace_advisor_proposal(
                user_id,
                proposal_id,
                clean_env,
                applied_result=eff_result if isinstance(eff_result, dict) else None,
            )
            return self.get_proposal(user_id, proposal_id)

    def mark_proposal(
        self,
        user_id: str,
        proposal_id: str,
        status: str,
        result: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        with self.transaction():
            found = self.find_advisor_proposal(user_id, proposal_id)
            if found is None:
                return None
            existing = dict(found[1])
            existing["status"] = status
            self.replace_advisor_proposal(
                user_id,
                proposal_id,
                existing,
                applied_result=result or {},
            )
            return self.get_proposal(user_id, proposal_id)

    def get_monthly_usage(
        self,
        owner: str | None = None,
        *,
        month_key: str | None = None,
    ) -> dict[str, Any]:
        if owner is not None and str(owner).strip():
            return super().get_monthly_usage(owner, month_key=month_key)

        month = (month_key or utc_now_iso()[:7]).strip()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT COALESCE(SUM(ue.input_tokens), 0) AS in_tok,
                       COALESCE(SUM(ue.output_tokens), 0) AS out_tok,
                       COALESCE(SUM(ue.total_tokens), 0) AS tot_tok,
                       COALESCE(SUM(ue.estimated_usd), 0.0) AS usd,
                       COUNT(*) AS cnt
                FROM usage_events ue
                LEFT JOIN users u ON u.id = ue.user_id
                WHERE ue.created_at LIKE ?
                  AND LOWER(COALESCE(u.email, '')) NOT LIKE '%+sample@%'
                  AND LOWER(COALESCE(u.email, '')) NOT LIKE '%-sample@%'
                """,
                (f"{month}%",),
            ).fetchone()
        usd = round(float(row["usd"] or 0.0), 6) if row is not None else 0.0
        cnt = int(row["cnt"] or 0) if row is not None else 0
        return {
            "month": month,
            "input_tokens": int(row["in_tok"] or 0) if row is not None else 0,
            "output_tokens": int(row["out_tok"] or 0) if row is not None else 0,
            "cached_tokens": 0,
            "total_tokens": int(row["tot_tok"] or 0) if row is not None else 0,
            "cost_usd": usd,
            "total_usd": usd,
            "estimated_usd": usd,
            "total_cost_usd": usd,
            "events": cnt,
        }

    def monthly_usage(
        self,
        user_id: str | None = None,
        *,
        month_key: str | None = None,
    ) -> dict[str, Any]:
        return self.get_monthly_usage(user_id, month_key=month_key)

    def monthly_usage_by_user(self, month_key: str | None = None) -> list[dict[str, Any]]:
        month = (month_key or utc_now_iso()[:7]).strip()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    COALESCE(u.email, ue.user_id) AS email,
                    COUNT(ue.id) AS calls,
                    COALESCE(SUM(ue.total_tokens), 0) AS total_tokens,
                    COALESCE(SUM(ue.estimated_usd), 0.0) AS cost_usd
                FROM usage_events ue
                LEFT JOIN users u ON u.id = ue.user_id
                WHERE ue.created_at LIKE ?
                  AND LOWER(COALESCE(u.email, ue.user_id)) NOT LIKE '%+sample@%'
                  AND LOWER(COALESCE(u.email, ue.user_id)) NOT LIKE '%-sample@%'
                GROUP BY COALESCE(u.email, ue.user_id)
                ORDER BY total_tokens DESC, email ASC
                """,
                (f"{month}%",),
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
