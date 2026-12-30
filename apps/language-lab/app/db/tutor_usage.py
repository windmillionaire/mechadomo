"""AI Tutor threads, messages, proposals, and API usage persistence mixin."""

from __future__ import annotations

import json
from typing import Any

from app.db.base import DatabaseBase
from app.db.schema import _json_loads, _new_id, current_month_prefix, estimate_cost_usd, utc_now


class TutorUsageMixin(DatabaseBase):
    """Tutor threads, chat messages, embedded proposal updates, and monthly usage accounting."""

    # ── AI Tutor Threads & Messages ──

    def list_threads(self, user_id: str, profile_id: str = "") -> list[dict[str, Any]]:
        with self.connect() as conn:
            if profile_id:
                rows = conn.execute(
                    """SELECT * FROM advisor_threads
                       WHERE user_id = ? AND (profile_id = ? OR profile_id = '')
                       ORDER BY updated_at DESC""",
                    (user_id, profile_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM advisor_threads WHERE user_id = ? ORDER BY updated_at DESC",
                    (user_id,),
                ).fetchall()
            return [dict(r) for r in rows]

    def create_thread(self, user_id: str, profile_id: str, title: str = "Language Tutor") -> dict[str, Any]:
        tid = _new_id("thr")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO advisor_threads (id, user_id, profile_id, title, conversation_id, created_at, updated_at)
                   VALUES (?, ?, ?, ?, '', ?, ?)""",
                (tid, user_id, profile_id, title.strip()[:100] or "Language Tutor", now, now),
            )
            row = conn.execute("SELECT * FROM advisor_threads WHERE id = ?", (tid,)).fetchone()
            assert row is not None
            return dict(row)

    def get_thread(self, user_id: str, thread_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_threads WHERE user_id = ? AND id = ?",
                (user_id, thread_id),
            ).fetchone()
            return dict(row) if row else None

    def update_thread(
        self,
        user_id: str,
        thread_id: str,
        *,
        title: str | None = None,
        conversation_id: str | None = None,
    ) -> None:
        updates: dict[str, Any] = {"updated_at": utc_now()}
        if title is not None:
            updates["title"] = title.strip()[:100]
        if conversation_id is not None:
            updates["conversation_id"] = conversation_id.strip()
        cols = ", ".join(f"{k} = ?" for k in updates)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE advisor_threads SET {cols} WHERE user_id = ? AND id = ?",
                (*updates.values(), user_id, thread_id),
            )

    def delete_thread(self, user_id: str, thread_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM advisor_threads WHERE user_id = ? AND id = ?",
                (user_id, thread_id),
            )
            return cur.rowcount > 0

    def list_messages(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT * FROM advisor_messages
                   WHERE user_id = ? AND thread_id = ?
                   ORDER BY created_at ASC""",
                (user_id, thread_id),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["proposals"] = _json_loads(d.pop("proposals_json", "[]"), [])
            d["steps"] = _json_loads(d.pop("steps_json", "[]"), [])
            out.append(d)
        return out

    def add_message(
        self,
        user_id: str,
        thread_id: str,
        *,
        role: str,
        content: str,
        proposals: list[dict[str, Any]] | None = None,
        steps: list[dict[str, Any]] | None = None,
        model: str = "",
        duration_seconds: float = 0.0,
    ) -> dict[str, Any]:
        mid = _new_id("msg")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO advisor_messages (
                    id, thread_id, user_id, role, content, proposals_json, steps_json,
                    model, duration_seconds, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    mid,
                    thread_id,
                    user_id,
                    role,
                    content,
                    json.dumps(proposals or [], ensure_ascii=False),
                    json.dumps(steps or [], ensure_ascii=False),
                    model,
                    round(float(duration_seconds or 0.0), 2),
                    now,
                ),
            )
            conn.execute(
                "UPDATE advisor_threads SET updated_at = ? WHERE id = ?",
                (now, thread_id),
            )
            row = conn.execute("SELECT * FROM advisor_messages WHERE id = ?", (mid,)).fetchone()
            assert row is not None
            d = dict(row)
            d["proposals"] = _json_loads(d.pop("proposals_json", "[]"), [])
            d["steps"] = _json_loads(d.pop("steps_json", "[]"), [])
            return d

    def update_message_proposals(self, user_id: str, message_id: str, proposals: list[dict[str, Any]]) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE advisor_messages SET proposals_json = ? WHERE user_id = ? AND id = ?",
                (json.dumps(proposals, ensure_ascii=False), user_id, message_id),
            )

    def find_proposal(
        self,
        user_id: str,
        proposal_id: str,
        *,
        message_id: str = "",
    ) -> tuple[str, list[dict[str, Any]], int] | None:
        pid = (proposal_id or "").strip()
        if not pid:
            return None
        with self.connect() as conn:
            if message_id:
                rows = conn.execute(
                    "SELECT id, proposals_json FROM advisor_messages WHERE user_id = ? AND id = ?",
                    (user_id, message_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    """SELECT id, proposals_json FROM advisor_messages
                       WHERE user_id = ? AND proposals_json LIKE ?
                       ORDER BY created_at DESC LIMIT 20""",
                    (user_id, f"%{pid}%"),
                ).fetchall()
        for row in rows:
            proposals = _json_loads(row["proposals_json"], [])
            if not isinstance(proposals, list):
                continue
            for idx, item in enumerate(proposals):
                if isinstance(item, dict) and str(item.get("id") or "") == pid:
                    return str(row["id"]), proposals, idx
        return None

    def replace_proposal(
        self,
        user_id: str,
        proposal_id: str,
        updated: dict[str, Any],
        *,
        message_id: str = "",
    ) -> bool:
        with self.transaction():
            found = self.find_proposal(user_id, proposal_id, message_id=message_id)
            if found is None:
                return False
            mid, proposals, idx = found
            proposals[idx] = updated
            self.update_message_proposals(user_id, mid, proposals)
            return True

    # ── Usage & Caps ──

    def log_usage(
        self,
        *,
        user_id: str,
        workflow: str,
        model: str,
        auth_mode: str = "api_key",
        input_tokens: int = 0,
        output_tokens: int = 0,
        cached_tokens: int = 0,
    ) -> None:
        est = estimate_cost_usd(model, input_tokens, output_tokens, cached_tokens)
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO usage_logs (
                    id, user_id, workflow, model, auth_mode, input_tokens, output_tokens,
                    cached_tokens, estimated_usd, month_key, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    _new_id("usg"),
                    user_id,
                    workflow,
                    model,
                    auth_mode,
                    int(input_tokens or 0),
                    int(output_tokens or 0),
                    int(cached_tokens or 0),
                    est,
                    current_month_prefix(),
                    utc_now(),
                ),
            )

    def get_monthly_usage(self, *, month_key: str | None = None, user_id: str | None = None) -> dict[str, Any]:
        mk = month_key or current_month_prefix()
        clauses = ["month_key = ?"]
        params: list[Any] = [mk]
        if user_id:
            clauses.append("user_id = ?")
            params.append(user_id)
        where = " AND ".join(clauses)
        with self.connect() as conn:
            tot = conn.execute(
                f"""SELECT COALESCE(SUM(input_tokens), 0) AS input_tokens,
                           COALESCE(SUM(output_tokens), 0) AS output_tokens,
                           COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                           COALESCE(SUM(estimated_usd), 0.0) AS estimated_usd,
                           COUNT(*) AS calls
                    FROM usage_logs WHERE {where}""",
                params,
            ).fetchone()
            by_wf = conn.execute(
                f"""SELECT workflow, model, COUNT(*) AS calls,
                           SUM(input_tokens + output_tokens) AS total_tokens,
                           ROUND(SUM(estimated_usd), 4) AS estimated_usd
                    FROM usage_logs WHERE {where}
                    GROUP BY workflow, model
                    ORDER BY total_tokens DESC""",
                params,
            ).fetchall()
        in_tok = int(tot["input_tokens"])
        out_tok = int(tot["output_tokens"])
        return {
            "month": mk,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "total_tokens": in_tok + out_tok,
            "cached_tokens": int(tot["cached_tokens"]),
            "estimated_usd": round(float(tot["estimated_usd"]), 4),
            "calls": int(tot["calls"]),
            "breakdown": [dict(r) for r in by_wf],
        }
