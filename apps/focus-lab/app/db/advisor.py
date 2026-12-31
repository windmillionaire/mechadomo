from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import Any

from app.db.base import FocusDBBase
from app.db.schema import new_id, utc_now_iso
from toolbox_core.advisor_store import AdvisorStoreConfig, AdvisorStoreMixin


class AdvisorUsageMixin(AdvisorStoreMixin, FocusDBBase):
    """AI Advisor threads, messages, proposals, and monthly token/USD usage tracking."""

    ADVISOR_STORE_CONFIG = AdvisorStoreConfig(
        owner_col="user_id",
        threads_table="coach_threads",
        messages_table="coach_messages",
        proposals_mode="table",
        proposals_table="coach_proposals",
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
        default_thread_title="Advisor",
        usage_usd_col="est_usd",
        usage_has_workflow_col=True,
        usage_has_auth_mode_col=True,
        usage_has_cached_tokens_col=True,
        usage_has_total_tokens_col=False,
        usage_has_month_key_col=False,
        usage_filter_api_key_only=True,
    )

    def _hydrate_proposal_row(self, row: sqlite3.Row) -> dict[str, Any]:
        out = super()._hydrate_proposal_row(row)
        out.setdefault("applied_result", {})
        return out

    def create_thread(
        self,
        owner: str,
        title: str | None = None,
        *,
        thread_id: str | None = None,
        conversation_id: str = "",
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_title = title.strip()[:80] if isinstance(title, str) and title.strip() else None
        return super().create_thread(
            owner,
            title=clean_title,
            thread_id=thread_id,
            conversation_id=conversation_id,
            extra=extra,
        )

    def list_threads(
        self,
        owner: str,
        limit: int = 30,
        *,
        filters: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        return super().list_threads(owner, limit=limit, filters=filters)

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
                raw_pid = str(item.get("id") or "").strip()
                pid = (
                    raw_pid
                    if raw_pid
                    and not conn.execute("SELECT 1 FROM coach_proposals WHERE id = ?", (raw_pid,)).fetchone()
                    else new_id("prp")
                )
                action_type = str(item.get("action") or item.get("action_type") or "start_experiment").strip()
                title = str(item.get("title") or "Suggested experiment").strip()[:140]
                summary = str(item.get("summary") or "").strip()[:360]
                payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
                meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
                prop_dict = {
                    **item,
                    "id": pid,
                    "action": action_type,
                    "title": title,
                    "summary": summary,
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
        applied_result: dict[str, Any] | None = None,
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
                applied_result=applied_result or {},
            )
            return self.get_proposal(user_id, proposal_id)

    def update_proposal_envelope(
        self,
        user_id: str,
        proposal_id: str,
        envelope: dict[str, Any],
        *,
        applied_result: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        with self.transaction():
            found = self.find_advisor_proposal(user_id, proposal_id)
            if found is None:
                return None
            existing = found[1]
            merged = dict(existing)
            merged.update(envelope)
            merged["id"] = proposal_id
            eff_result = applied_result if applied_result is not None else existing.get("applied_result")
            self.replace_advisor_proposal(
                user_id,
                proposal_id,
                merged,
                applied_result=eff_result if isinstance(eff_result, dict) else None,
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
                       COALESCE(SUM(e.cached_tokens), 0) AS cached_tokens,
                       COALESCE(SUM(e.input_tokens + e.output_tokens), 0) AS total_tokens,
                       COALESCE(SUM(e.est_usd), 0.0) AS total_usd,
                       COUNT(*) AS calls
                FROM usage_events e
                JOIN users u ON u.id = e.user_id
                WHERE e.created_at LIKE ? AND e.auth_mode = 'api_key'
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
            "cached_tokens": int(row["cached_tokens"] or 0),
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
                       COALESCE(SUM(e.input_tokens + e.output_tokens), 0) AS total_tokens,
                       COALESCE(SUM(e.est_usd), 0.0) AS cost_usd,
                       COUNT(*) AS calls
                FROM usage_events e
                JOIN users u ON u.id = e.user_id
                WHERE e.created_at LIKE ? AND e.auth_mode = 'api_key'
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

    def monthly_token_usage(self, user_id: str | None = None) -> int:
        return int(self.get_monthly_usage(user_id)["total_tokens"])
