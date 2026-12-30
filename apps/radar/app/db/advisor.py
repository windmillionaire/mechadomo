"""Discover history, AI Scout chat threads/messages, proposals, and usage metering for Radar."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from toolbox_core.advisor_store import AdvisorStoreConfig, AdvisorStoreMixin

from app.db.schema import (
    BaseRadarDB,
    _json_loads,
    new_id,
    utc_now,
)


class AdvisorMixin(AdvisorStoreMixin, BaseRadarDB):
    """Discover history, AI Scout threads/messages/proposals, and AI usage persistence."""

    ADVISOR_STORE_CONFIG = AdvisorStoreConfig(
        owner_col="user_email",
        threads_table="chat_threads",
        messages_table="chat_messages",
        proposals_mode="inline_json",
        proposals_table=None,
        proposals_col="proposals_json",
        usage_table="usage_events",
        conversation_id_col="conversation_id",
        steps_col="tool_trace_json",
        model_col="model",
        message_has_owner_col=True,
        message_usage_col="usage_json",
        default_thread_title="AI Scout",
        usage_usd_col="cost_usd",
        usage_has_workflow_col=True,
        usage_has_auth_mode_col=False,
        usage_has_cached_tokens_col=True,
        usage_has_total_tokens_col=True,
        usage_has_month_key_col=False,
    )

    # ── Discover History ─────────────────────────────────────────────────────

    def save_discover_run(
        self,
        user_email: str,
        *,
        kind: str,
        title: str,
        query: str = "",
        city: str = "",
        area: str = "",
        neighborhood: str = "",
        category: str = "",
        items: Sequence[dict[str, Any]] = (),
        refinement_chips: Sequence[str] = (),
    ) -> dict[str, Any]:
        email = user_email.strip().lower()
        k = "event" if str(kind).strip().lower() == "event" else "place"
        rid = new_id("dsc")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO discover_history (
                    id, user_email, kind, title, query, city, area, neighborhood, category,
                    items_json, refinement_chips_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rid,
                    email,
                    k,
                    str(title or "")[:140],
                    str(query or "")[:400],
                    str(city or "")[:80],
                    str(area or "")[:80],
                    str(neighborhood or "")[:80],
                    str(category or "")[:60],
                    json.dumps(list(items), ensure_ascii=False),
                    json.dumps(list(refinement_chips), ensure_ascii=False),
                    now,
                ),
            )
            # Keep history lean (latest 15 per kind)
            conn.execute(
                """
                DELETE FROM discover_history
                WHERE user_email = ? AND kind = ? AND id NOT IN (
                    SELECT id FROM discover_history
                    WHERE user_email = ? AND kind = ?
                    ORDER BY created_at DESC LIMIT 15
                )
                """,
                (email, k, email, k),
            )
        return {
            "id": rid,
            "kind": k,
            "title": str(title or "")[:140],
            "query": str(query or "")[:400],
            "city": str(city or "")[:80],
            "area": str(area or "")[:80],
            "neighborhood": str(neighborhood or "")[:80],
            "category": str(category or "")[:60],
            "items": list(items),
            "refinement_chips": list(refinement_chips),
            "created_at": now,
        }

    def list_discover_history(self, user_email: str, *, kind: str = "", limit: int = 12) -> list[dict[str, Any]]:
        email = user_email.strip().lower()
        with self.connect() as conn:
            if kind in {"place", "event"}:
                rows = conn.execute(
                    "SELECT * FROM discover_history WHERE user_email = ? AND kind = ? ORDER BY created_at DESC LIMIT ?",
                    (email, kind, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM discover_history WHERE user_email = ? ORDER BY created_at DESC LIMIT ?",
                    (email, limit),
                ).fetchall()
        return [
            {
                "id": r["id"],
                "kind": r["kind"],
                "title": r["title"],
                "query": r["query"],
                "city": r["city"],
                "area": r["area"],
                "neighborhood": r["neighborhood"],
                "category": r["category"],
                "items": _json_loads(r["items_json"], []),
                "refinement_chips": _json_loads(r["refinement_chips_json"], []),
                "created_at": r["created_at"],
            }
            for r in rows
        ]
