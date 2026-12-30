"""Discover history, AI Scout chat threads/messages, proposals, and usage metering for Radar."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from app.db.schema import (
    BaseRadarDB,
    _json_loads,
    estimate_cost_usd,
    new_id,
    utc_now,
)


class AdvisorMixin(BaseRadarDB):
    """Discover history, AI Scout threads/messages/proposals, and AI usage persistence."""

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

    # ── Chat Threads, Messages & Usage ───────────────────────────────────────

    def list_threads(self, user_email: str, *, limit: int = 25) -> list[dict[str, Any]]:
        email = user_email.strip().lower()
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_threads WHERE user_email = ? ORDER BY updated_at DESC LIMIT ?",
                (email, limit),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "title": r["title"],
                "conversation_id": r["conversation_id"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def create_thread(self, user_email: str, *, title: str = "AI Scout") -> dict[str, Any]:
        email = user_email.strip().lower()
        tid = new_id("thr")
        now = utc_now()
        clean_t = str(title or "AI Scout").strip()[:120] or "AI Scout"
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO chat_threads (id, user_email, title, conversation_id, created_at, updated_at) VALUES (?, ?, ?, '', ?, ?)",
                (tid, email, clean_t, now, now),
            )
        return {"id": tid, "title": clean_t, "conversation_id": "", "created_at": now, "updated_at": now}

    def update_thread_conversation_id(self, user_email: str, thread_id: str, conversation_id: str) -> None:
        email = user_email.strip().lower()
        with self.connect() as conn:
            conn.execute(
                "UPDATE chat_threads SET conversation_id = ?, updated_at = ? WHERE id = ? AND user_email = ?",
                (str(conversation_id or "").strip(), utc_now(), thread_id, email),
            )

    def get_or_create_thread(self, user_email: str, thread_id: str | None = None) -> dict[str, Any]:
        email = user_email.strip().lower()
        if thread_id:
            with self.connect() as conn:
                row = conn.execute(
                    "SELECT * FROM chat_threads WHERE user_email = ? AND id = ?",
                    (email, thread_id),
                ).fetchone()
            if row is not None:
                return {
                    "id": row["id"],
                    "title": row["title"],
                    "conversation_id": row["conversation_id"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                }
        existing = self.list_threads(email, limit=1)
        if existing:
            return existing[0]
        return self.create_thread(email)

    def find_advisor_proposal(self, user_email: str, proposal_id: str) -> tuple[str, dict[str, Any]] | None:
        email = user_email.strip().lower()
        pid = str(proposal_id or "").strip()
        if not pid:
            return None
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, proposals_json FROM chat_messages WHERE user_email = ? AND proposals_json != '[]' ORDER BY created_at DESC LIMIT 80",
                (email,),
            ).fetchall()
        for r in rows:
            props = _json_loads(r["proposals_json"], [])
            for p in props:
                if isinstance(p, dict) and str(p.get("id") or "").strip() == pid:
                    return str(r["id"]), dict(p)
        return None

    def replace_advisor_proposal(self, user_email: str, proposal_id: str, updated_proposal: dict[str, Any]) -> bool:
        email = user_email.strip().lower()
        pid = str(proposal_id or "").strip()
        if not pid:
            return False
        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT id, proposals_json FROM chat_messages WHERE user_email = ? AND proposals_json != '[]' ORDER BY created_at DESC LIMIT 80",
                (email,),
            ).fetchall()
            for r in rows:
                props = _json_loads(r["proposals_json"], [])
                changed = False
                for idx, p in enumerate(props):
                    if isinstance(p, dict) and str(p.get("id") or "").strip() == pid:
                        props[idx] = dict(updated_proposal)
                        changed = True
                        break
                if changed:
                    conn.execute(
                        "UPDATE chat_messages SET proposals_json = ? WHERE id = ? AND user_email = ?",
                        (json.dumps(props, ensure_ascii=False), r["id"], email),
                    )
                    return True
        return False

    def delete_thread(self, user_email: str, thread_id: str) -> bool:
        email = user_email.strip().lower()
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM chat_threads WHERE user_email = ? AND id = ?",
                (email, thread_id),
            )
            return cur.rowcount > 0

    def list_messages(self, user_email: str, thread_id: str, *, limit: int = 80) -> list[dict[str, Any]]:
        email = user_email.strip().lower()
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM chat_messages
                WHERE user_email = ? AND thread_id = ?
                ORDER BY created_at ASC
                LIMIT ?
                """,
                (email, thread_id, limit),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "thread_id": r["thread_id"],
                "role": r["role"],
                "content": r["content"],
                "proposals": _json_loads(r["proposals_json"], []),
                "tool_trace": _json_loads(r["tool_trace_json"], []),
                "model": r["model"],
                "usage": _json_loads(r["usage_json"], {}),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def append_message(
        self,
        user_email: str,
        thread_id: str,
        *,
        role: str,
        content: str,
        proposals: list[dict[str, Any]] | None = None,
        tool_trace: list[dict[str, Any]] | None = None,
        model: str = "",
        usage: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        email = user_email.strip().lower()
        mid = new_id("msg")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO chat_messages (
                    id, thread_id, user_email, role, content,
                    proposals_json, tool_trace_json, model, usage_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    thread_id,
                    email,
                    role,
                    content,
                    json.dumps(proposals or [], ensure_ascii=False),
                    json.dumps(tool_trace or [], ensure_ascii=False),
                    model,
                    json.dumps(usage or {}, ensure_ascii=False),
                    now,
                ),
            )
            # Auto-title new thread from first user prompt
            if role == "user":
                cnt = conn.execute(
                    "SELECT COUNT(*) AS c FROM chat_messages WHERE thread_id = ? AND role = 'user'",
                    (thread_id,),
                ).fetchone()
                if cnt and int(cnt["c"]) == 1:
                    short_title = " ".join(content.strip().split())[:64] or "AI Scout"
                    conn.execute(
                        "UPDATE chat_threads SET title = ?, updated_at = ? WHERE id = ? AND user_email = ?",
                        (short_title, now, thread_id, email),
                    )
                else:
                    conn.execute(
                        "UPDATE chat_threads SET updated_at = ? WHERE id = ? AND user_email = ?",
                        (now, thread_id, email),
                    )
            else:
                conn.execute(
                    "UPDATE chat_threads SET updated_at = ? WHERE id = ? AND user_email = ?",
                    (now, thread_id, email),
                )
        return {
            "id": mid,
            "thread_id": thread_id,
            "role": role,
            "content": content,
            "proposals": proposals or [],
            "tool_trace": tool_trace or [],
            "model": model,
            "usage": usage or {},
            "created_at": now,
        }

    def record_usage(
        self,
        user_email: str,
        *,
        workflow: str,
        model: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cached_tokens: int = 0,
    ) -> None:
        email = user_email.strip().lower()
        in_tok = max(0, int(input_tokens or 0))
        out_tok = max(0, int(output_tokens or 0))
        cache_tok = max(0, int(cached_tokens or 0))
        total = in_tok + out_tok
        cost = estimate_cost_usd(model, in_tok, out_tok, cache_tok)
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO usage_events (
                    id, user_email, workflow, model,
                    input_tokens, output_tokens, cached_tokens, total_tokens, cost_usd, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (new_id("usg"), email, workflow, model, in_tok, out_tok, cache_tok, total, cost, utc_now()),
            )

    def get_monthly_usage(self, user_email: str | None = None) -> dict[str, Any]:
        month_prefix = datetime.now(UTC).strftime("%Y-%m") + "%"
        with self.connect() as conn:
            if user_email:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(total_tokens), 0) AS toks, COALESCE(SUM(cost_usd), 0.0) AS usd
                    FROM usage_events
                    WHERE user_email = ? AND created_at LIKE ?
                    """,
                    (user_email.strip().lower(), month_prefix),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(total_tokens), 0) AS toks, COALESCE(SUM(cost_usd), 0.0) AS usd
                    FROM usage_events
                    WHERE created_at LIKE ?
                    """,
                    (month_prefix,),
                ).fetchone()
        return {
            "total_tokens": int(row["toks"] or 0) if row else 0,
            "cost_usd": round(float(row["usd"] or 0.0), 4) if row else 0.0,
        }
