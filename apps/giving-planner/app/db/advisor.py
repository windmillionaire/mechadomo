"""AI Giving Advisor threads, messages, proposals, and usage ledger persistence."""

from __future__ import annotations

import json
from typing import Any

from app.db.ledger import LedgerMixin
from app.db.schema import current_month_prefix, new_id, utc_now_iso


class AdvisorMixin(LedgerMixin):
    def list_advisor_threads(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT t.*, (SELECT COUNT(*) FROM advisor_messages m WHERE m.thread_id = t.id) AS message_count
                FROM advisor_threads t
                WHERE t.user_id = ?
                ORDER BY t.updated_at DESC
                """,
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def create_advisor_thread(self, user_id: str, title: str = "New Giving Audit") -> dict[str, Any]:
        tid = new_id("thr")
        now = utc_now_iso()
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO advisor_threads (id, user_id, title, conversation_id, created_at, updated_at) VALUES (?, ?, ?, '', ?, ?)",
                (tid, user_id, title.strip()[:120] or "New Giving Audit", now, now),
            )
            row = dict(conn.execute("SELECT * FROM advisor_threads WHERE id = ?", (tid,)).fetchone())
            row["message_count"] = 0
            return row

    def get_advisor_thread(self, user_id: str, thread_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_threads WHERE id = ? AND user_id = ?", (thread_id, user_id)
            ).fetchone()
            if not row:
                return None
            thread = dict(row)
            msgs = []
            for m in conn.execute(
                "SELECT * FROM advisor_messages WHERE thread_id = ? ORDER BY created_at ASC",
                (thread_id,),
            ).fetchall():
                d = dict(m)
                try:
                    d["tool_steps"] = json.loads(d.get("tool_steps_json") or "[]")
                except json.JSONDecodeError:
                    d["tool_steps"] = []
                try:
                    d["proposals"] = json.loads(d.get("proposals_json") or "[]")
                except json.JSONDecodeError:
                    d["proposals"] = []
                msgs.append(d)
            thread["messages"] = msgs
            return thread

    def update_advisor_thread(
        self, user_id: str, thread_id: str, *, title: str | None = None, conversation_id: str | None = None
    ) -> None:
        now = utc_now_iso()
        with self._conn() as conn:
            if title is not None:
                conn.execute(
                    "UPDATE advisor_threads SET title = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                    (title.strip()[:120], now, thread_id, user_id),
                )
            if conversation_id is not None:
                conn.execute(
                    "UPDATE advisor_threads SET conversation_id = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                    (conversation_id.strip(), now, thread_id, user_id),
                )

    def delete_advisor_thread(self, user_id: str, thread_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM advisor_threads WHERE id = ? AND user_id = ?", (thread_id, user_id)
            )
            return cur.rowcount > 0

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
        mid = new_id("msg")
        now = utc_now_iso()
        stamped_props = []
        for idx, p in enumerate(proposals or []):
            stamped = dict(p)
            stamped.setdefault("id", f"{mid}_p{idx}")
            stamped.setdefault("status", "pending")
            stamped_props.append(stamped)
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO advisor_messages
                (id, thread_id, role, content, model, effort, tool_steps_json, proposals_json,
                 input_tokens, output_tokens, cached_tokens, cost_usd, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    thread_id,
                    role,
                    content,
                    model,
                    effort,
                    json.dumps(tool_steps or []),
                    json.dumps(stamped_props),
                    int(input_tokens),
                    int(output_tokens),
                    int(cached_tokens),
                    float(cost_usd),
                    now,
                ),
            )
            conn.execute("UPDATE advisor_threads SET updated_at = ? WHERE id = ?", (now, thread_id))
            row = dict(conn.execute("SELECT * FROM advisor_messages WHERE id = ?", (mid,)).fetchone())
            row["tool_steps"] = tool_steps or []
            row["proposals"] = stamped_props
            return row

    def find_proposal(self, user_id: str, proposal_id: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT m.* FROM advisor_messages m
                JOIN advisor_threads t ON t.id = m.thread_id
                WHERE t.user_id = ? AND m.proposals_json LIKE ?
                """,
                (user_id, f"%{proposal_id}%"),
            ).fetchall()
            for r in rows:
                try:
                    props = json.loads(r["proposals_json"] or "[]")
                except json.JSONDecodeError:
                    continue
                for p in props:
                    if p.get("id") == proposal_id:
                        return dict(r), p
        return None

    def set_proposal_status(self, user_id: str, proposal_id: str, status: str, result_note: str = "") -> bool:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT m.id, m.proposals_json FROM advisor_messages m
                JOIN advisor_threads t ON t.id = m.thread_id
                WHERE t.user_id = ? AND m.proposals_json LIKE ?
                """,
                (user_id, f"%{proposal_id}%"),
            ).fetchall()
            for r in rows:
                try:
                    props = json.loads(r["proposals_json"] or "[]")
                except json.JSONDecodeError:
                    continue
                changed = False
                for p in props:
                    if p.get("id") == proposal_id:
                        p["status"] = status
                        if result_note:
                            p["result_note"] = result_note
                        changed = True
                if changed:
                    conn.execute(
                        "UPDATE advisor_messages SET proposals_json = ? WHERE id = ?",
                        (json.dumps(props), r["id"]),
                    )
                    return True
        return False

    def replace_proposal(self, user_id: str, proposal_id: str, updated_proposal: dict[str, Any]) -> bool:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT m.id, m.proposals_json FROM advisor_messages m
                JOIN advisor_threads t ON t.id = m.thread_id
                WHERE t.user_id = ? AND m.proposals_json LIKE ?
                """,
                (user_id, f"%{proposal_id}%"),
            ).fetchall()
            for r in rows:
                try:
                    props = json.loads(r["proposals_json"] or "[]")
                except json.JSONDecodeError:
                    continue
                changed = False
                for idx, p in enumerate(props):
                    if p.get("id") == proposal_id:
                        merged = dict(updated_proposal)
                        merged["id"] = proposal_id
                        props[idx] = merged
                        changed = True
                if changed:
                    conn.execute(
                        "UPDATE advisor_messages SET proposals_json = ? WHERE id = ?",
                        (json.dumps(props), r["id"]),
                    )
                    return True
        return False

    def record_usage(
        self,
        user_id: str,
        *,
        model: str,
        auth_mode: str,
        input_tokens: int,
        output_tokens: int,
        cached_tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO usage_ledger
                (id, user_id, month_key, model, auth_mode, input_tokens, output_tokens, cached_tokens, cost_usd, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id("usg"),
                    user_id,
                    current_month_prefix(),
                    model,
                    auth_mode,
                    int(input_tokens),
                    int(output_tokens),
                    int(cached_tokens),
                    float(cost_usd),
                    utc_now_iso(),
                ),
            )

    def get_monthly_usage(self, user_id: str | None = None, month_key: str | None = None) -> dict[str, Any]:
        mk = month_key or current_month_prefix()
        with self._conn() as conn:
            if user_id:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(input_tokens + output_tokens), 0) AS total_tokens,
                           COALESCE(SUM(cost_usd), 0.0) AS total_cost_usd
                    FROM usage_ledger WHERE user_id = ? AND month_key = ?
                    """,
                    (user_id, mk),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(input_tokens + output_tokens), 0) AS total_tokens,
                           COALESCE(SUM(cost_usd), 0.0) AS total_cost_usd
                    FROM usage_ledger WHERE month_key = ?
                    """,
                    (mk,),
                ).fetchone()
            cost = round(float(row["total_cost_usd"] or 0.0), 4)
            return {
                "month_key": mk,
                "total_tokens": int(row["total_tokens"] or 0),
                "total_cost_usd": cost,
                "cost_usd": cost,
            }
