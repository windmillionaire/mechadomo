"""Recommendations, Reading/Watch Shelf, and Atlas aggregation persistence."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit

from app.db.cards import CardsMixin
from app.db.lessons import LessonsMixin
from app.db.schema import new_id, utc_now_iso


def _has_control_char(text: str) -> bool:
    return any(ord(ch) <= 0x1F or ord(ch) == 0x7F for ch in text)


def sanitize_shelf_url(raw: str, *, allow_relative: bool = False) -> str:
    """Validate shelf link/thumbnail URLs: http(s) only, plus optional same-origin `/` paths."""
    text = str(raw or "").strip()[:500]
    if not text or _has_control_char(text):
        return ""
    if text.startswith("//") or "\\" in text:
        return ""
    if allow_relative and text.startswith("/"):
        return text
    try:
        parsed = urlsplit(text)
    except ValueError:
        return ""
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return ""
    return text


def _sanitize_shelf_meta(meta: dict[str, Any] | None) -> dict[str, str]:
    if not isinstance(meta, dict):
        return {}
    cleaned: dict[str, str] = {}
    for k, v in meta.items():
        key = str(k or "").strip()[:40]
        if not key or v is None:
            continue
        val = str(v).strip()[:120]
        if val:
            cleaned[key] = val
    return cleaned


class AtlasShelfMixin(LessonsMixin, CardsMixin):
    def save_recommendation_batch(
        self,
        user_id: str,
        *,
        scope_type: str,
        scope_key: str,
        scope_label: str,
        books: list[dict[str, Any]],
        videos: list[dict[str, Any]],
        model_used: str = "",
    ) -> dict[str, Any]:
        rid = new_id("rec")
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO recommendation_batches (
                    id, user_id, scope_type, scope_key, scope_label,
                    books_json, videos_json, model_used, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    rid,
                    user_id,
                    scope_type,
                    scope_key,
                    scope_label[:180],
                    json.dumps(books, ensure_ascii=False),
                    json.dumps(videos, ensure_ascii=False),
                    model_used[:80],
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM recommendation_batches WHERE id = ?", (rid,)).fetchone()
        return self._serialize_rec_batch(row)

    def get_latest_recommendations(
        self,
        user_id: str,
        *,
        scope_type: str,
        scope_key: str,
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """SELECT * FROM recommendation_batches
                   WHERE user_id = ? AND scope_type = ? AND scope_key = ?
                   ORDER BY created_at DESC LIMIT 1""",
                (user_id, scope_type, scope_key),
            ).fetchone()
        return self._serialize_rec_batch(row) if row else None

    def list_recent_recommendation_batches(self, user_id: str, limit: int = 12) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT * FROM recommendation_batches
                   WHERE user_id = ?
                   ORDER BY created_at DESC LIMIT ?""",
                (user_id, limit),
            ).fetchall()
        return [self._serialize_rec_batch(r) for r in rows]

    def add_shelf_item(
        self,
        user_id: str,
        *,
        kind: str,
        title: str,
        creator: str = "",
        why: str = "",
        url: str = "",
        thumbnail_url: str = "",
        meta: dict[str, Any] | None = None,
        domain_key: str = "general",
        domain_name: str = "General",
        lesson_id: str | None = None,
        lesson_title: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        sid = new_id("shf")
        now = utc_now_iso()
        clean_kind = "video" if kind == "video" else "book"
        clean_url = sanitize_shelf_url(url, allow_relative=False)
        clean_thumb = sanitize_shelf_url(thumbnail_url, allow_relative=True)
        clean_meta = _sanitize_shelf_meta(meta)
        with self.connect() as conn:
            # Avoid exact duplicate on title + kind
            existing = conn.execute(
                """SELECT * FROM shelf_items
                   WHERE user_id = ? AND kind = ? AND LOWER(title) = LOWER(?)
                   LIMIT 1""",
                (user_id, clean_kind, title.strip()),
            ).fetchone()
            if existing:
                return self._serialize_shelf_item(existing)
            if lesson_id:
                lsn = conn.execute(
                    "SELECT id, title, domain_key, domain_name FROM lessons WHERE id = ? AND user_id = ?",
                    (lesson_id, user_id),
                ).fetchone()
                if lsn:
                    lesson_title = lesson_title or str(lsn["title"])
                    domain_key = domain_key if domain_key != "general" else str(lsn["domain_key"])
                    domain_name = domain_name if domain_name != "General" else str(lsn["domain_name"])
                else:
                    lesson_id = None
            conn.execute(
                """INSERT INTO shelf_items (
                    id, user_id, kind, title, creator, why, url, thumbnail_url, meta_json,
                    domain_key, domain_name, lesson_id, lesson_title, status, note,
                    created_at, updated_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'saved', ?, ?, ?, '')""",
                (
                    sid,
                    user_id,
                    clean_kind,
                    title.strip()[:220],
                    creator.strip()[:160],
                    why.strip()[:500],
                    clean_url,
                    clean_thumb,
                    json.dumps(clean_meta, ensure_ascii=False),
                    domain_key.strip().lower() or "general",
                    domain_name.strip() or "General",
                    lesson_id,
                    lesson_title.strip()[:180],
                    note.strip()[:500],
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM shelf_items WHERE id = ?", (sid,)).fetchone()
        return self._serialize_shelf_item(row)

    def update_shelf_item(
        self,
        user_id: str,
        item_id: str,
        *,
        status: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM shelf_items WHERE id = ? AND user_id = ?",
                (item_id, user_id),
            ).fetchone()
            if not row:
                return None
            next_status = row["status"] if status is None else ("done" if status == "done" else "saved")
            next_note = row["note"] if note is None else note.strip()[:500]
            completed_at = (row["completed_at"] or now) if next_status == "done" else ""
            conn.execute(
                """UPDATE shelf_items
                   SET status = ?, note = ?, completed_at = ?, updated_at = ?
                   WHERE id = ? AND user_id = ?""",
                (next_status, next_note, completed_at, now, item_id, user_id),
            )
            updated = conn.execute("SELECT * FROM shelf_items WHERE id = ?", (item_id,)).fetchone()
        return self._serialize_shelf_item(updated)

    def find_shelf_item_id(
        self,
        user_id: str,
        *,
        kind: str,
        title: str,
        url: str = "",
    ) -> str | None:
        clean_kind = "video" if kind == "video" else "book"
        with self.connect() as conn:
            row = conn.execute(
                """SELECT id FROM shelf_items
                   WHERE user_id = ? AND kind = ? AND (LOWER(title) = LOWER(?) OR (url != '' AND url = ?))
                   LIMIT 1""",
                (user_id, clean_kind, title.strip(), url.strip()),
            ).fetchone()
        return str(row["id"]) if row else None

    def delete_shelf_item(self, user_id: str, item_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM shelf_items WHERE id = ? AND user_id = ?",
                (item_id, user_id),
            )
        return cur.rowcount > 0

    def list_shelf_items(
        self,
        user_id: str,
        *,
        kind: str = "",
        status: str = "",
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if kind in {"book", "video"}:
            clauses.append("kind = ?")
            params.append(kind)
        if status in {"saved", "done"}:
            clauses.append("status = ?")
            params.append(status)
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM shelf_items WHERE {' AND '.join(clauses)} ORDER BY status ASC, updated_at DESC LIMIT 300",
                params,
            ).fetchall()
        return [self._serialize_shelf_item(r) for r in rows]

    def get_atlas_payload(self, user_id: str) -> dict[str, Any]:
        lessons = self.list_lessons(user_id, limit=400)
        by_domain: dict[str, dict[str, Any]] = {}
        for lsn in lessons:
            dk = lsn["domain_key"]
            bucket = by_domain.setdefault(
                dk,
                {
                    "domain_key": dk,
                    "domain_name": lsn["domain_name"],
                    "lesson_count": 0,
                    "completed_count": 0,
                    "card_count": 0,
                    "lessons": [],
                },
            )
            bucket["lesson_count"] += 1
            if lsn["status"] == "completed":
                bucket["completed_count"] += 1
            bucket["card_count"] += int(lsn["card_count"] or 0)
            bucket["lessons"].append(lsn)

        domains_summary = sorted(
            by_domain.values(),
            key=lambda d: (-d["lesson_count"], d["domain_name"]),
        )
        shelf = self.list_shelf_items(user_id)
        rec_batches = self.list_recent_recommendation_batches(user_id, limit=20)
        due_info = self.get_due_queue(user_id, limit=1)

        return {
            "stats": {
                "total_lessons": len(lessons),
                "completed_lessons": sum(1 for item in lessons if item["status"] == "completed"),
                "domains_explored": len(domains_summary),
                "total_cards": due_info["total_cards"],
                "due_cards": due_info["due_count"],
                "shelf_saved": sum(1 for s in shelf if s["status"] == "saved"),
                "shelf_done": sum(1 for s in shelf if s["status"] == "done"),
            },
            "domains": domains_summary,
            "lessons": lessons,
            "shelf": shelf,
            "recent_recommendations": rec_batches,
        }
