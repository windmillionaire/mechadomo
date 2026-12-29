"""Market data cache, AI Advisor chat threads/messages/proposals, and AI usage logs."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from app.db.base import BasePortfolioDB
from app.db.schema import new_id, utc_now


class MarketChatMixin(BasePortfolioDB):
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

    # ── Chat Threads, Messages, Proposals & Usage ─────────────────────────────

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
                d = dict(r)
                first_msg = str(d.pop("first_user_msg") or "").strip().splitlines()[0] if d.get("first_user_msg") else ""
                if d.get("title") in {"", "Portfolio Advisor"} and first_msg:
                    d["display_title"] = (first_msg[:50] + "…") if len(first_msg) > 50 else first_msg
                else:
                    d["display_title"] = d.get("title") or "New Thread"
                d["message_count"] = int(d.get("message_count") or 0)
                out.append(d)
            return out

    def get_chat_thread(self, user_id: str, thread_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM chat_threads WHERE id = ? AND user_id = ?",
                (thread_id, user_id),
            ).fetchone()
            return dict(row) if row else None

    def delete_chat_thread(self, user_id: str, thread_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM chat_threads WHERE id = ? AND user_id = ?",
                (thread_id, user_id),
            )
            return cur.rowcount > 0

    def get_or_create_default_thread(self, user_id: str) -> dict[str, Any]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM chat_threads WHERE user_id = ? ORDER BY updated_at DESC LIMIT 1",
                (user_id,),
            ).fetchone()
            if row:
                return dict(row)
            now = utc_now()
            tid = new_id("thr")
            conn.execute(
                """
                INSERT INTO chat_threads (id, user_id, title, agy_conversation_id, created_at, updated_at)
                VALUES (?, ?, 'Portfolio Advisor', '', ?, ?)
                """,
                (tid, user_id, now, now),
            )
            return dict(conn.execute("SELECT * FROM chat_threads WHERE id = ?", (tid,)).fetchone())

    def reset_chat_thread(self, user_id: str) -> dict[str, Any]:
        now = utc_now()
        tid = new_id("thr")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO chat_threads (id, user_id, title, agy_conversation_id, created_at, updated_at)
                VALUES (?, ?, 'New Thread', '', ?, ?)
                """,
                (tid, user_id, now, now),
            )
            return dict(conn.execute("SELECT * FROM chat_threads WHERE id = ?", (tid,)).fetchone())

    def update_thread_conversation_id(self, user_id: str, thread_id: str, conversation_id: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE chat_threads SET agy_conversation_id = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (conversation_id, utc_now(), thread_id, user_id),
            )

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
        now = utc_now()
        mid = new_id("msg")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO chat_messages (id, thread_id, user_id, role, content, steps_json, context_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (mid, thread_id, user_id, role, content, json.dumps(steps or []), json.dumps(context or {}), now),
            )
            # Auto-title new threads from the first user message
            if role == "user" and content.strip():
                trow = conn.execute(
                    "SELECT title FROM chat_threads WHERE id = ? AND user_id = ?", (thread_id, user_id)
                ).fetchone()
                if trow and trow["title"] in {"", "Portfolio Advisor", "New Thread"}:
                    first_line = content.strip().splitlines()[0].strip()
                    auto_title = (first_line[:52] + "…") if len(first_line) > 52 else first_line
                    conn.execute(
                        "UPDATE chat_threads SET title = ?, updated_at = ? WHERE id = ?",
                        (auto_title or "Portfolio Advisor", now, thread_id),
                    )
                else:
                    conn.execute("UPDATE chat_threads SET updated_at = ? WHERE id = ?", (now, thread_id))
            else:
                conn.execute("UPDATE chat_threads SET updated_at = ? WHERE id = ?", (now, thread_id))
            row = dict(conn.execute("SELECT * FROM chat_messages WHERE id = ?", (mid,)).fetchone())
            row["steps"] = json.loads(row.pop("steps_json") or "[]")
            row["context"] = json.loads(row.pop("context_json") or "{}")
            return row

    @staticmethod
    def _hydrate_chat_proposal(raw: dict[str, Any]) -> dict[str, Any]:
        d = dict(raw)
        d["payload"] = json.loads(d.pop("payload_json") or "{}")
        undo_raw = d.pop("undo_payload_json", "") or ""
        try:
            d["undo_payload"] = json.loads(undo_raw) if undo_raw else None
        except json.JSONDecodeError:
            d["undo_payload"] = None
        meta_raw = d.pop("meta_json", "") or "{}"
        try:
            meta = json.loads(meta_raw)
            d["meta"] = meta if isinstance(meta, dict) else {}
        except json.JSONDecodeError:
            d["meta"] = {}
        d["action"] = str(d.get("proposal_type") or "")
        return d

    def list_chat_messages(self, user_id: str, thread_id: str, limit: int = 80) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT * FROM chat_messages
                WHERE thread_id = ? AND user_id = ?
                ORDER BY created_at ASC LIMIT ?
                """,
                (thread_id, user_id, limit),
            ).fetchall()
            proposals = conn.execute(
                "SELECT * FROM chat_proposals WHERE thread_id = ? AND user_id = ? ORDER BY created_at ASC",
                (thread_id, user_id),
            ).fetchall()
            props_by_msg: dict[str, list[dict[str, Any]]] = {}
            for p in proposals:
                pd = self._hydrate_chat_proposal(dict(p))
                props_by_msg.setdefault(pd["message_id"], []).append(pd)
            out = []
            for r in rows:
                d = dict(r)
                d["steps"] = json.loads(d.pop("steps_json") or "[]")
                d["context"] = json.loads(d.pop("context_json") or "{}")
                d["proposals"] = props_by_msg.get(d["id"], [])
                out.append(d)
            return out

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
        pid = new_id("prp")
        resolved_type = (proposal_type or action or "").strip()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO chat_proposals (
                    id, thread_id, message_id, user_id, proposal_type, title, summary,
                    payload_json, undo_payload_json, meta_json, status, created_at, applied_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', ?, 'pending', ?, '')
                """,
                (
                    pid,
                    thread_id,
                    message_id,
                    user_id,
                    resolved_type,
                    title,
                    summary,
                    json.dumps(payload),
                    json.dumps(meta or {}),
                    now,
                ),
            )
            row = dict(conn.execute("SELECT * FROM chat_proposals WHERE id = ?", (pid,)).fetchone())
            return self._hydrate_chat_proposal(row)

    def get_chat_proposal(self, user_id: str, proposal_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM chat_proposals WHERE id = ? AND user_id = ?", (proposal_id, user_id)
            ).fetchone()
            if not row:
                return None
            return self._hydrate_chat_proposal(dict(row))

    def mark_chat_proposal(self, user_id: str, proposal_id: str, status: str) -> dict[str, Any] | None:
        now = utc_now() if status == "applied" else ""
        with self._conn() as conn:
            conn.execute(
                "UPDATE chat_proposals SET status = ?, applied_at = ? WHERE id = ? AND user_id = ?",
                (status, now, proposal_id, user_id),
            )
        return self.get_chat_proposal(user_id, proposal_id)

    def update_chat_proposal_envelope(
        self, user_id: str, proposal_id: str, envelope: dict[str, Any]
    ) -> dict[str, Any] | None:
        status = str(envelope.get("status") or "pending")
        applied_at = str(envelope.get("applied_at") or "")
        undo_payload = envelope.get("undo_payload")
        undo_json = json.dumps(undo_payload) if undo_payload is not None else ""
        meta = envelope.get("meta") if isinstance(envelope.get("meta"), dict) else {}
        with self._conn() as conn:
            cur = conn.execute(
                """
                UPDATE chat_proposals
                SET status = ?, applied_at = ?, undo_payload_json = ?, meta_json = ?
                WHERE id = ? AND user_id = ?
                """,
                (status, applied_at, undo_json, json.dumps(meta), proposal_id, user_id),
            )
            if cur.rowcount <= 0:
                return None
        return self.get_chat_proposal(user_id, proposal_id)

    @staticmethod
    def _estimate_cost_usd(usage: dict[str, Any], model: str) -> float:
        inp = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
        out = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
        cached = int(usage.get("cached_tokens") or 0)
        uncached = max(0, inp - cached)
        low_m = (model or "").lower()
        if "neon" in low_m or "pro" in low_m:
            return round((uncached * 1.25 + cached * 0.3125 + out * 10.0) / 1_000_000.0, 6)
        return round((uncached * 0.30 + cached * 0.075 + out * 2.50) / 1_000_000.0, 6)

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
        inp = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
        out = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
        cached = int(usage.get("cached_tokens") or 0)
        tot = int(usage.get("total_tokens") or (inp + out))
        if cost_usd is not None:
            est_cost = float(cost_usd)
        elif usage.get("cost_usd") is not None:
            est_cost = float(usage["cost_usd"])
        else:
            est_cost = self._estimate_cost_usd(usage, model)
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO usage_logs (
                    id, user_id, email, user_role, auth_mode, workflow, model,
                    input_tokens, output_tokens, cached_tokens, total_tokens,
                    cost_usd, duration_seconds, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id("usg"),
                    user_id,
                    email,
                    user_role,
                    auth_mode,
                    workflow,
                    model,
                    inp,
                    out,
                    cached,
                    tot,
                    round(max(0.0, est_cost), 6),
                    round(float(duration_seconds), 2),
                    utc_now(),
                ),
            )

    def monthly_usage(self, user_id: str | None = None) -> dict[str, Any]:
        prefix = datetime.now(UTC).strftime("%Y-%m")
        with self._conn() as conn:
            if user_id:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(total_tokens), 0) AS total_tokens,
                           COALESCE(SUM(cost_usd), 0.0) AS total_cost_usd
                    FROM usage_logs WHERE user_id = ? AND created_at LIKE ?
                    """,
                    (user_id, f"{prefix}%"),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(total_tokens), 0) AS total_tokens,
                           COALESCE(SUM(cost_usd), 0.0) AS total_cost_usd
                    FROM usage_logs WHERE created_at LIKE ?
                    """,
                    (f"{prefix}%",),
                ).fetchone()
            return {
                "total_tokens": int(row["total_tokens"] or 0),
                "total_cost_usd": round(float(row["total_cost_usd"] or 0.0), 6),
            }

    def monthly_token_usage(self, user_id: str) -> int:
        return int(self.monthly_usage(user_id)["total_tokens"])
