"""Flashcards and FSRS review queue persistence mixin for Language Lab."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from typing import Any

from app.db.base import DatabaseBase
from app.db.schema import _new_id, utc_now
from app.fsrs import (
    extract_fsrs_snapshot,
    is_leech,
    leitner_box,
    preview_intervals,
    restore_fsrs_snapshot,
    schedule_review,
    to_iso_utc,
    utc_now_dt,
)
from toolbox_core.tz import local_day_bounds_utc, today_in_tz, utc_iso_to_local_date

LANGUAGE_LEECH_THRESHOLD = 3

_CARD_SELECT_COLUMNS = """
    c.*, r.state, r.stability, r.difficulty, r.reps, r.lapses,
    r.interval_days, r.due_at, r.last_reviewed_at,
    CASE WHEN c.video_id != '' THEN COALESCE(
        (SELECT v.title FROM videos v
         WHERE v.user_id = c.user_id AND v.profile_id = c.profile_id
           AND (v.youtube_id = c.video_id OR v.id = c.video_id)
         LIMIT 1), ''
    ) ELSE '' END AS video_title,
    CASE WHEN c.video_id != '' THEN COALESCE(
        (SELECT v.id FROM videos v
         WHERE v.user_id = c.user_id AND v.profile_id = c.profile_id
           AND (v.youtube_id = c.video_id OR v.id = c.video_id)
         LIMIT 1), ''
    ) ELSE '' END AS video_record_id
"""


class CardsMixin(DatabaseBase):
    """Flashcards, due queue scheduling, review recording, and streaks."""

    def _hydrate_card(self, row: sqlite3.Row, *, include_previews: bool = False) -> dict[str, Any]:
        d = dict(row)
        d["suspended"] = bool(d.get("suspended"))
        d["video_title"] = str(d.get("video_title") or "")
        d["video_record_id"] = str(d.get("video_record_id") or "")
        d["leitner_box"] = leitner_box(d)
        d["is_leech"] = is_leech(d.get("lapses"), threshold=LANGUAGE_LEECH_THRESHOLD)
        if include_previews:
            d["interval_previews"] = preview_intervals(d)
        return d

    def add_card(
        self,
        user_id: str,
        profile_id: str,
        *,
        deck: str,
        card_type: str,
        front: str,
        back: str,
        example: str = "",
        notes: str = "",
        voice_dialect: str = "es-MX",
        source: str = "manual",
        video_id: str = "",
        clip_start_sec: int = 0,
        clip_end_sec: int = 0,
    ) -> dict[str, Any]:
        cid = _new_id("crd")
        now = utc_now()
        clean_type = card_type if card_type in {"recall", "cloze", "listen", "speak", "sign"} else "recall"
        with self.transaction() as conn:
            conn.execute(
                """INSERT INTO cards (
                    id, user_id, profile_id, deck, card_type, front, back, example, notes,
                    voice_dialect, source, video_id, clip_start_sec, clip_end_sec, suspended,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
                (
                    cid,
                    user_id,
                    profile_id,
                    (deck or "General").strip()[:60] or "General",
                    clean_type,
                    front.strip()[:500],
                    back.strip()[:500],
                    example.strip()[:500],
                    notes.strip()[:800],
                    (voice_dialect or "es-MX").strip()[:20],
                    (source or "manual").strip()[:24],
                    (video_id or "").strip()[:40],
                    max(0, int(clip_start_sec or 0)),
                    max(0, int(clip_end_sec or 0)),
                    now,
                    now,
                ),
            )
            conn.execute(
                """INSERT INTO card_reviews (
                    card_id, user_id, profile_id, state, stability, difficulty, reps, lapses,
                    interval_days, due_at, last_reviewed_at
                ) VALUES (?, ?, ?, 'new', 0.0, 0.0, 0, 0, 0.0, ?, '')""",
                (cid, user_id, profile_id, now),
            )
            card = self.get_card(user_id, cid)
            assert card is not None
            return card

    def add_cards_bulk(
        self,
        user_id: str,
        profile_id: str,
        items: list[dict[str, Any]],
        *,
        source: str = "ai",
    ) -> list[dict[str, Any]]:
        """Insert cards, skipping exact (front, back) duplicates within the profile."""
        created: list[dict[str, Any]] = []
        with self.transaction() as conn:
            existing_rows = conn.execute(
                "SELECT lower(front) AS f, lower(back) AS b FROM cards WHERE user_id = ? AND profile_id = ?",
                (user_id, profile_id),
            ).fetchall()
            seen = {(str(r["f"]).strip(), str(r["b"]).strip()) for r in existing_rows}

            for item in items:
                front = str(item.get("front") or "").strip()
                back = str(item.get("back") or "").strip()
                if not front or not back:
                    continue
                key = (front.lower(), back.lower())
                if key in seen:
                    continue
                seen.add(key)
                card = self.add_card(
                    user_id,
                    profile_id,
                    deck=str(item.get("deck") or "General"),
                    card_type=str(item.get("card_type") or "recall"),
                    front=front,
                    back=back,
                    example=str(item.get("example") or ""),
                    notes=str(item.get("notes") or ""),
                    voice_dialect=str(item.get("voice_dialect") or "es-MX"),
                    source=str(item.get("source") or source),
                    video_id=str(item.get("video_id") or ""),
                    clip_start_sec=int(item.get("clip_start_sec") or 0),
                    clip_end_sec=int(item.get("clip_end_sec") or 0),
                )
                created.append(card)
        return created

    def get_card(self, user_id: str, card_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            return self._get_card(conn, user_id, card_id)

    def _get_card(self, conn: sqlite3.Connection, user_id: str, card_id: str) -> dict[str, Any] | None:
        row = conn.execute(
            f"""SELECT {_CARD_SELECT_COLUMNS}
               FROM cards c
               JOIN card_reviews r ON r.card_id = c.id
               WHERE c.user_id = ? AND c.id = ?""",
            (user_id, card_id),
        ).fetchone()
        return self._hydrate_card(row, include_previews=True) if row else None

    def list_cards(
        self,
        user_id: str,
        profile_id: str,
        *,
        deck: str = "",
        card_type: str = "",
        search: str = "",
        include_suspended: bool = True,
    ) -> list[dict[str, Any]]:
        clauses = ["c.user_id = ?", "c.profile_id = ?"]
        params: list[Any] = [user_id, profile_id]
        if deck:
            clauses.append("c.deck = ?")
            params.append(deck)
        if card_type:
            clauses.append("c.card_type = ?")
            params.append(card_type)
        if not include_suspended:
            clauses.append("c.suspended = 0")
        if search.strip():
            like = f"%{search.strip().lower()}%"
            clauses.append("(lower(c.front) LIKE ? OR lower(c.back) LIKE ? OR lower(c.notes) LIKE ?)")
            params.extend([like, like, like])
        where = " AND ".join(clauses)
        with self.connect() as conn:
            rows = conn.execute(
                f"""SELECT {_CARD_SELECT_COLUMNS}
                    FROM cards c
                    JOIN card_reviews r ON r.card_id = c.id
                    WHERE {where}
                    ORDER BY c.suspended ASC, r.due_at ASC, c.created_at DESC""",
                params,
            ).fetchall()
            return [self._hydrate_card(r) for r in rows]

    def list_card_decks(self, user_id: str, profile_id: str) -> list[str]:
        """Return all distinct flashcard deck names for a profile sorted ascending."""
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT DISTINCT deck FROM cards
                   WHERE user_id = ? AND profile_id = ? AND deck != ''
                   ORDER BY deck ASC""",
                (user_id, profile_id),
            ).fetchall()
            return [str(r["deck"]) for r in rows]

    def update_card(self, user_id: str, card_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        with self.transaction() as conn:
            existing = self.get_card(user_id, card_id)
            if not existing:
                return None
            allowed = {"deck", "card_type", "front", "back", "example", "notes", "voice_dialect", "suspended"}
            updates: dict[str, Any] = {}
            for k in allowed:
                if k in patch and patch[k] is not None:
                    if k == "suspended":
                        updates[k] = 1 if bool(patch[k]) else 0
                    elif k == "card_type":
                        val = str(patch[k]).strip().lower()
                        if val in {"recall", "cloze", "listen", "speak", "sign"}:
                            updates[k] = val
                    else:
                        updates[k] = str(patch[k]).strip()
            if not updates:
                return existing
            updates["updated_at"] = utc_now()
            cols = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(
                f"UPDATE cards SET {cols} WHERE user_id = ? AND id = ?",
                (*updates.values(), user_id, card_id),
            )
            return self.get_card(user_id, card_id)

    def delete_card(self, user_id: str, card_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM cards WHERE user_id = ? AND id = ?", (user_id, card_id))
            return cur.rowcount > 0

    def get_due_queue(
        self,
        user_id: str,
        profile_id: str,
        *,
        deck: str = "",
        limit: int = 30,
        include_new_limit: int | None = None,
        tz_name: str = "UTC",
    ) -> dict[str, Any]:
        now = utc_now_dt()
        now_iso = to_iso_utc(now)
        today_local = today_in_tz(tz_name)
        day_start_utc, _ = local_day_bounds_utc(today_local, tz_name)
        day_start_iso = to_iso_utc(day_start_utc)

        deck_clause = " AND c.deck = ?" if deck else ""
        deck_params = [deck] if deck else []

        with self.connect() as conn:
            if include_new_limit is not None:
                daily_new_cap = include_new_limit
            else:
                prof_row = conn.execute(
                    "SELECT daily_new_limit FROM language_profiles WHERE user_id = ? AND id = ?",
                    (user_id, profile_id),
                ).fetchone()
                daily_new_cap = int(prof_row["daily_new_limit"]) if prof_row and prof_row["daily_new_limit"] else 12

            reviewed_today = int(
                conn.execute(
                    """SELECT COUNT(*) FROM review_logs
                       WHERE user_id = ? AND profile_id = ? AND reviewed_at >= ?""",
                    (user_id, profile_id, day_start_iso),
                ).fetchone()[0]
            )
            new_introduced_today = int(
                conn.execute(
                    """SELECT COUNT(DISTINCT rl.card_id)
                       FROM review_logs rl
                       JOIN card_reviews r ON r.card_id = rl.card_id
                       WHERE rl.user_id = ? AND rl.profile_id = ?
                         AND rl.reviewed_at >= ?
                         AND r.reps = 1""",
                    (user_id, profile_id, day_start_iso),
                ).fetchone()[0]
            )
            due_reviews = conn.execute(
                f"""SELECT {_CARD_SELECT_COLUMNS}
                    FROM cards c
                    JOIN card_reviews r ON r.card_id = c.id
                    WHERE c.user_id = ? AND c.profile_id = ? AND c.suspended = 0
                      AND r.state != 'new' AND r.due_at <= ?{deck_clause}
                    ORDER BY r.due_at ASC
                    LIMIT ?""",
                [user_id, profile_id, now_iso, *deck_params, limit],
            ).fetchall()

            remaining_new = max(0, daily_new_cap - new_introduced_today)
            new_cards = []
            if remaining_new > 0 and len(due_reviews) < limit:
                new_cards = conn.execute(
                    f"""SELECT {_CARD_SELECT_COLUMNS}
                        FROM cards c
                        JOIN card_reviews r ON r.card_id = c.id
                        WHERE c.user_id = ? AND c.profile_id = ? AND c.suspended = 0
                          AND r.state = 'new'{deck_clause}
                        ORDER BY c.created_at ASC
                        LIMIT ?""",
                    [user_id, profile_id, *deck_params, min(remaining_new, limit - len(due_reviews))],
                ).fetchall()

            total_cards = int(
                conn.execute(
                    "SELECT COUNT(*) FROM cards WHERE user_id = ? AND profile_id = ? AND suspended = 0",
                    (user_id, profile_id),
                ).fetchone()[0]
            )
            deck_counts = conn.execute(
                """SELECT c.deck,
                          COUNT(*) AS total,
                          SUM(CASE WHEN r.state != 'new' AND r.due_at <= ? THEN 1 ELSE 0 END) AS due_review,
                          SUM(CASE WHEN r.state = 'new' THEN 1 ELSE 0 END) AS new_count
                   FROM cards c
                   JOIN card_reviews r ON r.card_id = c.id
                   WHERE c.user_id = ? AND c.profile_id = ? AND c.suspended = 0
                   GROUP BY c.deck
                   ORDER BY c.deck ASC""",
                (now_iso, user_id, profile_id),
            ).fetchall()

        combined = [self._hydrate_card(r, include_previews=True) for r in due_reviews] + [
            self._hydrate_card(r, include_previews=True) for r in new_cards
        ]
        decks: list[dict[str, Any]] = []
        total_profile_due_reviews = 0
        total_profile_new = 0
        filtered_due_reviews = 0
        filtered_new = 0
        for r in deck_counts:
            d_name = str(r["deck"])
            d_total = int(r["total"] or 0)
            d_due_review = int(r["due_review"] or 0)
            d_new_count = int(r["new_count"] or 0)
            d_new_avail = min(d_new_count, remaining_new)
            d_due_avail = d_due_review + d_new_avail
            total_profile_due_reviews += d_due_review
            total_profile_new += d_new_count
            if deck and d_name == deck:
                filtered_due_reviews = d_due_review
                filtered_new = d_new_count
            decks.append(
                {
                    "deck": d_name,
                    "total": d_total,
                    "due_review": d_due_review,
                    "new_count": d_new_count,
                    "new_available": d_new_avail,
                    "due_available": d_due_avail,
                }
            )
        profile_due_total = total_profile_due_reviews + min(total_profile_new, remaining_new)
        queue_due_total = (
            filtered_due_reviews + min(filtered_new, remaining_new) if deck else profile_due_total
        )
        return {
            "cards": combined,
            "due_review_count": len(due_reviews),
            "new_available_count": len(new_cards),
            "remaining_new": remaining_new,
            "profile_due_total": profile_due_total,
            "queue_due_total": queue_due_total,
            "due_total": queue_due_total,
            "reviewed_today": reviewed_today,
            "total_cards": total_cards,
            "streak_days": self.compute_streak_days(user_id, profile_id, tz_name=tz_name),
            "decks": decks,
        }

    def record_review(
        self,
        user_id: str,
        card_id: str,
        *,
        grade: int,
        elapsed_ms: int = 0,
        speaking_attempt_id: str = "",
        client_review_id: str = "",
        reviewed_at: datetime | None = None,
    ) -> dict[str, Any] | None:
        # Serialize retries across tabs before reading the current review state.
        with self.transaction() as conn:
            card = self._get_card(conn, user_id, card_id)
            if not card:
                return None
            client_review_id = (client_review_id or "").strip()
            if client_review_id:
                dup = conn.execute(
                    "SELECT id, card_id FROM review_logs WHERE user_id = ? AND client_review_id = ?",
                    (user_id, client_review_id),
                ).fetchone()
                if dup:
                    return (
                        {"card": card, "review_log_id": str(dup["id"]), "deduped": True}
                        if dup["card_id"] == card_id
                        else None
                    )

            prev_snapshot = extract_fsrs_snapshot(card)
            prev_state_json = json.dumps(prev_snapshot, ensure_ascii=False)
            scheduled = schedule_review(card, grade, now=reviewed_at)
            log_id = _new_id("rev")
            conn.execute(
                """UPDATE card_reviews
                   SET state = ?, stability = ?, difficulty = ?, reps = ?, lapses = ?,
                       interval_days = ?, due_at = ?, last_reviewed_at = ?
                   WHERE card_id = ? AND user_id = ?""",
                (
                    scheduled["state"],
                    scheduled["stability"],
                    scheduled["difficulty"],
                    scheduled["reps"],
                    scheduled["lapses"],
                    scheduled["interval_days"],
                    scheduled["due_at"],
                    scheduled["last_reviewed_at"],
                    card_id,
                    user_id,
                ),
            )
            conn.execute(
                """INSERT INTO review_logs (
                    id, user_id, profile_id, card_id, grade, elapsed_ms,
                    speaking_attempt_id, client_review_id, prev_state_json, reviewed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    log_id,
                    user_id,
                    card["profile_id"],
                    card_id,
                    int(grade),
                    max(0, int(elapsed_ms or 0)),
                    (speaking_attempt_id or "").strip(),
                    client_review_id,
                    prev_state_json,
                    scheduled["last_reviewed_at"],
                ),
            )
            updated = self._get_card(conn, user_id, card_id)
        return {"card": updated, "scheduled": scheduled, "review_log_id": log_id, "deduped": False}

    def undo_review(
        self,
        user_id: str,
        *,
        review_log_id: str = "",
        client_review_id: str = "",
        card_id: str = "",
    ) -> dict[str, Any] | None:
        """Atomically undo the most recent FSRS grade for a card using its stored snapshot."""
        clean_log_id = (review_log_id or "").strip()
        clean_client_id = (client_review_id or "").strip()
        clean_card_id = (card_id or "").strip()
        if not (clean_log_id or clean_client_id or clean_card_id):
            raise ValueError("Provide review_log_id, client_review_id, or card_id to undo.")

        with self.transaction() as conn:
            row: sqlite3.Row | None = None
            if clean_log_id:
                row = conn.execute(
                    "SELECT * FROM review_logs WHERE user_id = ? AND id = ?",
                    (user_id, clean_log_id),
                ).fetchone()
            elif clean_client_id:
                row = conn.execute(
                    "SELECT * FROM review_logs WHERE user_id = ? AND client_review_id = ?",
                    (user_id, clean_client_id),
                ).fetchone()
            elif clean_card_id:
                row = conn.execute(
                    """SELECT * FROM review_logs
                       WHERE user_id = ? AND card_id = ?
                       ORDER BY rowid DESC LIMIT 1""",
                    (user_id, clean_card_id),
                ).fetchone()
            if not row:
                return None

            target_card_id = str(row["card_id"])
            if clean_card_id and target_card_id != clean_card_id:
                return None

            latest = conn.execute(
                """SELECT id FROM review_logs
                   WHERE user_id = ? AND card_id = ?
                   ORDER BY rowid DESC LIMIT 1""",
                (user_id, target_card_id),
            ).fetchone()
            if latest and str(latest["id"]) != str(row["id"]):
                raise LookupError("Only the most recent review for this card can be undone.")

            restored = restore_fsrs_snapshot(row["prev_state_json"])
            conn.execute(
                """UPDATE card_reviews
                   SET state = ?, stability = ?, difficulty = ?, reps = ?, lapses = ?,
                       interval_days = ?, due_at = ?, last_reviewed_at = ?
                   WHERE card_id = ? AND user_id = ?""",
                (
                    restored["state"],
                    restored["stability"],
                    restored["difficulty"],
                    restored["reps"],
                    restored["lapses"],
                    restored["interval_days"],
                    restored["due_at"],
                    restored["last_reviewed_at"],
                    target_card_id,
                    user_id,
                ),
            )
            conn.execute(
                "DELETE FROM review_logs WHERE id = ? AND user_id = ?",
                (row["id"], user_id),
            )
            restored_card = self._get_card(conn, user_id, target_card_id)
        if not restored_card:
            return None
        return {
            "card": restored_card,
            "undone_log_id": str(row["id"]),
            "undone_grade": int(row["grade"]),
            "restored_state": restored,
        }

    def compute_streak_days(self, user_id: str, profile_id: str, *, tz_name: str = "UTC") -> int:
        cutoff_iso = to_iso_utc(utc_now_dt() - timedelta(days=105))
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT reviewed_at AS ts FROM review_logs
                   WHERE user_id = ? AND profile_id = ? AND reviewed_at >= ?
                   UNION ALL
                   SELECT created_at AS ts FROM speaking_attempts
                   WHERE user_id = ? AND profile_id = ? AND created_at >= ?""",
                (user_id, profile_id, cutoff_iso, user_id, profile_id, cutoff_iso),
            ).fetchall()
        days = {utc_iso_to_local_date(str(r["ts"]), tz_name) for r in rows if r["ts"]}
        days.discard("")
        if not days:
            return 0
        today = today_in_tz(tz_name)
        streak = 0
        cursor = today if today.isoformat() in days else (today - timedelta(days=1))
        while cursor.isoformat() in days:
            streak += 1
            cursor -= timedelta(days=1)
        return streak
