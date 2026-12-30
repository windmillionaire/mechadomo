"""AI Curator advisor thread, message, and proposal persistence for Picks."""

from __future__ import annotations

import json
from typing import Any

from app.db.schema import VALID_MEDIA, BasePicksDB, _json_loads, new_id, utc_now


class AdvisorMixin(BasePicksDB):
    """Advisor threads, messages, and persisted canonical proposal lookups/updates."""

    def list_advisor_threads(self, user_email: str, limit: int = 30) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM advisor_threads
                WHERE user_email = ?
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (user_email, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def create_advisor_thread(
        self,
        user_email: str,
        *,
        medium: str = "book",
        title: str = "Curator Chat",
    ) -> dict[str, Any]:
        tid = new_id("thr")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO advisor_threads (id, user_email, medium, title, conversation_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, '', ?, ?)
                """,
                (tid, user_email, medium if medium in VALID_MEDIA else "book", title[:120], now, now),
            )
            row = conn.execute("SELECT * FROM advisor_threads WHERE id = ?", (tid,)).fetchone()
            assert row is not None
            return dict(row)

    def get_advisor_thread(self, user_email: str, thread_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_threads WHERE id = ? AND user_email = ?",
                (thread_id, user_email),
            ).fetchone()
            if not row:
                return None
            msgs = conn.execute(
                "SELECT * FROM advisor_messages WHERE thread_id = ? ORDER BY created_at ASC",
                (thread_id,),
            ).fetchall()
        d = dict(row)
        d["messages"] = [
            {
                **dict(m),
                "proposals": _json_loads(m["proposals_json"], []),
                "steps": _json_loads(m["steps_json"], []),
            }
            for m in msgs
        ]
        return d

    def update_advisor_thread(
        self,
        user_email: str,
        thread_id: str,
        *,
        title: str | None = None,
        conversation_id: str | None = None,
    ) -> None:
        now = utc_now()
        with self.connect() as conn:
            if title is not None:
                conn.execute(
                    "UPDATE advisor_threads SET title = ?, updated_at = ? WHERE id = ? AND user_email = ?",
                    (title[:120], now, thread_id, user_email),
                )
            if conversation_id is not None:
                conn.execute(
                    "UPDATE advisor_threads SET conversation_id = ?, updated_at = ? WHERE id = ? AND user_email = ?",
                    (conversation_id[:200], now, thread_id, user_email),
                )

    def append_advisor_message(
        self,
        thread_id: str,
        *,
        role: str,
        content: str,
        proposals: list[dict[str, Any]] | None = None,
        steps: list[dict[str, Any]] | None = None,
        model_used: str = "",
    ) -> dict[str, Any]:
        mid = new_id("msg")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO advisor_messages (id, thread_id, role, content, proposals_json, steps_json, model_used, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    thread_id,
                    role,
                    content,
                    json.dumps(proposals or [], ensure_ascii=False),
                    json.dumps(steps or [], ensure_ascii=False),
                    model_used[:80],
                    now,
                ),
            )
            conn.execute("UPDATE advisor_threads SET updated_at = ? WHERE id = ?", (now, thread_id))
            row = conn.execute("SELECT * FROM advisor_messages WHERE id = ?", (mid,)).fetchone()
            assert row is not None
            d = dict(row)
            d["proposals"] = _json_loads(d.pop("proposals_json", "[]"), [])
            d["steps"] = _json_loads(d.pop("steps_json", "[]"), [])
            return d

    def delete_advisor_thread(self, user_email: str, thread_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM advisor_threads WHERE id = ? AND user_email = ?",
                (thread_id, user_email),
            )
            return cur.rowcount > 0

    def find_advisor_proposal(
        self,
        user_email: str,
        proposal_id: str,
    ) -> tuple[str, dict[str, Any]] | None:
        """Locate a persisted advisor proposal by ID for ``user_email``."""
        pid = (proposal_id or "").strip()
        if not pid:
            return None
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT m.id, m.proposals_json
                FROM advisor_messages m
                JOIN advisor_threads t ON t.id = m.thread_id
                WHERE t.user_email = ? AND m.proposals_json LIKE ?
                ORDER BY m.created_at DESC
                LIMIT 20
                """,
                (user_email, f"%{pid}%"),
            ).fetchall()
        for row in rows:
            proposals = _json_loads(row["proposals_json"], [])
            for item in proposals:
                if isinstance(item, dict) and str(item.get("id") or "") == pid:
                    return str(row["id"]), item
        return None

    def replace_advisor_proposal(
        self,
        user_email: str,
        proposal_id: str,
        updated: dict[str, Any],
    ) -> bool:
        """Persist updated proposal envelope state (applied/dismissed/undone/failed) on its message."""
        pid = (proposal_id or "").strip()
        if not pid:
            return False
        with self.transaction() as conn:
            rows = conn.execute(
                """
                SELECT m.id, m.proposals_json
                FROM advisor_messages m
                JOIN advisor_threads t ON t.id = m.thread_id
                WHERE t.user_email = ? AND m.proposals_json LIKE ?
                ORDER BY m.created_at DESC
                LIMIT 20
                """,
                (user_email, f"%{pid}%"),
            ).fetchall()
            for row in rows:
                proposals = _json_loads(row["proposals_json"], [])
                changed = False
                for idx, item in enumerate(proposals):
                    if isinstance(item, dict) and str(item.get("id") or "") == pid:
                        proposals[idx] = dict(updated)
                        changed = True
                        break
                if changed:
                    conn.execute(
                        "UPDATE advisor_messages SET proposals_json = ? WHERE id = ?",
                        (json.dumps(proposals, ensure_ascii=False), row["id"]),
                    )
                    return True
        return False
