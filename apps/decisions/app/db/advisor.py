"""Advisor threads, messages, structured proposals, and AI usage persistence."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import Any

from app.db.schema import BaseDecisionsDB, new_id, utc_now_iso
from toolbox_core.advisor_store import AdvisorStoreConfig, AdvisorStoreMixin


class AdvisorMixin(AdvisorStoreMixin, BaseDecisionsDB):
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
        proposal_has_undo_col=True,
        proposal_has_meta_col=True,
        proposal_has_applied_result_col=True,
        proposal_has_applied_at_col=True,
        proposal_has_updated_at_col=True,
        proposal_has_envelope_col=False,
        proposal_extra_cols=("decision_id",),
        default_thread_title="AI Adviser",
        thread_extra_cols=("decision_id",),
        usage_usd_col="est_usd",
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

    def create_thread(
        self,
        owner: str,
        title: str | None = None,
        decision_id: str = "",
        *,
        thread_id: str | None = None,
        conversation_id: str = "",
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        merged_extra = dict(extra or {})
        if decision_id and "decision_id" not in merged_extra:
            merged_extra["decision_id"] = decision_id.strip()
        elif "decision_id" in merged_extra:
            merged_extra["decision_id"] = str(merged_extra["decision_id"] or "").strip()
        else:
            merged_extra["decision_id"] = ""
        clean_title = title.strip()[:80] if isinstance(title, str) and title.strip() else None
        return super().create_thread(
            owner,
            title=clean_title,
            thread_id=thread_id,
            conversation_id=conversation_id,
            extra=merged_extra,
        )

    def update_thread(
        self,
        owner: str,
        thread_id: str,
        *,
        title: str | None = None,
        conversation_id: str | None = None,
        decision_id: str | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        merged_extra = dict(extra or {})
        if decision_id is not None:
            merged_extra["decision_id"] = decision_id.strip()
        clean_title = title.strip()[:80] if title is not None else None
        return super().update_thread(
            owner,
            thread_id,
            title=clean_title,
            conversation_id=conversation_id,
            extra=merged_extra or None,
        )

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
        raw_proposals: list[dict[str, Any]],
        *,
        decision_id: str = "",
    ) -> list[dict[str, Any]]:
        now = utc_now_iso()
        norm_owner = self._norm_owner(user_id)
        saved: list[dict[str, Any]] = []
        with self.transaction() as conn:
            for item in raw_proposals:
                if not isinstance(item, dict):
                    continue
                action = str(item.get("action") or item.get("action_type") or "").strip()[:64]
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
                raw_payload = item.get("payload")
                payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
                raw_meta = item.get("meta")
                meta: dict[str, Any] = dict(raw_meta) if isinstance(raw_meta, dict) else {"v": 1}
                target_dec = str(payload.get("decision_id") or decision_id or "").strip()
                prop_dict = {
                    **item,
                    "id": pid,
                    "action": action,
                    "title": str(item.get("title") or action.replace("_", " ").title()).strip()[:160],
                    "summary": str(item.get("summary") or "").strip()[:400],
                    "payload": payload,
                    "meta": meta,
                }
                saved.append(
                    self._insert_table_proposal(
                        conn,
                        norm_owner=norm_owner,
                        thread_id=thread_id,
                        message_id=message_id,
                        proposal=prop_dict,
                        now=now,
                        proposal_extra={"decision_id": target_dec},
                    )
                )
        return saved

    def get_proposal(self, user_id: str, proposal_id: str) -> dict[str, Any] | None:
        found = self.find_advisor_proposal(user_id, proposal_id)
        return found[1] if found is not None else None

    def mark_proposal(
        self,
        user_id: str,
        proposal_id: str,
        status: str,
        applied_result: dict[str, Any],
        *,
        undo_payload: dict[str, Any] | None = None,
        meta: dict[str, Any] | None = None,
        applied_at: str | None = None,
    ) -> dict[str, Any] | None:
        with self.transaction():
            found = self.find_advisor_proposal(user_id, proposal_id)
            if found is None:
                return None
            existing = dict(found[1])
            existing["status"] = status
            if undo_payload is not None:
                existing["undo_payload"] = undo_payload
            elif status != "applied":
                existing["undo_payload"] = None
            if meta is not None:
                existing["meta"] = dict(meta)
            if applied_at is not None:
                existing["applied_at"] = applied_at or None
            self.replace_advisor_proposal(
                user_id,
                proposal_id,
                existing,
                applied_result=applied_result or {},
            )
            return self.get_proposal(user_id, proposal_id)

    def monthly_usage(self, user_id: str | None = None, *, month_key: str | None = None) -> dict[str, Any]:
        if user_id is not None:
            return self.get_monthly_usage(user_id, month_key=month_key)
        from datetime import UTC, datetime

        month = (month_key or datetime.now(UTC).strftime("%Y-%m")).strip()
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT COALESCE(SUM(e.input_tokens), 0) AS input_tokens,
                       COALESCE(SUM(e.output_tokens), 0) AS output_tokens,
                       COALESCE(SUM(e.total_tokens), 0) AS total_tokens,
                       COALESCE(SUM(e.est_usd), 0.0) AS total_usd,
                       COUNT(*) AS calls
                FROM usage_events e
                JOIN users u ON u.id = e.user_id
                WHERE e.created_at LIKE ?
                  AND LOWER(u.email) NOT LIKE '%+sample@%'
                  AND LOWER(u.email) NOT LIKE '%-sample@%'
                """,
                (f"{month}%",),
            ).fetchone()
        assert row is not None
        total_usd = round(float(row["total_usd"] or 0.0), 6)
        return {
            "month": month,
            "input_tokens": int(row["input_tokens"] or 0),
            "output_tokens": int(row["output_tokens"] or 0),
            "total_tokens": int(row["total_tokens"] or 0),
            "total_usd": total_usd,
            "cost_usd": total_usd,
            "calls": int(row["calls"] or 0),
        }

    def monthly_usage_by_user(self, month_key: str | None = None) -> list[dict[str, Any]]:
        from datetime import UTC, datetime

        month = (month_key or datetime.now(UTC).strftime("%Y-%m")).strip()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT u.email AS email,
                       COALESCE(SUM(e.total_tokens), 0) AS total_tokens,
                       COALESCE(SUM(e.est_usd), 0.0) AS cost_usd,
                       COUNT(*) AS calls
                FROM usage_events e
                JOIN users u ON u.id = e.user_id
                WHERE e.created_at LIKE ?
                  AND LOWER(u.email) NOT LIKE '%+sample@%'
                  AND LOWER(u.email) NOT LIKE '%-sample@%'
                GROUP BY u.email
                ORDER BY cost_usd DESC, total_tokens DESC
                """,
                (f"{month}%",),
            ).fetchall()
        return [
            {
                "email": str(r["email"] or ""),
                "total_tokens": int(r["total_tokens"] or 0),
                "cost_usd": round(float(r["cost_usd"] or 0.0), 6),
                "calls": int(r["calls"] or 0),
            }
            for r in rows
        ]

    def monthly_token_usage(self, user_id: str | None) -> int:
        return int(self.get_monthly_usage(user_id)["total_tokens"])
