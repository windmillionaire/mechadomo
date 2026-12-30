"""Flashcards and FSRS-4.5 review logs persistence."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.db.schema import BaseDatabase, new_id, utc_now_iso
from app.fsrs import schedule_review
from toolbox_core.tz import local_day_bounds_utc, today_in_tz


class CardsMixin(BaseDatabase):
    def create_card(
        self,
        user_id: str,
        *,
        front: str,
        back: str,
        hint: str = "",
        lesson_id: str | None = None,
        section_id: str = "",
        domain_key: str = "general",
        domain_name: str = "General",
        lesson_title: str = "",
        media_id: str = "",
        svg_markup: str = "",
    ) -> dict[str, Any]:
        cid = new_id("crd")
        now = utc_now_iso()
        with self.connect() as conn:
            if lesson_id:
                lsn = conn.execute(
                    "SELECT title, domain_key, domain_name FROM lessons WHERE id = ? AND user_id = ?",
                    (lesson_id, user_id),
                ).fetchone()
                if lsn:
                    lesson_title = lesson_title or str(lsn["title"])
                    domain_key = domain_key if domain_key != "general" else str(lsn["domain_key"])
                    domain_name = domain_name if domain_name != "General" else str(lsn["domain_name"])
                else:
                    lesson_id = None
            conn.execute(
                """INSERT INTO flashcards (
                    id, user_id, lesson_id, section_id, domain_key, domain_name, lesson_title,
                    front, back, hint, media_id, svg_markup,
                    state, stability, difficulty, reps, lapses, interval_days,
                    due_at, last_reviewed_at, suspended, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', 0.0, 0.0, 0, 0, 0.0, ?, '', 0, ?, ?)""",
                (
                    cid,
                    user_id,
                    lesson_id,
                    section_id or "",
                    domain_key.strip().lower() or "general",
                    domain_name.strip() or "General",
                    lesson_title.strip()[:180],
                    front.strip()[:800],
                    back.strip()[:1600],
                    hint.strip()[:300],
                    media_id or "",
                    svg_markup.strip(),
                    now,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM flashcards WHERE id = ?", (cid,)).fetchone()
        return self._serialize_card(row)

    def update_card(
        self,
        user_id: str,
        card_id: str,
        *,
        front: str | None = None,
        back: str | None = None,
        hint: str | None = None,
        suspended: bool | None = None,
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM flashcards WHERE id = ? AND user_id = ?",
                (card_id, user_id),
            ).fetchone()
            if not row:
                return None
            n_front = row["front"] if front is None else front.strip()[:800]
            n_back = row["back"] if back is None else back.strip()[:1600]
            n_hint = row["hint"] if hint is None else hint.strip()[:300]
            n_susp = row["suspended"] if suspended is None else (1 if suspended else 0)
            conn.execute(
                """UPDATE flashcards
                   SET front = ?, back = ?, hint = ?, suspended = ?, updated_at = ?
                   WHERE id = ? AND user_id = ?""",
                (n_front, n_back, n_hint, n_susp, utc_now_iso(), card_id, user_id),
            )
            updated = conn.execute("SELECT * FROM flashcards WHERE id = ?", (card_id,)).fetchone()
        return self._serialize_card(updated)

    def delete_card(self, user_id: str, card_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM flashcards WHERE id = ? AND user_id = ?",
                (card_id, user_id),
            )
        return cur.rowcount > 0

    def list_cards(
        self,
        user_id: str,
        *,
        domain_key: str = "",
        lesson_id: str = "",
        query: str = "",
        include_suspended: bool = True,
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if domain_key:
            clauses.append("domain_key = ?")
            params.append(domain_key.strip().lower())
        if lesson_id:
            clauses.append("lesson_id = ?")
            params.append(lesson_id)
        if not include_suspended:
            clauses.append("suspended = 0")
        if query:
            q = f"%{query.strip().lower()}%"
            clauses.append("(LOWER(front) LIKE ? OR LOWER(back) LIKE ? OR LOWER(lesson_title) LIKE ?)")
            params.extend([q, q, q])
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM flashcards WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT 500",
                params,
            ).fetchall()
        return [self._serialize_card(r) for r in rows]

    def get_due_queue(
        self,
        user_id: str,
        *,
        domain_key: str = "",
        limit: int = 30,
        include_upcoming: bool = False,
        tz_name: str | None = None,
    ) -> dict[str, Any]:
        now_iso = utc_now_iso()
        if tz_name:
            day_start_utc, _ = local_day_bounds_utc(today_in_tz(tz_name), tz_name)
            today_start_iso = day_start_utc.isoformat().replace("+00:00", "Z")
        else:
            today_start_iso = now_iso[:10] + "T00:00:00Z"
        clauses = ["user_id = ?", "suspended = 0"]
        params: list[Any] = [user_id]
        if domain_key:
            clauses.append("domain_key = ?")
            params.append(domain_key.strip().lower())
        base_where = " AND ".join(clauses)

        with self.connect() as conn:
            due_count = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM flashcards WHERE {base_where} AND due_at <= ?",
                    (*params, now_iso),
                ).fetchone()[0]
            )
            total_active = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM flashcards WHERE {base_where}",
                    params,
                ).fetchone()[0]
            )
            if include_upcoming:
                rows = conn.execute(
                    f"SELECT * FROM flashcards WHERE {base_where} ORDER BY due_at ASC LIMIT ?",
                    (*params, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT * FROM flashcards WHERE {base_where} AND due_at <= ? ORDER BY due_at ASC LIMIT ?",
                    (*params, now_iso, limit),
                ).fetchall()
            reviewed_today = int(
                conn.execute(
                    "SELECT COUNT(*) FROM review_logs WHERE user_id = ? AND reviewed_at >= ?",
                    (user_id, today_start_iso),
                ).fetchone()[0]
            )
        return {
            "due_count": due_count,
            "total_cards": total_active,
            "reviewed_today": reviewed_today,
            "cards": [self._serialize_card(r, include_previews=True) for r in rows],
        }

    def record_card_review(
        self,
        user_id: str,
        card_id: str,
        *,
        grade: int,
        elapsed_ms: int = 0,
        client_review_id: str = "",
        reviewed_at: str = "",
    ) -> dict[str, Any] | None:
        now_iso = utc_now_iso()
        with self.connect() as conn:
            if client_review_id:
                existing = conn.execute(
                    "SELECT card_id FROM review_logs WHERE user_id = ? AND client_review_id = ?",
                    (user_id, client_review_id),
                ).fetchone()
                if existing:
                    row = conn.execute(
                        "SELECT * FROM flashcards WHERE id = ? AND user_id = ?",
                        (existing["card_id"], user_id),
                    ).fetchone()
                    return {"duplicate": True, "card": self._serialize_card(row) if row else None}

            row = conn.execute(
                "SELECT * FROM flashcards WHERE id = ? AND user_id = ?",
                (card_id, user_id),
            ).fetchone()
            if not row:
                return None

            ts_dt = datetime.now(UTC)
            if reviewed_at:
                try:
                    raw = reviewed_at[:-1] + "+00:00" if reviewed_at.endswith("Z") else reviewed_at
                    parsed = datetime.fromisoformat(raw)
                    ts_dt = (parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed).astimezone(UTC)
                except ValueError:
                    pass

            nxt = schedule_review(dict(row), int(grade), now=ts_dt)
            conn.execute(
                """UPDATE flashcards
                   SET state = ?, stability = ?, difficulty = ?, reps = ?, lapses = ?,
                       interval_days = ?, due_at = ?, last_reviewed_at = ?, updated_at = ?
                   WHERE id = ? AND user_id = ?""",
                (
                    nxt["state"],
                    nxt["stability"],
                    nxt["difficulty"],
                    nxt["reps"],
                    nxt["lapses"],
                    nxt["interval_days"],
                    nxt["due_at"],
                    nxt["last_reviewed_at"],
                    now_iso,
                    card_id,
                    user_id,
                ),
            )
            conn.execute(
                """INSERT INTO review_logs (
                    id, client_review_id, card_id, user_id, grade, elapsed_ms,
                    interval_days, reviewed_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    new_id("rev"),
                    client_review_id.strip()[:120],
                    card_id,
                    user_id,
                    int(grade),
                    max(0, int(elapsed_ms or 0)),
                    nxt["interval_days"],
                    nxt["last_reviewed_at"],
                    now_iso,
                ),
            )
            updated = conn.execute("SELECT * FROM flashcards WHERE id = ?", (card_id,)).fetchone()
        return {"duplicate": False, "card": self._serialize_card(updated), "schedule": nxt}
