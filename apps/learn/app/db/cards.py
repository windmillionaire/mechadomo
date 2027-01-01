"""Flashcards and FSRS-4.5 review logs persistence."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from statistics import median
from typing import Any

from app.db.schema import BaseDatabase, new_id, utc_now_iso
from app.fsrs import (
    LEARN_LEECH_THRESHOLD,
    extract_fsrs_snapshot,
    forecast_due_load,
    is_leech,
    leitner_box,
    restore_fsrs_snapshot,
    schedule_review,
)
from toolbox_core.tz import local_day_bounds_utc, normalize_tz, today_in_tz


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
        clean_section_id = (section_id or "").strip()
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
                    if clean_section_id:
                        sec = conn.execute(
                            "SELECT id FROM lesson_sections WHERE id = ? AND lesson_id = ? AND user_id = ?",
                            (clean_section_id, lesson_id, user_id),
                        ).fetchone()
                        if not sec:
                            clean_section_id = ""
                else:
                    lesson_id = None
                    clean_section_id = ""
            else:
                clean_section_id = ""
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
                    clean_section_id,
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
        clear_visual: bool = False,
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
            n_media_id = "" if clear_visual else row["media_id"]
            n_svg_markup = "" if clear_visual else row["svg_markup"]
            conn.execute(
                """UPDATE flashcards
                   SET front = ?, back = ?, hint = ?, suspended = ?,
                       media_id = ?, svg_markup = ?, updated_at = ?
                   WHERE id = ? AND user_id = ?""",
                (
                    n_front,
                    n_back,
                    n_hint,
                    n_susp,
                    n_media_id,
                    n_svg_markup,
                    utc_now_iso(),
                    card_id,
                    user_id,
                ),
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
        clean_domain = domain_key.strip().lower()
        clauses = ["user_id = ?", "suspended = 0"]
        params: list[Any] = [user_id]
        if clean_domain:
            clauses.append("domain_key = ?")
            params.append(clean_domain)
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
            if clean_domain:
                global_due_count = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM flashcards WHERE user_id = ? AND suspended = 0 AND due_at <= ?",
                        (user_id, now_iso),
                    ).fetchone()[0]
                )
                global_total_cards = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM flashcards WHERE user_id = ? AND suspended = 0",
                        (user_id,),
                    ).fetchone()[0]
                )
            else:
                global_due_count = due_count
                global_total_cards = total_active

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
            if clean_domain:
                reviewed_today = int(
                    conn.execute(
                        """SELECT COUNT(*)
                           FROM review_logs r
                           JOIN flashcards f ON f.id = r.card_id
                           WHERE r.user_id = ? AND f.domain_key = ? AND r.reviewed_at >= ?""",
                        (user_id, clean_domain, today_start_iso),
                    ).fetchone()[0]
                )
            else:
                reviewed_today = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM review_logs WHERE user_id = ? AND reviewed_at >= ?",
                        (user_id, today_start_iso),
                    ).fetchone()[0]
                )
        return {
            "due_count": due_count,
            "total_cards": total_active,
            "global_due_count": global_due_count,
            "global_total_cards": global_total_cards,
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
        clean_client_id = client_review_id.strip()[:120]
        with self.transaction() as conn:
            if clean_client_id:
                existing = conn.execute(
                    "SELECT id, card_id FROM review_logs WHERE user_id = ? AND client_review_id = ?",
                    (user_id, clean_client_id),
                ).fetchone()
                if existing:
                    row = conn.execute(
                        "SELECT * FROM flashcards WHERE id = ? AND user_id = ?",
                        (existing["card_id"], user_id),
                    ).fetchone()
                    return {
                        "duplicate": True,
                        "review_id": str(existing["id"]),
                        "card": self._serialize_card(row) if row else None,
                    }

            row = conn.execute(
                "SELECT * FROM flashcards WHERE id = ? AND user_id = ?",
                (card_id, user_id),
            ).fetchone()
            if not row:
                return None

            prev_snapshot_json = json.dumps(extract_fsrs_snapshot(row), separators=(",", ":"))
            ts_dt = datetime.now(UTC)
            if reviewed_at:
                try:
                    raw = reviewed_at[:-1] + "+00:00" if reviewed_at.endswith("Z") else reviewed_at
                    parsed = datetime.fromisoformat(raw)
                    ts_dt = (parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed).astimezone(UTC)
                except ValueError:
                    pass

            nxt = schedule_review(dict(row), int(grade), now=ts_dt)
            rev_id = new_id("rev")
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
                    interval_days, prev_state_json, reviewed_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    rev_id,
                    clean_client_id,
                    card_id,
                    user_id,
                    int(grade),
                    max(0, int(elapsed_ms or 0)),
                    nxt["interval_days"],
                    prev_snapshot_json,
                    nxt["last_reviewed_at"],
                    now_iso,
                ),
            )
            updated = conn.execute("SELECT * FROM flashcards WHERE id = ?", (card_id,)).fetchone()
        return {
            "duplicate": False,
            "review_id": rev_id,
            "card": self._serialize_card(updated),
            "schedule": nxt,
        }

    def undo_last_review(
        self,
        user_id: str,
        *,
        review_id: str = "",
        client_review_id: str = "",
    ) -> dict[str, Any]:
        """Atomically revert a review using its stored FSRS snapshot and delete that log entry."""
        clean_rid = review_id.strip()
        clean_cid = client_review_id.strip()
        now_iso = utc_now_iso()
        with self.transaction() as conn:
            if clean_rid:
                log_row = conn.execute(
                    "SELECT rowid, * FROM review_logs WHERE id = ? AND user_id = ?",
                    (clean_rid, user_id),
                ).fetchone()
            elif clean_cid:
                log_row = conn.execute(
                    "SELECT rowid, * FROM review_logs WHERE client_review_id = ? AND user_id = ?",
                    (clean_cid, user_id),
                ).fetchone()
            else:
                log_row = conn.execute(
                    """SELECT rowid, * FROM review_logs
                       WHERE user_id = ?
                       ORDER BY created_at DESC, rowid DESC
                       LIMIT 1""",
                    (user_id,),
                ).fetchone()
            if not log_row:
                raise LookupError("No review found to undo.")

            newer = conn.execute(
                """SELECT 1 FROM review_logs
                   WHERE user_id = ? AND card_id = ?
                     AND (created_at > ? OR (created_at = ? AND rowid > ?))
                   LIMIT 1""",
                (
                    user_id,
                    str(log_row["card_id"]),
                    str(log_row["created_at"]),
                    str(log_row["created_at"]),
                    int(log_row["rowid"]),
                ),
            ).fetchone()
            if newer:
                raise ValueError("Cannot undo because this card was reviewed again afterward.")

            card_row = conn.execute(
                "SELECT * FROM flashcards WHERE id = ? AND user_id = ?",
                (str(log_row["card_id"]), user_id),
            ).fetchone()
            if not card_row:
                raise LookupError("Card not found.")

            restored = restore_fsrs_snapshot(str(log_row["prev_state_json"] or ""))
            conn.execute(
                """UPDATE flashcards
                   SET state = ?, stability = ?, difficulty = ?, reps = ?, lapses = ?,
                       interval_days = ?, due_at = ?, last_reviewed_at = ?, updated_at = ?
                   WHERE id = ? AND user_id = ?""",
                (
                    restored["state"],
                    restored["stability"],
                    restored["difficulty"],
                    restored["reps"],
                    restored["lapses"],
                    restored["interval_days"],
                    restored["due_at"],
                    restored["last_reviewed_at"],
                    now_iso,
                    str(log_row["card_id"]),
                    user_id,
                ),
            )
            conn.execute(
                "DELETE FROM review_logs WHERE id = ? AND user_id = ?",
                (str(log_row["id"]), user_id),
            )
            updated = conn.execute(
                "SELECT * FROM flashcards WHERE id = ? AND user_id = ?",
                (str(log_row["card_id"]), user_id),
            ).fetchone()

        return {
            "ok": True,
            "undone_review_id": str(log_row["id"]),
            "card": self._serialize_card(updated, include_previews=True),
        }

    def get_review_insights(
        self,
        user_id: str,
        *,
        tz_name: str | None = None,
        days: int = 7,
        domain_key: str = "",
        leech_threshold: int = LEARN_LEECH_THRESHOLD,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Compute calm 7-day FSRS workload forecast, 30-day recall rate, Leitner boxes, and leech counts."""
        ref_now = (now or datetime.now(UTC)).astimezone(UTC)
        now_iso = ref_now.isoformat().replace("+00:00", "Z")
        cutoff_30d_iso = (ref_now - timedelta(days=30)).isoformat().replace("+00:00", "Z")
        clean_domain = domain_key.strip().lower()
        norm_tz = normalize_tz(tz_name)

        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if clean_domain:
            clauses.append("domain_key = ?")
            params.append(clean_domain)
        where_sql = " AND ".join(clauses)

        with self.connect() as conn:
            card_rows = conn.execute(
                f"SELECT * FROM flashcards WHERE {where_sql}",
                params,
            ).fetchall()
            if clean_domain:
                log_rows = conn.execute(
                    """SELECT r.grade
                       FROM review_logs r
                       JOIN flashcards f ON f.id = r.card_id
                       WHERE r.user_id = ? AND f.domain_key = ? AND r.reviewed_at >= ?""",
                    (user_id, clean_domain, cutoff_30d_iso),
                ).fetchall()
            else:
                log_rows = conn.execute(
                    """SELECT grade FROM review_logs
                       WHERE user_id = ? AND reviewed_at >= ?""",
                    (user_id, cutoff_30d_iso),
                ).fetchall()

        raw_forecast = forecast_due_load(
            card_rows,
            tz_name=norm_tz,
            days=days,
            now=ref_now,
            include_suspended=False,
        )
        forecast: list[dict[str, Any]] = []
        for bucket in raw_forecast:
            day_dt = date.fromisoformat(str(bucket["date"]))
            weekday_short = day_dt.strftime("%a")
            forecast.append(
                {
                    **bucket,
                    "day_label": "Today" if int(bucket["day_offset"]) == 0 else weekday_short,
                    "weekday": weekday_short,
                }
            )

        active_cards = [r for r in card_rows if not bool(r["suspended"])]
        paused_count = len(card_rows) - len(active_cards)
        due_now = sum(1 for r in active_cards if str(r["due_at"] or "") <= now_iso)
        needs_care = sum(1 for r in active_cards if is_leech(int(r["lapses"] or 0), threshold=leech_threshold))
        mature = sum(1 for r in active_cards if float(r["interval_days"] or 0.0) >= 21.0)
        new_count = sum(1 for r in active_cards if str(r["state"] or "new") == "new" or int(r["reps"] or 0) <= 0)
        learning_count = sum(
            1 for r in active_cards if str(r["state"] or "") in {"learning", "relearning"}
        )
        review_count = sum(1 for r in active_cards if str(r["state"] or "") == "review")

        stabilities = [float(r["stability"]) for r in active_cards if float(r["stability"] or 0.0) > 0.0]
        median_stability = round(float(median(stabilities)), 1) if stabilities else 0.0

        boxes = {str(b): 0 for b in range(1, 6)}
        for r in active_cards:
            b = leitner_box(r)
            boxes[str(b)] = boxes.get(str(b), 0) + 1

        total_30d = len(log_rows)
        recalled_30d = sum(1 for lr in log_rows if int(lr["grade"] or 0) >= 2)
        recall_rate_pct = round((recalled_30d / total_30d) * 100) if total_30d > 0 else None

        return {
            "tz": norm_tz,
            "leech_threshold": int(leech_threshold),
            "forecast": forecast,
            "recall_30d": {
                "total": total_30d,
                "recalled": recalled_30d,
                "rate_pct": recall_rate_pct,
            },
            "median_stability_days": median_stability,
            "leitner_boxes": boxes,
            "counts": {
                "total": len(card_rows),
                "active": len(active_cards),
                "due_now": due_now,
                "needs_care": needs_care,
                "mature": mature,
                "paused": paused_count,
                "new": new_count,
                "learning": learning_count,
                "review": review_count,
            },
        }
