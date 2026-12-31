"""AI Guide drawer threads, messages, persisted proposal state, and usage metering."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import Any

from app.db.schema import BaseDatabase
from toolbox_core.advisor_store import AdvisorStoreConfig, AdvisorStoreMixin
from toolbox_core.proposals import extract_proposals_from_text, normalize_proposal


class AdvisorMixin(AdvisorStoreMixin, BaseDatabase):
    ADVISOR_STORE_CONFIG = AdvisorStoreConfig(
        owner_col="user_id",
        threads_table="advisor_threads",
        messages_table="advisor_messages",
        proposals_mode="inline_json",
        proposals_table=None,
        proposals_col="proposals_json",
        usage_table="usage_events",
        conversation_id_col="conversation_id",
        steps_col="steps_json",
        model_col="model",
        message_has_owner_col=True,
        default_thread_title="Curiosity Guide",
        thread_extra_cols=("lesson_id", "model"),
        usage_usd_col="est_usd",
        usage_has_workflow_col=True,
        usage_has_auth_mode_col=True,
        usage_has_cached_tokens_col=True,
        usage_has_total_tokens_col=True,
        usage_has_month_key_col=False,
    )

    def _hydrate_message_row(
        self,
        row: sqlite3.Row,
        *,
        proposals: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        d = super()._hydrate_message_row(row, proposals=proposals)
        raw_props = d.get("proposals") or []
        norm_props: list[dict[str, Any]] = []
        for p in raw_props:
            if isinstance(p, dict):
                try:
                    norm_props.append(normalize_proposal(p))
                except Exception:
                    continue
        content = str(d.get("content") or "")
        # Cleanly migrate legacy raw learn-proposal markdown fences on read
        if str(d.get("role") or "") == "assistant" and not norm_props and "```learn-proposal" in content.lower():
            clean_content, extracted, _malformed = extract_proposals_from_text(content, "learn-proposal")
            content = clean_content
            norm_props = extracted
        d["content"] = content
        d["proposals"] = norm_props
        return d

    def list_threads(
        self,
        owner: str,
        *,
        limit: int = 40,
        filters: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        lesson_id = str((filters or {}).get("lesson_id") or "").strip() if filters else ""
        if lesson_id:
            norm_owner = self._norm_owner(owner)
            with self.connect() as conn:
                rows = conn.execute(
                    """SELECT * FROM advisor_threads
                       WHERE user_id = ? AND (lesson_id = ? OR lesson_id IS NULL)
                       ORDER BY updated_at DESC, rowid DESC LIMIT ?""",
                    (norm_owner, lesson_id, max(1, int(limit))),
                ).fetchall()
            return [self._hydrate_thread_row(r) for r in rows]
        return super().list_threads(owner, limit=limit, filters=filters)

    def create_thread(
        self,
        owner: str,
        *,
        title: str | None = None,
        thread_id: str | None = None,
        conversation_id: str = "",
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        norm_owner = self._norm_owner(owner)
        sanitized: dict[str, Any] = {}
        if extra:
            if "lesson_id" in extra:
                raw_lid = str(extra["lesson_id"] or "").strip()
                if raw_lid:
                    with self.connect() as conn:
                        ok = conn.execute(
                            "SELECT id FROM lessons WHERE id = ? AND user_id = ?",
                            (raw_lid, norm_owner),
                        ).fetchone()
                    sanitized["lesson_id"] = raw_lid if ok else None
                else:
                    sanitized["lesson_id"] = None
            if "model" in extra:
                sanitized["model"] = str(extra["model"] or "")[:80]
        return super().create_thread(
            norm_owner,
            title=title,
            thread_id=thread_id,
            conversation_id=conversation_id,
            extra=sanitized or None,
        )

    def find_advisor_proposal(
        self,
        owner: str,
        proposal_id: str,
    ) -> tuple[str, dict[str, Any]] | None:
        found = super().find_advisor_proposal(owner, proposal_id)
        if found is None:
            return None
        mid, prop = found
        try:
            return mid, normalize_proposal(prop)
        except Exception:
            return mid, prop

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
        clean_mode = (auth_mode or "api_key").strip()[:32]
        resolved_cost = (
            0.0
            if (cost_usd is None and clean_mode in {"subscription", "oauth"})
            else cost_usd
        )
        return super().record_usage(
            owner,
            workflow=(workflow or "")[:60],
            model=(model or "")[:80],
            usage=usage,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
            total_tokens=total_tokens,
            auth_mode=clean_mode,
            cost_usd=resolved_cost,
            extra=extra,
            created_at=created_at,
        )

    def get_monthly_usage(
        self,
        owner: str | None = None,
        *,
        month_key: str | None = None,
    ) -> dict[str, Any]:
        from datetime import UTC, datetime

        if owner is not None and str(owner).strip():
            out = super().get_monthly_usage(owner, month_key=month_key)
            out["est_usd"] = round(float(out["cost_usd"]), 4)
            out["calls"] = int(out["events"])
            return out

        month = (month_key or datetime.now(UTC).strftime("%Y-%m")).strip()
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT COALESCE(SUM(e.input_tokens), 0) AS in_tok,
                       COALESCE(SUM(e.output_tokens), 0) AS out_tok,
                       COALESCE(SUM(e.cached_tokens), 0) AS cache_tok,
                       COALESCE(SUM(e.total_tokens), 0) AS tot_tok,
                       COALESCE(SUM(e.est_usd), 0.0) AS usd,
                       COUNT(*) AS cnt
                FROM usage_events e
                LEFT JOIN users u ON u.id = e.user_id
                WHERE e.created_at LIKE ?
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
            "cached_tokens": int(row["cache_tok"] or 0) if row is not None else 0,
            "total_tokens": int(row["tot_tok"] or 0) if row is not None else 0,
            "cost_usd": usd,
            "total_usd": usd,
            "estimated_usd": usd,
            "total_cost_usd": usd,
            "est_usd": round(usd, 4),
            "events": cnt,
            "calls": cnt,
        }

    def get_monthly_usage_by_user(self, month_key: str) -> list[dict[str, Any]]:
        prefix = f"{month_key.strip()}%"
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    COALESCE(u.email, e.user_id) AS email,
                    COUNT(e.id) AS calls,
                    COALESCE(SUM(e.total_tokens), 0) AS total_tokens,
                    COALESCE(SUM(e.est_usd), 0.0) AS cost_usd
                FROM usage_events e
                LEFT JOIN users u ON u.id = e.user_id
                WHERE e.created_at LIKE ?
                  AND LOWER(COALESCE(u.email, e.user_id)) NOT LIKE '%+sample@%'
                  AND LOWER(COALESCE(u.email, e.user_id)) NOT LIKE '%-sample@%'
                GROUP BY COALESCE(u.email, e.user_id)
                ORDER BY total_tokens DESC, email ASC
                """,
                (prefix,),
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

    # ── Legacy route/test aliases ────────────────────────────────────────────

    def list_advisor_threads(self, user_id: str, *, lesson_id: str | None = None) -> list[dict[str, Any]]:
        filters = {"lesson_id": lesson_id} if lesson_id else None
        return self.list_threads(user_id, limit=30, filters=filters)

    def create_advisor_thread(
        self,
        user_id: str,
        *,
        lesson_id: str | None = None,
        title: str = "Curiosity Guide",
        model: str = "",
    ) -> dict[str, Any]:
        return self.create_thread(
            user_id,
            title=title,
            extra={"lesson_id": lesson_id, "model": model},
        )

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
        conversation_id: str | None = None,
        title: str | None = None,
        model: str | None = None,
    ) -> None:
        extra = {"model": model[:80]} if model is not None else None
        self.update_thread(
            user_id,
            thread_id,
            title=title,
            conversation_id=conversation_id,
            extra=extra,
        )

    def add_advisor_message(
        self,
        user_id: str,
        thread_id: str,
        *,
        role: str,
        content: str,
        proposals: list[dict[str, Any]] | None = None,
        steps: list[Any] | None = None,
        model: str = "",
    ) -> dict[str, Any]:
        return self.append_message(
            user_id,
            thread_id,
            role=role,
            content=content,
            proposals=proposals,
            steps=steps,
            model=model[:80],
            auto_title=False,
        )

    def delete_advisor_thread(self, user_id: str, thread_id: str) -> bool:
        return self.delete_thread(user_id, thread_id)
