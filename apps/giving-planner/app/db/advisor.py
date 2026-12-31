"""AI Giving Advisor threads, messages, proposals, and usage ledger persistence."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from typing import Any

from app.db.ledger import LedgerMixin
from toolbox_core.advisor_store import AdvisorStoreConfig, AdvisorStoreMixin


class AdvisorMixin(AdvisorStoreMixin, LedgerMixin):
    ADVISOR_STORE_CONFIG = AdvisorStoreConfig(
        owner_col="user_id",
        threads_table="advisor_threads",
        messages_table="advisor_messages",
        proposals_mode="inline_json",
        proposals_table=None,
        proposals_col="proposals_json",
        usage_table="usage_ledger",
        conversation_id_col="conversation_id",
        steps_col="tool_steps_json",
        model_col="model",
        message_has_owner_col=False,
        message_extra_cols=("effort", "input_tokens", "output_tokens", "cached_tokens", "cost_usd"),
        default_thread_title="New Giving Audit",
        usage_usd_col="cost_usd",
        usage_has_workflow_col=False,
        usage_has_auth_mode_col=True,
        usage_has_cached_tokens_col=True,
        usage_has_total_tokens_col=False,
        usage_has_month_key_col=True,
        include_message_count=True,
    )

    def _hydrate_message_row(
        self,
        row: sqlite3.Row,
        *,
        proposals: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        d = super()._hydrate_message_row(row, proposals=proposals)
        d["tool_steps"] = d["steps"]
        return d

    def get_monthly_usage(
        self,
        owner: str | None = None,
        month_key: str | None = None,
    ) -> dict[str, Any]:
        if owner is not None and str(owner).strip():
            out = super().get_monthly_usage(owner, month_key=month_key)
            out["month_key"] = out["month"]
            return out
        month = (month_key or datetime.now(UTC).strftime("%Y-%m")).strip()
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT COALESCE(SUM(l.input_tokens), 0) AS input_tokens,
                       COALESCE(SUM(l.output_tokens), 0) AS output_tokens,
                       COALESCE(SUM(l.cached_tokens), 0) AS cached_tokens,
                       COALESCE(SUM(l.input_tokens + l.output_tokens), 0) AS total_tokens,
                       COALESCE(SUM(l.cost_usd), 0.0) AS cost_usd,
                       COUNT(*) AS calls
                FROM usage_ledger l
                LEFT JOIN users u ON u.id = l.user_id
                WHERE l.month_key = ?
                  AND LOWER(COALESCE(u.email, '')) NOT LIKE '%+sample@%'
                  AND LOWER(COALESCE(u.email, '')) NOT LIKE '%-sample@%'
                """,
                (month,),
            ).fetchone()
        assert row is not None
        cost_usd = round(float(row["cost_usd"] or 0.0), 6)
        return {
            "month": month,
            "month_key": month,
            "input_tokens": int(row["input_tokens"] or 0),
            "output_tokens": int(row["output_tokens"] or 0),
            "cached_tokens": int(row["cached_tokens"] or 0),
            "total_tokens": int(row["total_tokens"] or 0),
            "cost_usd": cost_usd,
            "total_usd": cost_usd,
            "estimated_usd": cost_usd,
            "total_cost_usd": cost_usd,
            "events": int(row["calls"] or 0),
            "calls": int(row["calls"] or 0),
        }

    def monthly_usage_by_user(self, month_key: str | None = None) -> list[dict[str, Any]]:
        month = (month_key or datetime.now(UTC).strftime("%Y-%m")).strip()
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT COALESCE(NULLIF(u.email, ''), l.user_id) AS email,
                       COALESCE(SUM(l.input_tokens + l.output_tokens), 0) AS total_tokens,
                       COALESCE(SUM(l.cost_usd), 0.0) AS cost_usd,
                       COUNT(*) AS calls
                FROM usage_ledger l
                LEFT JOIN users u ON u.id = l.user_id
                WHERE l.month_key = ?
                  AND LOWER(COALESCE(u.email, '')) NOT LIKE '%+sample@%'
                  AND LOWER(COALESCE(u.email, '')) NOT LIKE '%-sample@%'
                GROUP BY COALESCE(NULLIF(u.email, ''), l.user_id)
                ORDER BY total_tokens DESC, email ASC
                """,
                (month,),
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

    # ── Legacy route/test aliases ────────────────────────────────────────────

    def list_advisor_threads(self, user_id: str) -> list[dict[str, Any]]:
        return self.list_threads(user_id, limit=200)

    def create_advisor_thread(self, user_id: str, title: str = "New Giving Audit") -> dict[str, Any]:
        return self.create_thread(user_id, title=title)

    def get_advisor_thread(self, user_id: str, thread_id: str) -> dict[str, Any] | None:
        thread = self.get_thread(user_id, thread_id)
        if thread is None:
            return None
        thread["messages"] = self.list_messages(user_id, thread_id)
        return thread

    def update_advisor_thread(
        self,
        user_id: str,
        thread_id: str,
        *,
        title: str | None = None,
        conversation_id: str | None = None,
    ) -> None:
        self.update_thread(user_id, thread_id, title=title, conversation_id=conversation_id)

    def delete_advisor_thread(self, user_id: str, thread_id: str) -> bool:
        return self.delete_thread(user_id, thread_id)

    def add_advisor_message(
        self,
        thread_id: str,
        *,
        role: str,
        content: str,
        model: str = "",
        effort: str = "",
        tool_steps: list[dict[str, Any]] | None = None,
        proposals: list[dict[str, Any]] | None = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cached_tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> dict[str, Any]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT user_id FROM advisor_threads WHERE id = ?",
                (thread_id,),
            ).fetchone()
        if row is None:
            raise LookupError(f"Thread {thread_id!r} not found.")
        return self.append_message(
            str(row["user_id"]),
            thread_id,
            role=role,
            content=content,
            proposals=proposals,
            tool_trace=tool_steps,
            model=model,
            extra={
                "effort": effort,
                "input_tokens": int(input_tokens),
                "output_tokens": int(output_tokens),
                "cached_tokens": int(cached_tokens),
                "cost_usd": float(cost_usd),
            },
            auto_title=False,
        )

    def find_proposal(self, user_id: str, proposal_id: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
        found = self.find_advisor_proposal(user_id, proposal_id)
        if found is None:
            return None
        mid, prop = found
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM advisor_messages WHERE id = ?", (mid,)).fetchone()
        if row is None:
            return None
        return dict(row), prop

    def set_proposal_status(self, user_id: str, proposal_id: str, status: str, result_note: str = "") -> bool:
        with self.transaction():
            found = self.find_advisor_proposal(user_id, proposal_id)
            if found is None:
                return False
            _, prop = found
            updated = dict(prop)
            updated["status"] = status
            if result_note:
                updated["result_note"] = result_note
            return self.replace_advisor_proposal(user_id, proposal_id, updated)

    def replace_proposal(self, user_id: str, proposal_id: str, updated_proposal: dict[str, Any]) -> bool:
        merged = dict(updated_proposal)
        merged["id"] = proposal_id
        return self.replace_advisor_proposal(user_id, proposal_id, merged)
