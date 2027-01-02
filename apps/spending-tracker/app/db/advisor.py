from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from app.db.schema import BaseDatabase, new_id, utc_now
from toolbox_core.advisor_store import AdvisorStoreConfig, AdvisorStoreMixin


class AdvisorMixin(AdvisorStoreMixin, BaseDatabase):
    """Chat threads, messages, proposals with undo state, and AI usage tracking."""

    ADVISOR_STORE_CONFIG = AdvisorStoreConfig(
        owner_col="user_id",
        threads_table="chat_threads",
        messages_table="chat_messages",
        proposals_mode="table",
        proposals_table="chat_proposals",
        usage_table="usage_logs",
        conversation_id_col="agy_conversation_id",
        steps_col="steps_json",
        model_col=None,
        message_has_owner_col=True,
        message_context_col="context_json",
        proposal_action_col="proposal_type",
        proposal_has_undo_col=True,
        proposal_has_meta_col=True,
        proposal_has_applied_result_col=False,
        proposal_has_applied_at_col=True,
        proposal_has_updated_at_col=False,
        proposal_has_envelope_col=False,
        default_thread_title="Finance Advisor",
        usage_usd_col="cost_usd",
        usage_has_workflow_col=True,
        usage_has_auth_mode_col=True,
        usage_has_cached_tokens_col=True,
        usage_has_total_tokens_col=True,
        usage_has_month_key_col=False,
        usage_extra_cols=("email", "user_role", "duration_seconds"),
        include_message_count=True,
    )

    def _hydrate_proposal_row(self, row: sqlite3.Row) -> dict[str, Any]:
        out = super()._hydrate_proposal_row(row)
        status = str(out.get("status") or "pending").strip().lower()
        out["status"] = status
        out["state"] = "ready" if status == "pending" else status
        return out

    def _hydrate_message_row(
        self,
        row: sqlite3.Row,
        *,
        proposals: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        out = super()._hydrate_message_row(row, proposals=proposals)
        if not out.get("model"):
            ctx = out.get("context")
            if isinstance(ctx, dict) and ctx.get("model"):
                out["model"] = str(ctx["model"])
        return out

    def get_or_create_thread(
        self,
        owner: str,
        thread_id: str | None = None,
        *,
        title: str | None = None,
        reuse_latest: bool = True,
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        return super().get_or_create_thread(
            owner,
            thread_id,
            title=title,
            reuse_latest=reuse_latest,
            extra=extra,
        )

    def append_message(
        self,
        owner: str,
        thread_id: str,
        *,
        role: str,
        content: str,
        proposals: Sequence[Mapping[str, Any]] | None = None,
        tool_trace: Sequence[Mapping[str, Any]] | None = None,
        steps: Sequence[Mapping[str, Any]] | None = None,
        model: str = "",
        usage: Mapping[str, Any] | None = None,
        context: Mapping[str, Any] | None = None,
        extra: Mapping[str, Any] | None = None,
        proposal_extra: Mapping[str, Any] | None = None,
        auto_title: bool = True,
    ) -> dict[str, Any]:
        merged_context: dict[str, Any] = dict(context or {})
        if model and "model" not in merged_context:
            merged_context["model"] = model
        return super().append_message(
            owner,
            thread_id,
            role=role,
            content=content,
            proposals=proposals,
            tool_trace=tool_trace,
            steps=steps,
            model=model,
            usage=usage,
            context=merged_context or None,
            extra=extra,
            proposal_extra=proposal_extra,
            auto_title=auto_title,
        )

    def record_usage(
        self,
        owner: str | None = None,
        *,
        user_id: str | None = None,
        email: str | None = None,
        user_role: str | None = None,
        auth_mode: str = "api_key",
        workflow: str = "chat",
        model: str = "",
        usage: Mapping[str, Any] | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        cached_tokens: int | None = None,
        total_tokens: int | None = None,
        duration_seconds: float = 0.0,
        cost_usd: float | None = None,
        extra: Mapping[str, Any] | None = None,
        created_at: str | None = None,
    ) -> dict[str, Any]:
        resolved_owner = self._norm_owner(owner if owner is not None else (user_id or ""))
        merged_extra = dict(extra or {})
        if email is not None:
            merged_extra["email"] = email
        if user_role is not None:
            merged_extra["user_role"] = user_role
        if "email" not in merged_extra or "user_role" not in merged_extra:
            with self._conn() as conn:
                urow = conn.execute(
                    "SELECT email, role FROM users WHERE id = ?",
                    (resolved_owner,),
                ).fetchone()
            merged_extra.setdefault("email", str(urow["email"]) if urow else "")
            merged_extra.setdefault("user_role", str(urow["role"]) if urow else "member")
        merged_extra.setdefault("duration_seconds", round(float(duration_seconds or 0.0), 2))
        return super().record_usage(
            resolved_owner,
            workflow=workflow,
            model=model,
            usage=usage,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
            total_tokens=total_tokens,
            auth_mode=auth_mode,
            cost_usd=cost_usd,
            extra=merged_extra,
            created_at=created_at,
        )

    # ── Legacy Chat Thread, Message, Proposal & Usage Aliases ────────────────

    def list_chat_threads(self, user_id: str) -> list[dict[str, Any]]:
        return self.list_threads(user_id, limit=200)

    def get_or_create_active_thread(self, user_id: str, thread_id: str = "") -> dict[str, Any]:
        return self.get_or_create_thread(user_id, thread_id or None, reuse_latest=True)

    def create_chat_thread(self, user_id: str, title: str = "Finance Advisor") -> dict[str, Any]:
        return self.create_thread(user_id, title=title)

    def update_chat_thread(
        self,
        user_id: str,
        thread_id: str,
        *,
        title: str | None = None,
        agy_conversation_id: str | None = None,
    ) -> None:
        self.update_thread(
            user_id,
            thread_id,
            title=title,
            conversation_id=agy_conversation_id,
        )

    def delete_chat_thread(self, user_id: str, thread_id: str) -> bool:
        return self.delete_thread(user_id, thread_id)

    def add_chat_message(
        self,
        user_id: str,
        thread_id: str,
        *,
        role: str,
        content: str,
        steps: list[dict[str, Any]] | None = None,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.append_message(
            user_id,
            thread_id,
            role=role,
            content=content,
            steps=steps,
            context=context,
            auto_title=False,
        )

    def list_chat_messages(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        return self.list_messages(user_id, thread_id, limit=500)

    def create_chat_proposal(
        self,
        user_id: str,
        thread_id: str,
        message_id: str,
        *,
        proposal_type: str = "",
        action: str = "",
        title: str,
        summary: str,
        payload: dict[str, Any],
        meta: dict[str, Any] | None = None,
        **_extra: Any,
    ) -> dict[str, Any]:
        now = utc_now()
        norm_owner = self._norm_owner(user_id)
        resolved_type = (action or proposal_type or "").strip()
        prop_dict = {
            "id": new_id("prp"),
            "action": resolved_type,
            "title": title[:140],
            "summary": summary[:400],
            "payload": payload,
            "meta": dict(meta or {}),
            "status": "pending",
        }
        with self.transaction() as conn:
            return self._insert_table_proposal(
                conn,
                norm_owner=norm_owner,
                thread_id=thread_id,
                message_id=message_id,
                proposal=prop_dict,
                now=now,
            )

    def get_chat_proposal(self, user_id: str, proposal_id: str) -> dict[str, Any] | None:
        found = self.find_advisor_proposal(user_id, proposal_id)
        return found[1] if found is not None else None

    def update_proposal_status(self, user_id: str, proposal_id: str, status: str) -> dict[str, Any] | None:
        with self.transaction():
            found = self.find_advisor_proposal(user_id, proposal_id)
            if found is None:
                return None
            updated = dict(found[1])
            updated["status"] = status
            updated["applied_at"] = utc_now() if status == "applied" else None
            self.replace_advisor_proposal(user_id, proposal_id, updated)
            return self.get_chat_proposal(user_id, proposal_id)

    def update_proposal_state(
        self,
        user_id: str,
        proposal_id: str,
        *,
        status: str,
        applied_at: str | None = None,
        undo_payload: dict[str, Any] | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        with self.transaction():
            found = self.find_advisor_proposal(user_id, proposal_id)
            if found is None:
                return None
            updated = dict(found[1])
            updated["status"] = status
            if applied_at is not None:
                updated["applied_at"] = str(applied_at or "") or None
            if undo_payload is not None:
                updated["undo_payload"] = undo_payload if undo_payload else None
            if meta is not None:
                updated["meta"] = dict(meta)
            self.replace_advisor_proposal(user_id, proposal_id, updated)
            return self.get_chat_proposal(user_id, proposal_id)

    def monthly_usage(self, user_id: str | None = None, *, month_key: str | None = None) -> dict[str, Any]:
        if user_id is not None:
            return self.get_monthly_usage(user_id, month_key=month_key)
        month = (month_key or datetime.now(UTC).strftime("%Y-%m")).strip()
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT COALESCE(SUM(l.input_tokens), 0) AS input_tokens,
                       COALESCE(SUM(l.output_tokens), 0) AS output_tokens,
                       COALESCE(SUM(l.cached_tokens), 0) AS cached_tokens,
                       COALESCE(SUM(l.total_tokens), 0) AS total_tokens,
                       COALESCE(SUM(l.cost_usd), 0.0) AS cost_usd,
                       COUNT(*) AS calls
                FROM usage_logs l
                LEFT JOIN users u ON u.id = l.user_id
                WHERE l.created_at LIKE ?
                  AND LOWER(COALESCE(NULLIF(u.email, ''), l.email)) NOT LIKE '%+sample@%'
                  AND LOWER(COALESCE(NULLIF(u.email, ''), l.email)) NOT LIKE '%-sample@%'
                """,
                (f"{month}%",),
            ).fetchone()
        assert row is not None
        cost_usd = round(float(row["cost_usd"] or 0.0), 6)
        return {
            "month": month,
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
                SELECT COALESCE(NULLIF(u.email, ''), NULLIF(l.email, ''), l.user_id) AS email,
                       COALESCE(SUM(l.total_tokens), 0) AS total_tokens,
                       COALESCE(SUM(l.cost_usd), 0.0) AS cost_usd,
                       COUNT(*) AS calls
                FROM usage_logs l
                LEFT JOIN users u ON u.id = l.user_id
                WHERE l.created_at LIKE ?
                  AND LOWER(COALESCE(NULLIF(u.email, ''), l.email)) NOT LIKE '%+sample@%'
                  AND LOWER(COALESCE(NULLIF(u.email, ''), l.email)) NOT LIKE '%-sample@%'
                GROUP BY COALESCE(NULLIF(u.email, ''), NULLIF(l.email, ''), l.user_id)
                ORDER BY total_tokens DESC, email ASC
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

    def monthly_token_usage(self, user_id: str) -> int:
        return int(self.get_monthly_usage(user_id)["total_tokens"])
