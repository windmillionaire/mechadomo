from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from app.db.schema import BaseDatabase, new_id, utc_now


class AdvisorMixin(BaseDatabase):
    """Chat threads, messages, proposals with undo state, and AI usage tracking."""

    def list_chat_threads(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT t.*,
                       (SELECT COUNT(*) FROM chat_messages m WHERE m.thread_id = t.id) AS message_count
                FROM chat_threads t
                WHERE t.user_id = ?
                ORDER BY t.updated_at DESC
                """,
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_or_create_active_thread(self, user_id: str, thread_id: str = "") -> dict[str, Any]:
        with self._conn() as conn:
            if thread_id:
                row = conn.execute(
                    "SELECT * FROM chat_threads WHERE id = ? AND user_id = ?", (thread_id, user_id)
                ).fetchone()
                if row:
                    return dict(row)
            row = conn.execute(
                "SELECT * FROM chat_threads WHERE user_id = ? ORDER BY updated_at DESC LIMIT 1",
                (user_id,),
            ).fetchone()
            if row:
                return dict(row)
            now = utc_now()
            tid = new_id("thr")
            conn.execute(
                "INSERT INTO chat_threads (id, user_id, title, agy_conversation_id, created_at, updated_at) VALUES (?, ?, 'Finance Advisor', '', ?, ?)",
                (tid, user_id, now, now),
            )
            return dict(conn.execute("SELECT * FROM chat_threads WHERE id = ?", (tid,)).fetchone())

    def create_chat_thread(self, user_id: str, title: str = "Finance Advisor") -> dict[str, Any]:
        now = utc_now()
        tid = new_id("thr")
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO chat_threads (id, user_id, title, agy_conversation_id, created_at, updated_at) VALUES (?, ?, ?, '', ?, ?)",
                (tid, user_id, title.strip()[:120] or "Finance Advisor", now, now),
            )
            return dict(conn.execute("SELECT * FROM chat_threads WHERE id = ?", (tid,)).fetchone())

    def update_chat_thread(
        self,
        user_id: str,
        thread_id: str,
        *,
        title: str | None = None,
        agy_conversation_id: str | None = None,
    ) -> None:
        fields: dict[str, Any] = {"updated_at": utc_now()}
        if title is not None:
            fields["title"] = title.strip()[:120] or "Finance Advisor"
        if agy_conversation_id is not None:
            fields["agy_conversation_id"] = agy_conversation_id
        with self._conn() as conn:
            cols = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(
                f"UPDATE chat_threads SET {cols} WHERE id = ? AND user_id = ?",
                [*fields.values(), thread_id, user_id],
            )

    def delete_chat_thread(self, user_id: str, thread_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM chat_threads WHERE id = ? AND user_id = ?", (thread_id, user_id))
            return cur.rowcount > 0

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
            conn.execute("UPDATE chat_threads SET updated_at = ? WHERE id = ?", (now, thread_id))
            row = conn.execute("SELECT * FROM chat_messages WHERE id = ?", (mid,)).fetchone()
            return self._hydrate_message(dict(row))

    @staticmethod
    def _hydrate_message(d: dict[str, Any]) -> dict[str, Any]:
        try:
            d["steps"] = json.loads(d.pop("steps_json") or "[]")
        except json.JSONDecodeError:
            d["steps"] = []
        try:
            d["context"] = json.loads(d.pop("context_json") or "{}")
        except json.JSONDecodeError:
            d["context"] = {}
        return d

    @staticmethod
    def _hydrate_proposal(d: dict[str, Any]) -> dict[str, Any]:
        raw_payload = d.pop("payload_json", "{}")
        try:
            d["payload"] = json.loads(raw_payload or "{}")
        except json.JSONDecodeError:
            d["payload"] = {}
        raw_undo = d.pop("undo_payload_json", "")
        if raw_undo:
            try:
                parsed_undo = json.loads(raw_undo)
                d["undo_payload"] = parsed_undo if isinstance(parsed_undo, dict) else None
            except json.JSONDecodeError:
                d["undo_payload"] = None
        else:
            d["undo_payload"] = None
        raw_meta = d.pop("meta_json", "{}")
        try:
            parsed_meta = json.loads(raw_meta or "{}")
            d["meta"] = parsed_meta if isinstance(parsed_meta, dict) else {}
        except json.JSONDecodeError:
            d["meta"] = {}
        action = str(d.get("proposal_type") or d.get("action") or "").strip()
        d["proposal_type"] = action
        d["action"] = action
        status = str(d.get("status") or "pending").strip().lower()
        d["status"] = status
        d["state"] = "ready" if status == "pending" else status
        return d

    def list_chat_messages(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_messages WHERE user_id = ? AND thread_id = ? ORDER BY created_at ASC",
                (user_id, thread_id),
            ).fetchall()
            msgs = [self._hydrate_message(dict(r)) for r in rows]
            props = conn.execute(
                "SELECT * FROM chat_proposals WHERE user_id = ? AND thread_id = ? ORDER BY created_at ASC",
                (user_id, thread_id),
            ).fetchall()
            by_msg: dict[str, list[dict[str, Any]]] = {}
            for p in props:
                pd = self._hydrate_proposal(dict(p))
                by_msg.setdefault(pd["message_id"], []).append(pd)
            for m in msgs:
                m["proposals"] = by_msg.get(m["id"], [])
            return msgs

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
        pid = new_id("prp")
        resolved_type = (action or proposal_type or "").strip()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO chat_proposals (
                    id, thread_id, message_id, user_id, proposal_type, title, summary,
                    payload_json, undo_payload_json, meta_json, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', ?, 'pending', ?)
                """,
                (
                    pid,
                    thread_id,
                    message_id,
                    user_id,
                    resolved_type,
                    title[:140],
                    summary[:400],
                    json.dumps(payload),
                    json.dumps(meta or {}),
                    now,
                ),
            )
            row = dict(conn.execute("SELECT * FROM chat_proposals WHERE id = ?", (pid,)).fetchone())
            return self._hydrate_proposal(row)

    def get_chat_proposal(self, user_id: str, proposal_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM chat_proposals WHERE id = ? AND user_id = ?", (proposal_id, user_id)
            ).fetchone()
            if not row:
                return None
            return self._hydrate_proposal(dict(row))

    def update_proposal_status(self, user_id: str, proposal_id: str, status: str) -> dict[str, Any] | None:
        now = utc_now()
        applied_at = now if status == "applied" else ""
        with self._conn() as conn:
            conn.execute(
                "UPDATE chat_proposals SET status = ?, applied_at = ? WHERE id = ? AND user_id = ?",
                (status, applied_at, proposal_id, user_id),
            )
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
        with self._conn() as conn:
            cur = conn.execute(
                "SELECT applied_at, undo_payload_json, meta_json FROM chat_proposals WHERE id = ? AND user_id = ?",
                (proposal_id, user_id),
            ).fetchone()
            if not cur:
                return None
            next_applied_at = cur["applied_at"] if applied_at is None else str(applied_at or "")
            next_undo_json = (
                cur["undo_payload_json"]
                if undo_payload is None
                else (json.dumps(undo_payload) if undo_payload else "")
            )
            next_meta_json = cur["meta_json"] if meta is None else json.dumps(meta)
            conn.execute(
                """
                UPDATE chat_proposals
                SET status = ?, applied_at = ?, undo_payload_json = ?, meta_json = ?
                WHERE id = ? AND user_id = ?
                """,
                (status, next_applied_at, next_undo_json, next_meta_json, proposal_id, user_id),
            )
        return self.get_chat_proposal(user_id, proposal_id)

    @staticmethod
    def _estimate_cost_usd(input_tokens: int, output_tokens: int, cached_tokens: int, model: str) -> float:
        inp = max(0, int(input_tokens))
        out = max(0, int(output_tokens))
        cached = max(0, int(cached_tokens))
        uncached = max(0, inp - cached)
        low_m = (model or "").lower()
        if "neon" in low_m or "pro" in low_m:
            return round((uncached * 1.25 + cached * 0.3125 + out * 10.0) / 1_000_000.0, 6)
        return round((uncached * 0.30 + cached * 0.075 + out * 2.50) / 1_000_000.0, 6)

    def record_usage(
        self,
        *,
        user_id: str,
        email: str,
        user_role: str,
        auth_mode: str,
        workflow: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cached_tokens: int,
        duration_seconds: float,
        cost_usd: float | None = None,
    ) -> None:
        now = utc_now()
        total = max(0, int(input_tokens)) + max(0, int(output_tokens))
        est_cost = (
            float(cost_usd)
            if cost_usd is not None
            else self._estimate_cost_usd(input_tokens, output_tokens, cached_tokens, model)
        )
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO usage_logs (
                    id, user_id, email, user_role, auth_mode, workflow, model,
                    input_tokens, output_tokens, cached_tokens, total_tokens, cost_usd, duration_seconds, created_at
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
                    int(input_tokens),
                    int(output_tokens),
                    int(cached_tokens),
                    total,
                    round(max(0.0, est_cost), 6),
                    round(float(duration_seconds), 2),
                    now,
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
