"""AI Guide drawer threads, messages, and persisted proposal state."""

from __future__ import annotations

import json
from typing import Any

from app.db.schema import BaseDatabase, _loads_json, new_id, utc_now_iso
from toolbox_core.proposals import extract_proposals_from_text, normalize_proposal


class AdvisorMixin(BaseDatabase):
    def list_advisor_threads(self, user_id: str, *, lesson_id: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if lesson_id:
                rows = conn.execute(
                    """SELECT * FROM advisor_threads
                       WHERE user_id = ? AND (lesson_id = ? OR lesson_id IS NULL)
                       ORDER BY updated_at DESC LIMIT 30""",
                    (user_id, lesson_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM advisor_threads WHERE user_id = ? ORDER BY updated_at DESC LIMIT 30",
                    (user_id,),
                ).fetchall()
        return [dict(r) for r in rows]

    def create_advisor_thread(
        self,
        user_id: str,
        *,
        lesson_id: str | None = None,
        title: str = "Curiosity Guide",
        model: str = "",
    ) -> dict[str, Any]:
        tid = new_id("thr")
        now = utc_now_iso()
        with self.connect() as conn:
            if lesson_id:
                ok = conn.execute(
                    "SELECT id FROM lessons WHERE id = ? AND user_id = ?",
                    (lesson_id, user_id),
                ).fetchone()
                if not ok:
                    lesson_id = None
            conn.execute(
                """INSERT INTO advisor_threads
                   (id, user_id, lesson_id, title, conversation_id, model, created_at, updated_at)
                   VALUES (?, ?, ?, ?, '', ?, ?, ?)""",
                (tid, user_id, lesson_id, title.strip()[:120] or "Curiosity Guide", model[:80], now, now),
            )
            row = conn.execute("SELECT * FROM advisor_threads WHERE id = ?", (tid,)).fetchone()
        return dict(row)

    def get_advisor_thread(self, user_id: str, thread_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_threads WHERE id = ? AND user_id = ?",
                (thread_id, user_id),
            ).fetchone()
            if not row:
                return None
            msgs = conn.execute(
                "SELECT * FROM advisor_messages WHERE thread_id = ? ORDER BY created_at ASC",
                (thread_id,),
            ).fetchall()
        out = dict(row)
        messages: list[dict[str, Any]] = []
        for m in msgs:
            content = str(m["content"])
            stored_props = _loads_json(m["proposals_json"], []) if "proposals_json" in m.keys() else []
            proposals: list[dict[str, Any]] = []
            for p in stored_props if isinstance(stored_props, list) else []:
                if isinstance(p, dict):
                    try:
                        proposals.append(normalize_proposal(p))
                    except Exception:
                        continue
            # Cleanly migrate legacy raw learn-proposal markdown fences on read
            if str(m["role"]) == "assistant" and not proposals and "```learn-proposal" in content.lower():
                clean_content, extracted, _malformed = extract_proposals_from_text(content, "learn-proposal")
                content = clean_content
                proposals = extracted
            messages.append(
                {
                    "id": str(m["id"]),
                    "role": str(m["role"]),
                    "content": content,
                    "proposals": proposals,
                    "steps": _loads_json(m["steps_json"], []),
                    "model": str(m["model"] or ""),
                    "created_at": str(m["created_at"]),
                }
            )
        out["messages"] = messages
        return out

    def update_advisor_thread(
        self,
        user_id: str,
        thread_id: str,
        *,
        conversation_id: str | None = None,
        title: str | None = None,
        model: str | None = None,
    ) -> None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_threads WHERE id = ? AND user_id = ?",
                (thread_id, user_id),
            ).fetchone()
            if not row:
                return
            conn.execute(
                """UPDATE advisor_threads
                   SET conversation_id = ?, title = ?, model = ?, updated_at = ?
                   WHERE id = ? AND user_id = ?""",
                (
                    row["conversation_id"] if conversation_id is None else conversation_id,
                    row["title"] if title is None else title[:120],
                    row["model"] if model is None else model[:80],
                    utc_now_iso(),
                    thread_id,
                    user_id,
                ),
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
        mid = new_id("msg")
        now = utc_now_iso()
        clean_props = list(proposals or [])
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO advisor_messages
                   (id, thread_id, user_id, role, content, proposals_json, steps_json, model, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    mid,
                    thread_id,
                    user_id,
                    role,
                    content,
                    json.dumps(clean_props, ensure_ascii=False),
                    json.dumps(steps or [], ensure_ascii=False),
                    model[:80],
                    now,
                ),
            )
            conn.execute(
                "UPDATE advisor_threads SET updated_at = ? WHERE id = ? AND user_id = ?",
                (now, thread_id, user_id),
            )
        return {
            "id": mid,
            "role": role,
            "content": content,
            "proposals": clean_props,
            "steps": steps or [],
            "model": model,
            "created_at": now,
        }

    def find_advisor_proposal(
        self,
        user_id: str,
        proposal_id: str,
    ) -> tuple[str, dict[str, Any]] | None:
        pid = str(proposal_id or "").strip()
        if not pid:
            return None
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT id, proposals_json FROM advisor_messages
                   WHERE user_id = ? AND role = 'assistant' AND proposals_json != '[]'
                   ORDER BY created_at DESC LIMIT 200""",
                (user_id,),
            ).fetchall()
        for row in rows:
            props = _loads_json(row["proposals_json"], [])
            if not isinstance(props, list):
                continue
            for item in props:
                if isinstance(item, dict) and str(item.get("id") or "") == pid:
                    try:
                        return str(row["id"]), normalize_proposal(item)
                    except Exception:
                        return str(row["id"]), dict(item)
        return None

    def replace_advisor_proposal(
        self,
        user_id: str,
        proposal_id: str,
        updated_proposal: dict[str, Any],
    ) -> bool:
        pid = str(proposal_id or "").strip()
        if not pid:
            return False
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT id, proposals_json FROM advisor_messages
                   WHERE user_id = ? AND role = 'assistant' AND proposals_json != '[]'
                   ORDER BY created_at DESC LIMIT 200""",
                (user_id,),
            ).fetchall()
            for row in rows:
                props = _loads_json(row["proposals_json"], [])
                if not isinstance(props, list):
                    continue
                replaced = False
                for idx, item in enumerate(props):
                    if isinstance(item, dict) and str(item.get("id") or "") == pid:
                        props[idx] = dict(updated_proposal)
                        replaced = True
                        break
                if replaced:
                    conn.execute(
                        "UPDATE advisor_messages SET proposals_json = ? WHERE id = ? AND user_id = ?",
                        (json.dumps(props, ensure_ascii=False), str(row["id"]), user_id),
                    )
                    return True
        return False

    def delete_advisor_thread(self, user_id: str, thread_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM advisor_threads WHERE id = ? AND user_id = ?",
                (thread_id, user_id),
            )
        return cur.rowcount > 0
