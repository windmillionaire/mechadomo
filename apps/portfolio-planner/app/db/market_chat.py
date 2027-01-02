"""Market data cache, AI Advisor chat threads/messages/proposals, and AI usage logs."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from app.db.base import BasePortfolioDB
from app.db.schema import new_id, utc_now
from toolbox_core.advisor_store import AdvisorStoreConfig, AdvisorStoreMixin


class MarketChatMixin(AdvisorStoreMixin, BasePortfolioDB):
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
        default_thread_title="Portfolio Advisor",
        usage_usd_col="cost_usd",
        usage_has_workflow_col=True,
        usage_has_auth_mode_col=True,
        usage_has_cached_tokens_col=True,
        usage_has_total_tokens_col=True,
        usage_has_month_key_col=False,
        usage_extra_cols=("email", "user_role", "duration_seconds"),
        include_message_count=True,
    )

    # ── Market Data Cache ─────────────────────────────────────────────────────

    def get_market_cache(self, symbols: list[str]) -> dict[str, dict[str, Any]]:
        clean = sorted({s.strip().upper() for s in symbols if s and s.strip()})
        if not clean:
            return {}
        placeholders = ",".join("?" for _ in clean)
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM market_cache WHERE symbol IN ({placeholders})", clean
            ).fetchall()
            out: dict[str, dict[str, Any]] = {}
            for r in rows:
                d = dict(r)
                d["returns"] = json.loads(d.pop("returns_json") or "[]")
                d["top_holdings"] = json.loads(d.pop("top_holdings_json") or "[]")
                d["sector_weights"] = json.loads(d.pop("sector_weights_json") or "{}")
                out[d["symbol"]] = d
            return out

    def upsert_market_cache(self, record: dict[str, Any]) -> None:
        sym = str(record["symbol"]).strip().upper()
        now = utc_now()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO market_cache (
                    symbol, quote_price, currency, quote_as_of, name, sector, industry,
                    quote_type, beta, expense_ratio_pct, annual_vol_pct, max_drawdown_pct,
                    returns_json, top_holdings_json, sector_weights_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol) DO UPDATE SET
                    quote_price = excluded.quote_price,
                    currency = excluded.currency,
                    quote_as_of = excluded.quote_as_of,
                    name = excluded.name,
                    sector = excluded.sector,
                    industry = excluded.industry,
                    quote_type = excluded.quote_type,
                    beta = excluded.beta,
                    expense_ratio_pct = excluded.expense_ratio_pct,
                    annual_vol_pct = excluded.annual_vol_pct,
                    max_drawdown_pct = excluded.max_drawdown_pct,
                    returns_json = excluded.returns_json,
                    top_holdings_json = excluded.top_holdings_json,
                    sector_weights_json = excluded.sector_weights_json,
                    updated_at = excluded.updated_at
                """,
                (
                    sym,
                    record.get("quote_price"),
                    str(record.get("currency") or "USD"),
                    str(record.get("quote_as_of") or now),
                    str(record.get("name") or ""),
                    str(record.get("sector") or ""),
                    str(record.get("industry") or ""),
                    str(record.get("quote_type") or ""),
                    record.get("beta"),
                    record.get("expense_ratio_pct"),
                    record.get("annual_vol_pct"),
                    record.get("max_drawdown_pct"),
                    json.dumps(record.get("returns") or []),
                    json.dumps(record.get("top_holdings") or []),
                    json.dumps(record.get("sector_weights") or {}),
                    now,
                ),
            )

    # ── Canonical AdvisorStoreMixin Overrides ────────────────────────────────

    def _hydrate_message_row(
        self,
        row: Any,
        *,
        proposals: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        d = super()._hydrate_message_row(row, proposals=proposals)
        if not d.get("model"):
            ctx = d.get("context")
            if isinstance(ctx, dict) and ctx.get("model"):
                d["model"] = str(ctx["model"])
        return d

    def list_threads(
        self,
        owner: str,
        *,
        limit: int = 50,
        filters: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        if filters is None:
            return self.list_chat_threads(owner, limit=limit)
        return super().list_threads(owner, limit=limit, filters=filters)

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

    def update_message_content(self, user_id: str, message_id: str, content: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE chat_messages SET content = ? WHERE id = ? AND user_id = ?",
                (content, message_id, self._norm_owner(user_id)),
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
        with self.transaction() as conn:
            msg = super().append_message(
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
            if auto_title and role == "user" and content.strip():
                trow = conn.execute(
                    "SELECT title FROM chat_threads WHERE id = ? AND user_id = ?",
                    (thread_id, self._norm_owner(owner)),
                ).fetchone()
                if trow and trow["title"] == "New Thread":
                    first_line = content.strip().splitlines()[0].strip()
                    auto_t = (first_line[:52] + "…") if len(first_line) > 52 else first_line
                    conn.execute(
                        "UPDATE chat_threads SET title = ?, updated_at = ? WHERE id = ?",
                        (auto_t or "Portfolio Advisor", utc_now(), thread_id),
                    )
            return msg

    def record_usage(
        self,
        owner: str,
        *,
        workflow: str = "chat",
        model: str = "",
        usage: Mapping[str, Any] | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        cached_tokens: int | None = None,
        total_tokens: int | None = None,
        auth_mode: str = "api_key",
        cost_usd: float | None = None,
        extra: Mapping[str, Any] | None = None,
        created_at: str | None = None,
    ) -> dict[str, Any]:
        norm_owner = self._norm_owner(owner)
        u = dict(usage or {})
        eff_in = (
            input_tokens
            if input_tokens is not None
            else (
                int(u["prompt_tokens"])
                if "prompt_tokens" in u and "input_tokens" not in u
                else None
            )
        )
        eff_out = (
            output_tokens
            if output_tokens is not None
            else (
                int(u["completion_tokens"])
                if "completion_tokens" in u and "output_tokens" not in u
                else None
            )
        )
        merged_extra = dict(extra or {})
        if "email" not in merged_extra or "user_role" not in merged_extra:
            with self._conn() as conn:
                urow = conn.execute(
                    "SELECT email, role FROM users WHERE id = ?",
                    (norm_owner,),
                ).fetchone()
            merged_extra.setdefault("email", str(urow["email"]) if urow else "")
            merged_extra.setdefault("user_role", str(urow["role"]) if urow else "member")
        merged_extra.setdefault("duration_seconds", 0.0)
        return super().record_usage(
            norm_owner,
            workflow=workflow,
            model=model,
            usage=u or None,
            input_tokens=eff_in,
            output_tokens=eff_out,
            cached_tokens=cached_tokens,
            total_tokens=total_tokens,
            auth_mode=auth_mode,
            cost_usd=cost_usd,
            extra=merged_extra,
            created_at=created_at,
        )

    # ── Legacy Chat Thread, Message, Proposal & Usage Aliases ────────────────

    def list_chat_threads(self, user_id: str, limit: int = 30) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT
                    t.*,
                    (SELECT COUNT(*) FROM chat_messages m WHERE m.thread_id = t.id AND m.user_id = t.user_id) AS message_count,
                    (SELECT m.content FROM chat_messages m WHERE m.thread_id = t.id AND m.user_id = t.user_id AND m.role = 'user' ORDER BY m.created_at ASC LIMIT 1) AS first_user_msg
                FROM chat_threads t
                WHERE t.user_id = ?
                ORDER BY t.updated_at DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = self._hydrate_thread_row(r)
                first_raw = d.pop("first_user_msg", None)
                first_msg = str(first_raw or "").strip().splitlines()[0] if first_raw else ""
                if d.get("title") in {"", "Portfolio Advisor"} and first_msg:
                    d["display_title"] = (first_msg[:50] + "…") if len(first_msg) > 50 else first_msg
                else:
                    d["display_title"] = d.get("title") or "New Thread"
                d["message_count"] = int(d.get("message_count") or 0)
                out.append(d)
            return out

    def get_chat_thread(self, user_id: str, thread_id: str) -> dict[str, Any] | None:
        return self.get_thread(user_id, thread_id)

    def delete_chat_thread(self, user_id: str, thread_id: str) -> bool:
        return self.delete_thread(user_id, thread_id)

    def get_or_create_default_thread(self, user_id: str) -> dict[str, Any]:
        return self.get_or_create_thread(user_id, reuse_latest=True)

    def reset_chat_thread(self, user_id: str) -> dict[str, Any]:
        return self.create_thread(user_id, title="New Thread")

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
            auto_title=True,
        )

    def list_chat_messages(self, user_id: str, thread_id: str, limit: int = 80) -> list[dict[str, Any]]:
        return self.list_messages(user_id, thread_id, limit=limit)

    def create_chat_proposal(
        self,
        user_id: str,
        *,
        thread_id: str,
        message_id: str,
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
        resolved_type = (proposal_type or action or "").strip()
        prop_dict = {
            "id": new_id("prp"),
            "action": resolved_type,
            "title": title,
            "summary": summary,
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

    def mark_chat_proposal(self, user_id: str, proposal_id: str, status: str) -> dict[str, Any] | None:
        with self.transaction():
            found = self.find_advisor_proposal(user_id, proposal_id)
            if found is None:
                return None
            updated = dict(found[1])
            updated["status"] = status
            updated["applied_at"] = utc_now() if status == "applied" else None
            self.replace_advisor_proposal(user_id, proposal_id, updated)
            return self.get_chat_proposal(user_id, proposal_id)

    def update_chat_proposal_envelope(
        self, user_id: str, proposal_id: str, envelope: dict[str, Any]
    ) -> dict[str, Any] | None:
        with self.transaction():
            found = self.find_advisor_proposal(user_id, proposal_id)
            if found is None:
                return None
            merged = dict(found[1])
            merged.update(envelope)
            merged["id"] = proposal_id
            self.replace_advisor_proposal(user_id, proposal_id, merged)
            return self.get_chat_proposal(user_id, proposal_id)

    def log_usage(
        self,
        *,
        user_id: str,
        email: str,
        user_role: str,
        auth_mode: str,
        workflow: str,
        model: str,
        usage: dict[str, Any],
        duration_seconds: float,
        cost_usd: float | None = None,
    ) -> None:
        self.record_usage(
            user_id,
            workflow=workflow,
            model=model,
            usage=usage,
            auth_mode=auth_mode,
            cost_usd=cost_usd,
            extra={
                "email": email,
                "user_role": user_role,
                "duration_seconds": round(float(duration_seconds), 2),
            },
        )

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
