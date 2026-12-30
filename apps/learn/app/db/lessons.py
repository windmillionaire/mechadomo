"""Lessons, sections, inline expansions, media assets, and quick quizzes persistence."""

from __future__ import annotations

import json
from typing import Any

from app.db.schema import BaseDatabase, _loads_json, new_id, utc_now_iso


class LessonsMixin(BaseDatabase):
    def create_lesson(
        self,
        user_id: str,
        *,
        domain_key: str,
        domain_name: str,
        title: str,
        subtitle: str = "",
        hook: str = "",
        connections: str = "",
        key_takeaways: list[str] | None = None,
        threads: list[dict[str, Any]] | None = None,
        sections: list[dict[str, Any]] | None = None,
        parent_lesson_id: str | None = None,
        parent_section_id: str = "",
        depth_mode: str = "standard",
        model_used: str = "",
    ) -> dict[str, Any]:
        lid = new_id("lsn")
        now = utc_now_iso()
        root_lesson_id = lid
        depth_level = 0

        with self.connect() as conn:
            if parent_lesson_id:
                parent = conn.execute(
                    "SELECT id, root_lesson_id, depth_level FROM lessons WHERE id = ? AND user_id = ?",
                    (parent_lesson_id, user_id),
                ).fetchone()
                if parent:
                    root_lesson_id = str(parent["root_lesson_id"] or parent["id"])
                    depth_level = int(parent["depth_level"] or 0) + 1
                else:
                    parent_lesson_id = None

            conn.execute(
                """INSERT INTO lessons (
                    id, user_id, domain_key, domain_name, title, subtitle, hook, connections,
                    key_takeaways_json, threads_json, parent_lesson_id, parent_section_id,
                    root_lesson_id, depth_level, depth_mode, status, model_used,
                    created_at, updated_at, last_opened_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'reading', ?, ?, ?, ?, '')""",
                (
                    lid,
                    user_id,
                    domain_key.strip().lower() or "general",
                    domain_name.strip() or "General",
                    title.strip()[:180],
                    subtitle.strip()[:260],
                    hook.strip()[:1200],
                    connections.strip()[:2400],
                    json.dumps(list(key_takeaways or []), ensure_ascii=False),
                    json.dumps(list(threads or []), ensure_ascii=False),
                    parent_lesson_id,
                    parent_section_id or "",
                    root_lesson_id,
                    depth_level,
                    "deep" if depth_mode == "deep" else "standard",
                    model_used[:80],
                    now,
                    now,
                    now,
                ),
            )

            for idx, sec in enumerate(sections or []):
                sid = new_id("sec")
                conn.execute(
                    """INSERT INTO lesson_sections (
                        id, lesson_id, user_id, position, heading, body_md,
                        svg_markup, svg_caption, threads_json, is_deep_addition, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        sid,
                        lid,
                        user_id,
                        idx,
                        str(sec.get("heading") or f"Part {idx + 1}").strip()[:180],
                        str(sec.get("body_md") or "").strip(),
                        str(sec.get("svg_markup") or "").strip(),
                        str(sec.get("svg_caption") or "").strip()[:240],
                        json.dumps(list(sec.get("threads") or []), ensure_ascii=False),
                        1 if sec.get("is_deep_addition") else 0,
                        now,
                    ),
                )

        bundle = self.get_lesson_bundle(user_id, lid)
        assert bundle is not None
        return bundle

    def append_deep_sections(
        self,
        user_id: str,
        lesson_id: str,
        *,
        new_sections: list[dict[str, Any]],
        extra_takeaways: list[str] | None = None,
        extra_threads: list[dict[str, Any]] | None = None,
        model_used: str = "",
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM lessons WHERE id = ? AND user_id = ?",
                (lesson_id, user_id),
            ).fetchone()
            if not row:
                return None
            max_pos_row = conn.execute(
                "SELECT COALESCE(MAX(position), -1) AS mx FROM lesson_sections WHERE lesson_id = ?",
                (lesson_id,),
            ).fetchone()
            pos = int(max_pos_row["mx"]) + 1
            for sec in new_sections:
                sid = new_id("sec")
                conn.execute(
                    """INSERT INTO lesson_sections (
                        id, lesson_id, user_id, position, heading, body_md,
                        svg_markup, svg_caption, threads_json, is_deep_addition, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
                    (
                        sid,
                        lesson_id,
                        user_id,
                        pos,
                        str(sec.get("heading") or "Going Deeper").strip()[:180],
                        str(sec.get("body_md") or "").strip(),
                        str(sec.get("svg_markup") or "").strip(),
                        str(sec.get("svg_caption") or "").strip()[:240],
                        json.dumps(list(sec.get("threads") or []), ensure_ascii=False),
                        now,
                    ),
                )
                pos += 1

            takeaways = _loads_json(row["key_takeaways_json"], [])
            for item in extra_takeaways or []:
                txt = str(item or "").strip()
                if txt and txt not in takeaways:
                    takeaways.append(txt)
            threads = _loads_json(row["threads_json"], [])
            seen_titles = {str(t.get("title") or "").lower() for t in threads if isinstance(t, dict)}
            for th in extra_threads or []:
                if isinstance(th, dict):
                    t_title = str(th.get("title") or "").strip()
                    if t_title and t_title.lower() not in seen_titles:
                        threads.append(th)
                        seen_titles.add(t_title.lower())

            conn.execute(
                """UPDATE lessons
                   SET depth_mode = 'deep',
                       key_takeaways_json = ?,
                       threads_json = ?,
                       model_used = COALESCE(NULLIF(?, ''), model_used),
                       updated_at = ?,
                       last_opened_at = ?
                   WHERE id = ? AND user_id = ?""",
                (
                    json.dumps(takeaways[:10], ensure_ascii=False),
                    json.dumps(threads[:10], ensure_ascii=False),
                    model_used[:80],
                    now,
                    now,
                    lesson_id,
                    user_id,
                ),
            )
            return self.get_lesson_bundle(user_id, lesson_id)

    def add_section_expansion(
        self,
        user_id: str,
        lesson_id: str,
        section_id: str,
        *,
        prompt_focus: str = "",
        title: str,
        body_md: str,
        threads: list[dict[str, Any]] | None = None,
        model_used: str = "",
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        eid = new_id("exp")
        with self.connect() as conn:
            sec = conn.execute(
                "SELECT id FROM lesson_sections WHERE id = ? AND lesson_id = ? AND user_id = ?",
                (section_id, lesson_id, user_id),
            ).fetchone()
            if not sec:
                return None
            conn.execute(
                """INSERT INTO section_expansions (
                    id, lesson_id, section_id, user_id, prompt_focus, title, body_md,
                    threads_json, model_used, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    eid,
                    lesson_id,
                    section_id,
                    user_id,
                    prompt_focus.strip()[:200],
                    title.strip()[:180],
                    body_md.strip(),
                    json.dumps(list(threads or []), ensure_ascii=False),
                    model_used[:80],
                    now,
                ),
            )
            conn.execute(
                "UPDATE lessons SET updated_at = ?, last_opened_at = ? WHERE id = ? AND user_id = ?",
                (now, now, lesson_id, user_id),
            )
            row = conn.execute("SELECT * FROM section_expansions WHERE id = ?", (eid,)).fetchone()
        return self._serialize_expansion(row)

    def add_lesson_media(
        self,
        user_id: str,
        lesson_id: str,
        *,
        section_id: str = "",
        source: str,
        title: str,
        caption: str = "",
        attribution: str = "",
        source_url: str = "",
        filename: str,
        mime_type: str = "image/jpeg",
        created_at: str | None = None,
    ) -> dict[str, Any]:
        mid = new_id("med")
        now = (created_at or "").strip() or utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO lesson_media (
                    id, lesson_id, section_id, user_id, source, title, caption,
                    attribution, source_url, filename, mime_type, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    mid,
                    lesson_id,
                    section_id or "",
                    user_id,
                    source,
                    title.strip()[:200],
                    caption.strip()[:400],
                    attribution.strip()[:300],
                    source_url.strip()[:500],
                    filename,
                    mime_type,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM lesson_media WHERE id = ?", (mid,)).fetchone()
        return self._serialize_media(row)

    def list_lesson_media(self, user_id: str, lesson_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT * FROM lesson_media
                   WHERE lesson_id = ? AND user_id = ?
                   ORDER BY created_at ASC""",
                (lesson_id, user_id),
            ).fetchall()
        return [self._serialize_media(r) for r in rows]

    def delete_lesson_media(self, user_id: str, lesson_id: str, media_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM lesson_media WHERE id = ? AND lesson_id = ? AND user_id = ?",
                (media_id, lesson_id, user_id),
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "DELETE FROM lesson_media WHERE id = ? AND lesson_id = ? AND user_id = ?",
                (media_id, lesson_id, user_id),
            )
            conn.execute(
                "UPDATE flashcards SET media_id = '' WHERE user_id = ? AND media_id = ?",
                (user_id, media_id),
            )
        return self._serialize_media(row)

    def get_lesson_media_item(self, user_id: str, lesson_id: str, media_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM lesson_media WHERE id = ? AND lesson_id = ? AND user_id = ?",
                (media_id, lesson_id, user_id),
            ).fetchone()
        return self._serialize_media(row) if row else None

    def get_media_by_id(self, user_id: str, media_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM lesson_media WHERE id = ? AND user_id = ?",
                (media_id, user_id),
            ).fetchone()
        return self._serialize_media(row) if row else None

    def touch_lesson_opened(self, user_id: str, lesson_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE lessons SET last_opened_at = ? WHERE id = ? AND user_id = ?",
                (utc_now_iso(), lesson_id, user_id),
            )

    def mark_lesson_status(self, user_id: str, lesson_id: str, status: str) -> dict[str, Any] | None:
        clean = "completed" if status == "completed" else "reading"
        now = utc_now_iso()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT completed_at FROM lessons WHERE id = ? AND user_id = ?",
                (lesson_id, user_id),
            ).fetchone()
            if not row:
                return None
            completed_at = row["completed_at"] or now if clean == "completed" else ""
            conn.execute(
                """UPDATE lessons
                   SET status = ?, completed_at = ?, updated_at = ?, last_opened_at = ?
                   WHERE id = ? AND user_id = ?""",
                (clean, completed_at, now, now, lesson_id, user_id),
            )
        return self.get_lesson_bundle(user_id, lesson_id)

    def delete_lesson(self, user_id: str, lesson_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM lessons WHERE id = ? AND user_id = ?",
                (lesson_id, user_id),
            )
        return cur.rowcount > 0

    def get_lesson_row(self, user_id: str, lesson_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM lessons WHERE id = ? AND user_id = ?",
                (lesson_id, user_id),
            ).fetchone()
        return dict(row) if row else None

    def find_existing_lesson_by_title(
        self,
        user_id: str,
        title: str,
        *,
        parent_lesson_id: str | None = None,
    ) -> str | None:
        """Find an existing lesson for this user matching title (case-insensitive) to avoid duplicate regeneration."""
        clean = " ".join((title or "").split()).strip()
        if not clean:
            return None
        with self.connect() as conn:
            if parent_lesson_id:
                row = conn.execute(
                    """SELECT id FROM lessons
                       WHERE user_id = ? AND parent_lesson_id = ? AND LOWER(TRIM(title)) = LOWER(?)
                       ORDER BY last_opened_at DESC LIMIT 1""",
                    (user_id, parent_lesson_id, clean),
                ).fetchone()
                if row:
                    return str(row["id"])
            row = conn.execute(
                """SELECT id FROM lessons
                   WHERE user_id = ? AND LOWER(TRIM(title)) = LOWER(?)
                   ORDER BY last_opened_at DESC LIMIT 1""",
                (user_id, clean),
            ).fetchone()
        return str(row["id"]) if row else None

    def get_lesson_bundle(self, user_id: str, lesson_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM lessons WHERE id = ? AND user_id = ?",
                (lesson_id, user_id),
            ).fetchone()
            if not row:
                return None

            sec_rows = conn.execute(
                "SELECT * FROM lesson_sections WHERE lesson_id = ? ORDER BY position ASC",
                (lesson_id,),
            ).fetchall()
            exp_rows = conn.execute(
                "SELECT * FROM section_expansions WHERE lesson_id = ? ORDER BY created_at ASC",
                (lesson_id,),
            ).fetchall()
            media_rows = conn.execute(
                "SELECT * FROM lesson_media WHERE lesson_id = ? ORDER BY created_at ASC",
                (lesson_id,),
            ).fetchall()
            quiz_row = conn.execute(
                "SELECT * FROM lesson_quizzes WHERE lesson_id = ? ORDER BY created_at DESC LIMIT 1",
                (lesson_id,),
            ).fetchone()
            card_rows = conn.execute(
                "SELECT * FROM flashcards WHERE user_id = ? AND lesson_id = ? ORDER BY created_at ASC",
                (user_id, lesson_id),
            ).fetchall()
            child_rows = conn.execute(
                """SELECT id, title, domain_key, domain_name, status, parent_section_id, created_at
                   FROM lessons WHERE user_id = ? AND parent_lesson_id = ?
                   ORDER BY created_at ASC""",
                (user_id, lesson_id),
            ).fetchall()
            rec_row = conn.execute(
                """SELECT * FROM recommendation_batches
                   WHERE user_id = ? AND scope_type = 'lesson' AND scope_key = ?
                   ORDER BY created_at DESC LIMIT 1""",
                (user_id, lesson_id),
            ).fetchone()

            # Build breadcrumb ancestor chain safely (guard against cycles)
            breadcrumbs: list[dict[str, str]] = []
            seen_ids = {str(row["id"])}
            cur_parent = row["parent_lesson_id"]
            while cur_parent and cur_parent not in seen_ids and len(breadcrumbs) < 12:
                seen_ids.add(str(cur_parent))
                p = conn.execute(
                    "SELECT id, title, domain_name, parent_lesson_id FROM lessons WHERE id = ? AND user_id = ?",
                    (cur_parent, user_id),
                ).fetchone()
                if not p:
                    break
                breadcrumbs.append(
                    {
                        "id": str(p["id"]),
                        "title": str(p["title"]),
                        "domain_name": str(p["domain_name"]),
                    }
                )
                cur_parent = p["parent_lesson_id"]
            breadcrumbs.reverse()

        exp_by_section: dict[str, list[dict[str, Any]]] = {}
        for er in exp_rows:
            exp_by_section.setdefault(str(er["section_id"]), []).append(self._serialize_expansion(er))

        media_list = [self._serialize_media(mr) for mr in media_rows]
        sections: list[dict[str, Any]] = []
        for sr in sec_rows:
            sid = str(sr["id"])
            sections.append(
                {
                    "id": sid,
                    "position": int(sr["position"]),
                    "heading": str(sr["heading"]),
                    "body_md": str(sr["body_md"]),
                    "svg_markup": str(sr["svg_markup"]),
                    "svg_caption": str(sr["svg_caption"]),
                    "threads": _loads_json(sr["threads_json"], []),
                    "is_deep_addition": bool(sr["is_deep_addition"]),
                    "expansions": exp_by_section.get(sid, []),
                    "created_at": str(sr["created_at"]),
                }
            )

        return {
            "id": str(row["id"]),
            "domain_key": str(row["domain_key"]),
            "domain_name": str(row["domain_name"]),
            "title": str(row["title"]),
            "subtitle": str(row["subtitle"]),
            "hook": str(row["hook"]),
            "connections": str(row["connections"]),
            "key_takeaways": _loads_json(row["key_takeaways_json"], []),
            "threads": _loads_json(row["threads_json"], []),
            "parent_lesson_id": row["parent_lesson_id"],
            "parent_section_id": str(row["parent_section_id"] or ""),
            "root_lesson_id": str(row["root_lesson_id"] or row["id"]),
            "depth_level": int(row["depth_level"] or 0),
            "depth_mode": str(row["depth_mode"] or "standard"),
            "status": str(row["status"] or "reading"),
            "model_used": str(row["model_used"] or ""),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
            "last_opened_at": str(row["last_opened_at"]),
            "completed_at": str(row["completed_at"] or ""),
            "shared_by_name": str(row["shared_by_name"] or ""),
            "shared_note": str(row["shared_note"] or ""),
            "source_share_id": str(row["source_share_id"] or ""),
            "breadcrumbs": breadcrumbs,
            "children": [dict(c) for c in child_rows],
            "sections": sections,
            "media": media_list,
            "quiz": self._serialize_quiz(quiz_row) if quiz_row else None,
            "cards": [self._serialize_card(c) for c in card_rows],
            "recommendations": self._serialize_rec_batch(rec_row) if rec_row else None,
        }

    def list_lessons(
        self,
        user_id: str,
        *,
        domain_key: str = "",
        query: str = "",
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            clauses = ["l.user_id = ?"]
            params: list[Any] = [user_id]
            if domain_key:
                clauses.append("l.domain_key = ?")
                params.append(domain_key.strip().lower())
            if query:
                q = f"%{query.strip().lower()}%"
                clauses.append("(LOWER(l.title) LIKE ? OR LOWER(l.subtitle) LIKE ? OR LOWER(l.domain_name) LIKE ?)")
                params.extend([q, q, q])
            where_sql = " AND ".join(clauses)
            rows = conn.execute(
                f"""SELECT l.*,
                       (SELECT COUNT(*) FROM flashcards f WHERE f.lesson_id = l.id AND f.user_id = l.user_id) AS card_count,
                       (SELECT COUNT(*) FROM section_expansions e WHERE e.lesson_id = l.id) AS expansion_count,
                       (SELECT COUNT(*) FROM lesson_media m WHERE m.lesson_id = l.id) AS media_count,
                       (SELECT q.score FROM lesson_quizzes q WHERE q.lesson_id = l.id AND q.status = 'completed'
                        ORDER BY q.completed_at DESC LIMIT 1) AS best_quiz_score,
                       (SELECT q.total FROM lesson_quizzes q WHERE q.lesson_id = l.id AND q.status = 'completed'
                        ORDER BY q.completed_at DESC LIMIT 1) AS best_quiz_total
                    FROM lessons l
                    WHERE {where_sql}
                    ORDER BY l.last_opened_at DESC
                    LIMIT ?""",
                (*params, limit),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "id": str(r["id"]),
                    "domain_key": str(r["domain_key"]),
                    "domain_name": str(r["domain_name"]),
                    "title": str(r["title"]),
                    "subtitle": str(r["subtitle"]),
                    "hook": str(r["hook"]),
                    "parent_lesson_id": r["parent_lesson_id"],
                    "root_lesson_id": str(r["root_lesson_id"] or r["id"]),
                    "depth_level": int(r["depth_level"] or 0),
                    "depth_mode": str(r["depth_mode"] or "standard"),
                    "status": str(r["status"] or "reading"),
                    "card_count": int(r["card_count"] or 0),
                    "expansion_count": int(r["expansion_count"] or 0),
                    "media_count": int(r["media_count"] or 0),
                    "quiz_score": r["best_quiz_score"],
                    "quiz_total": r["best_quiz_total"],
                    "created_at": str(r["created_at"]),
                    "updated_at": str(r["updated_at"]),
                    "last_opened_at": str(r["last_opened_at"]),
                    "completed_at": str(r["completed_at"] or ""),
                    "shared_by_name": str(r["shared_by_name"] or ""),
                    "shared_note": str(r["shared_note"] or ""),
                }
            )
        return out

    def get_continue_lesson(self, user_id: str) -> dict[str, Any] | None:
        """Return the most recently opened unfinished lesson (or None)."""
        with self.connect() as conn:
            row = conn.execute(
                """SELECT id, title, subtitle, domain_key, domain_name, depth_level, last_opened_at
                   FROM lessons
                   WHERE user_id = ? AND status = 'reading'
                   ORDER BY last_opened_at DESC
                   LIMIT 1""",
                (user_id,),
            ).fetchone()
        return dict(row) if row else None

    def list_explored_titles(self, user_id: str, *, domain_key: str = "", limit: int = 80) -> list[str]:
        with self.connect() as conn:
            if domain_key:
                rows = conn.execute(
                    """SELECT title FROM lessons
                       WHERE user_id = ? AND domain_key = ?
                       ORDER BY created_at DESC LIMIT ?""",
                    (user_id, domain_key.strip().lower(), limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT title FROM lessons WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                    (user_id, limit),
                ).fetchall()
        return [str(r["title"]) for r in rows]

    def create_quiz(
        self,
        user_id: str,
        lesson_id: str,
        *,
        questions: list[dict[str, Any]],
        model_used: str = "",
    ) -> dict[str, Any]:
        qid = new_id("qiz")
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO lesson_quizzes (
                    id, lesson_id, user_id, questions_json, answers_json,
                    score, total, status, model_used, created_at, completed_at
                ) VALUES (?, ?, ?, ?, '{}', 0, ?, 'in_progress', ?, ?, '')""",
                (
                    qid,
                    lesson_id,
                    user_id,
                    json.dumps(questions, ensure_ascii=False),
                    len(questions),
                    model_used[:80],
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM lesson_quizzes WHERE id = ?", (qid,)).fetchone()
        return self._serialize_quiz(row)

    def get_quiz(self, user_id: str, quiz_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM lesson_quizzes WHERE id = ? AND user_id = ?",
                (quiz_id, user_id),
            ).fetchone()
        return self._serialize_quiz(row) if row else None

    def save_quiz_result(
        self,
        user_id: str,
        quiz_id: str,
        *,
        answers: dict[str, Any],
        score: int,
        total: int,
        complete: bool = True,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        status = "completed" if complete else "in_progress"
        completed_at = now if complete else ""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT lesson_id FROM lesson_quizzes WHERE id = ? AND user_id = ?",
                (quiz_id, user_id),
            ).fetchone()
            if not row:
                return None
            conn.execute(
                """UPDATE lesson_quizzes
                   SET answers_json = ?, score = ?, total = ?, status = ?, completed_at = ?
                   WHERE id = ? AND user_id = ?""",
                (
                    json.dumps(answers, ensure_ascii=False),
                    int(score),
                    int(total),
                    status,
                    completed_at,
                    quiz_id,
                    user_id,
                ),
            )
            if complete:
                conn.execute(
                    """UPDATE lessons
                       SET status = 'completed',
                           completed_at = CASE WHEN completed_at = '' THEN ? ELSE completed_at END,
                           updated_at = ?
                       WHERE id = ? AND user_id = ?""",
                    (now, now, row["lesson_id"], user_id),
                )
            updated = conn.execute("SELECT * FROM lesson_quizzes WHERE id = ?", (quiz_id,)).fetchone()
        return self._serialize_quiz(updated)
