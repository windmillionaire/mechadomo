"""Deck, flashcard, All-Decks FSRS review queue, insights, and usage persistence for Memory."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Any

from toolbox_core.fsrs import (
    extract_fsrs_snapshot,
    forecast_due_load,
    is_leech,
    leitner_box,
    parse_iso_utc,
    preview_intervals,
    restore_fsrs_snapshot,
    schedule_review,
    to_iso_utc,
)
from toolbox_core.tz import local_day_bounds_utc, normalize_tz, today_in_tz, utc_iso_to_local_date

from app.db.schema import (
    MEMORY_LEECH_THRESHOLD,
    MemoryDatabaseBase,
    json_loads_safe,
    new_id,
    sanitize_svg_markup,
    slugify_deck,
    utc_now_iso,
)

_CARD_SELECT = """
    c.*,
    d.name AS deck_name,
    d.slug AS deck_slug,
    d.tts_dialect AS deck_tts_dialect,
    d.daily_new_limit AS deck_daily_new_limit
"""


class DecksCardsMixin(MemoryDatabaseBase):
    """Decks, cards, interleaved FSRS review queue, undo, insights, and bridge summaries."""

    def _serialize_card(
        self,
        row: sqlite3.Row | Mapping[str, Any],
        *,
        include_previews: bool = False,
    ) -> dict[str, Any]:
        d = dict(row)
        card_id = str(d["id"])
        tags = json_loads_safe(d.get("tags_json"), [])
        source_ref = json_loads_safe(d.get("source_ref_json"), {})
        card_dialect = str(d.get("tts_dialect") or "").strip()
        deck_dialect = str(d.get("deck_tts_dialect") or "").strip()
        effective_dialect = card_dialect or deck_dialect
        front_media = str(d.get("front_media_path") or "").strip()
        back_media = str(d.get("back_media_path") or "").strip()
        out: dict[str, Any] = {
            "id": card_id,
            "user_id": str(d["user_id"]),
            "deck_id": str(d["deck_id"]),
            "deck": str(d.get("deck_name") or "General"),
            "deck_slug": str(d.get("deck_slug") or "general"),
            "card_type": str(d.get("card_type") or "basic"),
            "front": str(d.get("front") or ""),
            "back": str(d.get("back") or ""),
            "hint": str(d.get("hint") or ""),
            "notes": str(d.get("notes") or ""),
            "tags": [str(t) for t in tags if str(t).strip()] if isinstance(tags, list) else [],
            "front_media_url": f"/api/cards/{card_id}/media/front" if front_media else "",
            "back_media_url": f"/api/cards/{card_id}/media/back" if back_media else "",
            "has_front_media": bool(front_media),
            "has_back_media": bool(back_media),
            "svg_markup": str(d.get("svg_markup") or ""),
            "tts_dialect": card_dialect,
            "effective_tts_dialect": effective_dialect,
            "audio_first": bool(d.get("audio_first")),
            "audio_text": str(d.get("audio_text") or ""),
            "source_app": str(d.get("source_app") or ""),
            "source_id": str(d.get("source_id") or ""),
            "source_ref": source_ref if isinstance(source_ref, dict) else {},
            "source_label": str(d.get("source_label") or ""),
            "source_url": str(d.get("source_url") or ""),
            "state": str(d.get("state") or "new"),
            "stability": float(d.get("stability") or 0.0),
            "difficulty": float(d.get("difficulty") or 0.0),
            "reps": int(d.get("reps") or 0),
            "lapses": int(d.get("lapses") or 0),
            "interval_days": float(d.get("interval_days") or 0.0),
            "due_at": str(d.get("due_at") or ""),
            "last_reviewed_at": str(d.get("last_reviewed_at") or ""),
            "suspended": bool(d.get("suspended")),
            "leitner_box": leitner_box(d),
            "is_leech": is_leech(d.get("lapses"), threshold=MEMORY_LEECH_THRESHOLD),
            "created_at": str(d.get("created_at") or ""),
            "updated_at": str(d.get("updated_at") or ""),
        }
        if include_previews:
            out["interval_previews"] = preview_intervals(d)
        return out

    # ── Decks ──

    def _ensure_deck_conn(
        self,
        conn: sqlite3.Connection,
        user_id: str,
        name: str,
        *,
        description: str = "",
        daily_new_limit: int | None = None,
        tts_dialect: str = "",
    ) -> dict[str, Any]:
        clean_name = (name or "General").strip()[:80] or "General"
        slug = slugify_deck(clean_name)
        existing = conn.execute(
            "SELECT * FROM decks WHERE user_id = ? AND slug = ?",
            (user_id, slug),
        ).fetchone()
        if existing:
            return self._row_to_deck(existing)
        now = utc_now_iso()
        did = new_id("dck")
        clean_lim = max(1, min(200, int(daily_new_limit))) if daily_new_limit is not None else None
        conn.execute(
            """INSERT INTO decks (
                id, user_id, name, slug, description, daily_new_limit, tts_dialect, archived, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
            (did, user_id, clean_name, slug, description.strip()[:300], clean_lim, tts_dialect.strip()[:24], now, now),
        )
        row = conn.execute("SELECT * FROM decks WHERE id = ?", (did,)).fetchone()
        return self._row_to_deck(row)

    def ensure_deck(
        self,
        user_id: str,
        name: str,
        *,
        description: str = "",
        daily_new_limit: int | None = None,
        tts_dialect: str = "",
    ) -> dict[str, Any]:
        with self.transaction() as conn:
            return self._ensure_deck_conn(
                conn,
                user_id,
                name,
                description=description,
                daily_new_limit=daily_new_limit,
                tts_dialect=tts_dialect,
            )

    def get_deck(self, user_id: str, deck_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM decks WHERE user_id = ? AND id = ?",
                (user_id, deck_id),
            ).fetchone()
            return self._row_to_deck(row) if row else None

    def _new_introduced_today_by_deck(
        self, conn: sqlite3.Connection, user_id: str, day_start_iso: str
    ) -> dict[str, int]:
        rows = conn.execute(
            """SELECT deck_id, COUNT(DISTINCT card_id) AS cnt
               FROM review_logs
               WHERE user_id = ? AND was_new = 1 AND reviewed_at >= ?
               GROUP BY deck_id""",
            (user_id, day_start_iso),
        ).fetchall()
        return {str(r["deck_id"]): int(r["cnt"]) for r in rows}

    def _day_start_iso(self, tz_name: str | None) -> str:
        eff_tz = normalize_tz(tz_name)
        start_utc, _ = local_day_bounds_utc(today_in_tz(eff_tz), eff_tz)
        return to_iso_utc(start_utc)

    def list_decks(
        self,
        user_id: str,
        *,
        tz_name: str | None = None,
        include_archived: bool = False,
    ) -> list[dict[str, Any]]:
        now_iso = utc_now_iso()
        day_start_iso = self._day_start_iso(tz_name)
        arch_clause = "" if include_archived else " AND d.archived = 0"
        with self.connect() as conn:
            rows = conn.execute(
                f"""SELECT d.*,
                           COUNT(CASE WHEN c.id IS NOT NULL AND c.suspended = 0 THEN 1 END) AS active_cards,
                           COUNT(c.id) AS total_cards,
                           SUM(CASE WHEN c.id IS NOT NULL AND c.suspended = 0 AND c.state != 'new' AND c.due_at <= ? THEN 1 ELSE 0 END) AS due_review_count,
                           SUM(CASE WHEN c.id IS NOT NULL AND c.suspended = 0 AND c.state = 'new' THEN 1 ELSE 0 END) AS new_count,
                           SUM(CASE WHEN c.id IS NOT NULL AND c.suspended = 0 AND c.lapses >= ? THEN 1 ELSE 0 END) AS leech_count
                    FROM decks d
                    LEFT JOIN cards c ON c.deck_id = d.id AND c.user_id = d.user_id
                    WHERE d.user_id = ?{arch_clause}
                    GROUP BY d.id
                    ORDER BY d.name COLLATE NOCASE ASC""",
                (now_iso, MEMORY_LEECH_THRESHOLD, user_id),
            ).fetchall()
            intro_map = self._new_introduced_today_by_deck(conn, user_id, day_start_iso)

        out: list[dict[str, Any]] = []
        for r in rows:
            deck = self._row_to_deck(r)
            due_rev = int(r["due_review_count"] or 0)
            new_cnt = int(r["new_count"] or 0)
            lim = deck["daily_new_limit"]
            if lim is not None:
                rem = max(0, lim - intro_map.get(deck["id"], 0))
                new_avail = min(new_cnt, rem)
            else:
                new_avail = new_cnt
            deck["total_cards"] = int(r["total_cards"] or 0)
            deck["active_cards"] = int(r["active_cards"] or 0)
            deck["due_review_count"] = due_rev
            deck["new_count"] = new_cnt
            deck["new_available_count"] = new_avail
            deck["due_total"] = due_rev + new_avail
            deck["leech_count"] = int(r["leech_count"] or 0)
            out.append(deck)
        return out

    def update_deck(
        self,
        user_id: str,
        deck_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        daily_new_limit: int | None = None,
        clear_daily_new_limit: bool = False,
        tts_dialect: str | None = None,
        archived: bool | None = None,
    ) -> dict[str, Any] | None:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM decks WHERE user_id = ? AND id = ?",
                (user_id, deck_id),
            ).fetchone()
            if not row:
                return None
            n_name = row["name"] if name is None else (name.strip()[:80] or row["name"])
            n_slug = slugify_deck(n_name)
            if n_slug != row["slug"]:
                conflict = conn.execute(
                    "SELECT id FROM decks WHERE user_id = ? AND slug = ? AND id != ?",
                    (user_id, n_slug, deck_id),
                ).fetchone()
                if conflict:
                    raise ValueError(f'A deck named "{n_name}" already exists.')
            n_desc = row["description"] if description is None else description.strip()[:300]
            if clear_daily_new_limit:
                n_lim: int | None = None
            elif daily_new_limit is not None:
                n_lim = max(1, min(200, int(daily_new_limit)))
            else:
                n_lim = row["daily_new_limit"]
            n_dial = row["tts_dialect"] if tts_dialect is None else tts_dialect.strip()[:24]
            n_arch = row["archived"] if archived is None else (1 if archived else 0)
            conn.execute(
                """UPDATE decks
                   SET name = ?, slug = ?, description = ?, daily_new_limit = ?,
                       tts_dialect = ?, archived = ?, updated_at = ?
                   WHERE user_id = ? AND id = ?""",
                (n_name, n_slug, n_desc, n_lim, n_dial, n_arch, utc_now_iso(), user_id, deck_id),
            )
            updated = conn.execute("SELECT * FROM decks WHERE id = ?", (deck_id,)).fetchone()
            return self._row_to_deck(updated)

    def update_deck_by_name(
        self,
        user_id: str,
        deck_name: str,
        *,
        daily_new_limit: int | None = None,
        tts_dialect: str | None = None,
    ) -> dict[str, Any]:
        deck = self.ensure_deck(user_id, deck_name, daily_new_limit=daily_new_limit, tts_dialect=tts_dialect or "")
        updated = self.update_deck(
            user_id,
            deck["id"],
            daily_new_limit=daily_new_limit,
            tts_dialect=tts_dialect,
        )
        return updated or deck

    def delete_deck(self, user_id: str, deck_id: str, *, move_cards_to_deck_id: str = "") -> bool:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT id FROM decks WHERE user_id = ? AND id = ?",
                (user_id, deck_id),
            ).fetchone()
            if not row:
                return False
            if move_cards_to_deck_id and move_cards_to_deck_id != deck_id:
                target = conn.execute(
                    "SELECT id FROM decks WHERE user_id = ? AND id = ?",
                    (user_id, move_cards_to_deck_id),
                ).fetchone()
                if target:
                    conn.execute(
                        "UPDATE cards SET deck_id = ?, updated_at = ? WHERE user_id = ? AND deck_id = ?",
                        (move_cards_to_deck_id, utc_now_iso(), user_id, deck_id),
                    )
            cur = conn.execute("DELETE FROM decks WHERE user_id = ? AND id = ?", (user_id, deck_id))
            return cur.rowcount > 0

    # ── Cards ──

    def _get_card_conn(
        self,
        conn: sqlite3.Connection,
        user_id: str,
        card_id: str,
        *,
        include_previews: bool = False,
    ) -> dict[str, Any] | None:
        row = conn.execute(
            f"""SELECT {_CARD_SELECT}
                FROM cards c
                JOIN decks d ON d.id = c.deck_id
                WHERE c.user_id = ? AND c.id = ?""",
            (user_id, card_id),
        ).fetchone()
        return self._serialize_card(row, include_previews=include_previews) if row else None

    def get_card(self, user_id: str, card_id: str, *, include_previews: bool = False) -> dict[str, Any] | None:
        with self.connect() as conn:
            return self._get_card_conn(conn, user_id, card_id, include_previews=include_previews)

    def get_card_media_path(self, user_id: str, card_id: str, side: str) -> str:
        col = "back_media_path" if side == "back" else "front_media_path"
        with self.connect() as conn:
            row = conn.execute(
                f"SELECT {col} FROM cards WHERE user_id = ? AND id = ?",
                (user_id, card_id),
            ).fetchone()
            return str(row[0] or "") if row else ""

    def set_card_media_path(self, user_id: str, card_id: str, side: str, rel_path: str) -> dict[str, Any] | None:
        col = "back_media_path" if side == "back" else "front_media_path"
        with self.transaction() as conn:
            cur = conn.execute(
                f"UPDATE cards SET {col} = ?, updated_at = ? WHERE user_id = ? AND id = ?",
                (rel_path.strip(), utc_now_iso(), user_id, card_id),
            )
            if cur.rowcount == 0:
                return None
            return self._get_card_conn(conn, user_id, card_id)

    def create_card(
        self,
        user_id: str,
        *,
        deck: str = "General",
        deck_id: str = "",
        card_type: str = "basic",
        front: str,
        back: str = "",
        hint: str = "",
        notes: str = "",
        tags: Sequence[str] = (),
        front_media_path: str = "",
        back_media_path: str = "",
        svg_markup: str = "",
        tts_dialect: str = "",
        audio_first: bool = False,
        audio_text: str = "",
        daily_new_limit: int | None = None,
        source_app: str = "",
        source_id: str = "",
        source_ref: Mapping[str, Any] | None = None,
        source_label: str = "",
        source_url: str = "",
        dedupe_key: str = "",
        fsrs_state: Mapping[str, Any] | None = None,
        suspended: bool = False,
        created_at: str = "",
    ) -> dict[str, Any]:
        clean_type = "cloze" if str(card_type or "").strip().lower() == "cloze" else "basic"
        clean_tags = [str(t).strip()[:40] for t in (tags or ()) if str(t).strip()][:8]
        clean_svg = sanitize_svg_markup(svg_markup)
        clean_dedupe = (dedupe_key or "").strip()[:160]
        now = utc_now_iso()
        c_at = created_at.strip() or now

        fs = dict(fsrs_state or {})
        state = str(fs.get("state") or "new")
        if state not in {"new", "learning", "review", "relearning"}:
            state = "new"
        stability = float(fs.get("stability") or 0.0)
        difficulty = float(fs.get("difficulty") or 0.0)
        reps = int(fs.get("reps") or 0)
        lapses = int(fs.get("lapses") or 0)
        interval_days = float(fs.get("interval_days") or 0.0)
        due_at = str(fs.get("due_at") or now)
        last_reviewed_at = str(fs.get("last_reviewed_at") or "")

        with self.transaction() as conn:
            if clean_dedupe:
                existing = conn.execute(
                    "SELECT id FROM cards WHERE user_id = ? AND dedupe_key = ?",
                    (user_id, clean_dedupe),
                ).fetchone()
                if existing:
                    found = self._get_card_conn(conn, user_id, str(existing["id"]))
                    assert found is not None
                    found["deduped"] = True
                    return found

            target_deck: dict[str, Any] | None = None
            if deck_id:
                row = conn.execute(
                    "SELECT * FROM decks WHERE user_id = ? AND id = ?",
                    (user_id, deck_id),
                ).fetchone()
                if row:
                    target_deck = self._row_to_deck(row)
            if target_deck is None:
                target_deck = self._ensure_deck_conn(
                    conn,
                    user_id,
                    deck,
                    daily_new_limit=daily_new_limit,
                    tts_dialect=tts_dialect if source_app == "language" else "",
                )

            cid = new_id("crd")
            conn.execute(
                """INSERT INTO cards (
                    id, user_id, deck_id, card_type, front, back, hint, notes, tags_json,
                    front_media_path, back_media_path, svg_markup, tts_dialect, audio_first, audio_text,
                    source_app, source_id, source_ref_json, source_label, source_url, dedupe_key,
                    state, stability, difficulty, reps, lapses, interval_days,
                    due_at, last_reviewed_at, suspended, created_at, updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?
                )""",
                (
                    cid,
                    user_id,
                    target_deck["id"],
                    clean_type,
                    front.strip()[:1200],
                    back.strip()[:2000],
                    hint.strip()[:300],
                    notes.strip()[:1200],
                    json.dumps(clean_tags, ensure_ascii=False),
                    front_media_path.strip(),
                    back_media_path.strip(),
                    clean_svg,
                    tts_dialect.strip()[:24],
                    1 if audio_first else 0,
                    audio_text.strip()[:500],
                    source_app.strip().lower()[:40],
                    source_id.strip()[:120],
                    json.dumps(dict(source_ref or {}), ensure_ascii=False),
                    source_label.strip()[:180],
                    source_url.strip()[:600],
                    clean_dedupe,
                    state,
                    stability,
                    difficulty,
                    reps,
                    lapses,
                    interval_days,
                    due_at,
                    last_reviewed_at,
                    1 if suspended else 0,
                    c_at,
                    now,
                ),
            )
            card = self._get_card_conn(conn, user_id, cid)
            assert card is not None
            return card

    def create_cards_bulk(
        self,
        user_id: str,
        items: Sequence[Mapping[str, Any]],
        *,
        default_deck: str = "General",
        daily_new_limit: int | None = None,
        tts_dialect: str = "",
    ) -> dict[str, Any]:
        created: list[dict[str, Any]] = []
        skipped = 0
        if default_deck and (daily_new_limit is not None or tts_dialect):
            self.ensure_deck(
                user_id,
                default_deck,
                daily_new_limit=daily_new_limit,
                tts_dialect=tts_dialect,
            )
        for item in items[:250]:
            front = str(item.get("front") or "").strip()
            back = str(item.get("back") or "").strip()
            ctype = str(item.get("card_type") or "basic").strip().lower()
            if not front or (ctype != "cloze" and not back):
                skipped += 1
                continue
            raw_tags = item.get("tags")
            item_tags: Sequence[str] = raw_tags if isinstance(raw_tags, list) else ()
            raw_ref = item.get("source_ref")
            item_ref: Mapping[str, Any] | None = raw_ref if isinstance(raw_ref, Mapping) else None
            card = self.create_card(
                user_id,
                deck=str(item.get("deck") or default_deck or "General"),
                card_type=ctype,
                front=front,
                back=back,
                hint=str(item.get("hint") or ""),
                notes=str(item.get("notes") or ""),
                tags=item_tags,
                svg_markup=str(item.get("svg_markup") or ""),
                tts_dialect=str(item.get("tts_dialect") or tts_dialect or ""),
                audio_first=bool(item.get("audio_first")),
                audio_text=str(item.get("audio_text") or ""),
                daily_new_limit=item.get("daily_new_limit", daily_new_limit),
                source_app=str(item.get("source_app") or ""),
                source_id=str(item.get("source_id") or ""),
                source_ref=item_ref,
                source_label=str(item.get("source_label") or ""),
                source_url=str(item.get("source_url") or ""),
                dedupe_key=str(item.get("dedupe_key") or ""),
            )
            if card.get("deduped"):
                skipped += 1
            else:
                created.append(card)
        return {"created": len(created), "skipped": skipped, "cards": created}

    def update_card(
        self,
        user_id: str,
        card_id: str,
        patch: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM cards WHERE user_id = ? AND id = ?",
                (user_id, card_id),
            ).fetchone()
            if not row:
                return None

            updates: dict[str, Any] = {}
            if "deck" in patch and patch["deck"]:
                dk = self._ensure_deck_conn(conn, user_id, str(patch["deck"]))
                updates["deck_id"] = dk["id"]
            elif "deck_id" in patch and patch["deck_id"]:
                dk_row = conn.execute(
                    "SELECT id FROM decks WHERE user_id = ? AND id = ?",
                    (user_id, str(patch["deck_id"])),
                ).fetchone()
                if dk_row:
                    updates["deck_id"] = str(dk_row["id"])
            if "card_type" in patch and patch["card_type"] is not None:
                updates["card_type"] = "cloze" if str(patch["card_type"]).lower() == "cloze" else "basic"
            for field, cap in (("front", 1200), ("back", 2000), ("hint", 300), ("notes", 1200), ("audio_text", 500)):
                if field in patch and patch[field] is not None:
                    updates[field] = str(patch[field]).strip()[:cap]
            if "tags" in patch and patch["tags"] is not None:
                raw_tags = patch["tags"]
                if isinstance(raw_tags, list):
                    clean_tags = [str(t).strip()[:40] for t in raw_tags if str(t).strip()][:8]
                    updates["tags_json"] = json.dumps(clean_tags, ensure_ascii=False)
            if "tts_dialect" in patch and patch["tts_dialect"] is not None:
                updates["tts_dialect"] = str(patch["tts_dialect"]).strip()[:24]
            if "audio_first" in patch and patch["audio_first"] is not None:
                updates["audio_first"] = 1 if bool(patch["audio_first"]) else 0
            if "suspended" in patch and patch["suspended"] is not None:
                updates["suspended"] = 1 if bool(patch["suspended"]) else 0
            if "svg_markup" in patch and patch["svg_markup"] is not None:
                updates["svg_markup"] = sanitize_svg_markup(str(patch["svg_markup"]))
            if not updates:
                return self._get_card_conn(conn, user_id, card_id)
            updates["updated_at"] = utc_now_iso()
            cols = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(
                f"UPDATE cards SET {cols} WHERE user_id = ? AND id = ?",
                (*updates.values(), user_id, card_id),
            )
            return self._get_card_conn(conn, user_id, card_id)

    def delete_card(self, user_id: str, card_id: str) -> bool:
        with self.transaction() as conn:
            cur = conn.execute("DELETE FROM cards WHERE user_id = ? AND id = ?", (user_id, card_id))
            return cur.rowcount > 0

    def list_cards(
        self,
        user_id: str,
        *,
        deck_id: str = "",
        deck_slug: str = "",
        source_app: str = "",
        tag: str = "",
        query: str = "",
        only_leeches: bool = False,
        include_suspended: bool = True,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        clauses = ["c.user_id = ?"]
        params: list[Any] = [user_id]
        if deck_id:
            clauses.append("c.deck_id = ?")
            params.append(deck_id)
        if deck_slug:
            clauses.append("d.slug = ?")
            params.append(deck_slug.strip().lower())
        if source_app:
            clauses.append("c.source_app = ?")
            params.append(source_app.strip().lower())
        if not include_suspended:
            clauses.append("c.suspended = 0")
        if only_leeches:
            clauses.append("c.suspended = 0 AND c.lapses >= ?")
            params.append(MEMORY_LEECH_THRESHOLD)
        if query.strip():
            q = f"%{query.strip().lower()}%"
            clauses.append(
                "(lower(c.front) LIKE ? OR lower(c.back) LIKE ? OR lower(c.notes) LIKE ? OR lower(d.name) LIKE ?)"
            )
            params.extend([q, q, q, q])
        where = " AND ".join(clauses)
        with self.connect() as conn:
            rows = conn.execute(
                f"""SELECT {_CARD_SELECT}
                    FROM cards c
                    JOIN decks d ON d.id = c.deck_id
                    WHERE {where}
                    ORDER BY c.suspended ASC, c.due_at ASC, c.created_at DESC
                    LIMIT ?""",
                (*params, max(1, min(1000, int(limit)))),
            ).fetchall()
        cards = [self._serialize_card(r) for r in rows]
        clean_tag = tag.strip().lower()
        if clean_tag:
            cards = [c for c in cards if any(t.lower() == clean_tag for t in c["tags"])]
        return cards

    # ── All-Decks Interleaved FSRS Queue ──

    @staticmethod
    def _interleave_by_deck(rows: Sequence[sqlite3.Row], limit: int) -> list[sqlite3.Row]:
        buckets: dict[str, deque[sqlite3.Row]] = defaultdict(deque)
        deck_order: list[str] = []
        for r in rows:
            did = str(r["deck_id"])
            if did not in buckets:
                deck_order.append(did)
            buckets[did].append(r)
        out: list[sqlite3.Row] = []
        while len(out) < limit and deck_order:
            next_order: list[str] = []
            for did in deck_order:
                if len(out) >= limit:
                    break
                if buckets[did]:
                    out.append(buckets[did].popleft())
                if buckets[did]:
                    next_order.append(did)
            deck_order = next_order
        return out

    def get_due_queue(
        self,
        user_id: str,
        *,
        deck_id: str = "",
        source_app: str = "",
        tag: str = "",
        limit: int = 30,
        include_upcoming: bool = False,
        tz_name: str | None = None,
    ) -> dict[str, Any]:
        now_iso = utc_now_iso()
        day_start_iso = self._day_start_iso(tz_name)
        decks = self.list_decks(user_id, tz_name=tz_name)
        deck_by_id = {d["id"]: d for d in decks}
        global_due_total = sum(int(d["due_total"]) for d in decks)
        global_total_cards = sum(int(d["active_cards"]) for d in decks)

        clauses = ["c.user_id = ?", "c.suspended = 0", "d.archived = 0"]
        params: list[Any] = [user_id]
        if deck_id:
            clauses.append("c.deck_id = ?")
            params.append(deck_id)
        if source_app:
            clauses.append("c.source_app = ?")
            params.append(source_app.strip().lower())
        base_where = " AND ".join(clauses)
        clean_tag = tag.strip().lower()

        with self.connect() as conn:
            reviewed_today = int(
                conn.execute(
                    "SELECT COUNT(*) FROM review_logs WHERE user_id = ? AND reviewed_at >= ?",
                    (user_id, day_start_iso),
                ).fetchone()[0]
            )
            intro_map = self._new_introduced_today_by_deck(conn, user_id, day_start_iso)

            if include_upcoming:
                raw_rows = conn.execute(
                    f"""SELECT {_CARD_SELECT}
                        FROM cards c
                        JOIN decks d ON d.id = c.deck_id
                        WHERE {base_where}
                        ORDER BY c.due_at ASC, c.created_at ASC
                        LIMIT ?""",
                    (*params, max(limit * 3, 90)),
                ).fetchall()
                if clean_tag:
                    raw_rows = [
                        r
                        for r in raw_rows
                        if any(str(t).lower() == clean_tag for t in json_loads_safe(r["tags_json"], []))
                    ]
                selected_rows = self._interleave_by_deck(raw_rows, limit)
                queue_due_count = len(raw_rows)
            else:
                due_rev_rows = conn.execute(
                    f"""SELECT {_CARD_SELECT}
                        FROM cards c
                        JOIN decks d ON d.id = c.deck_id
                        WHERE {base_where} AND c.state != 'new' AND c.due_at <= ?
                        ORDER BY c.due_at ASC
                        LIMIT 400""",
                    (*params, now_iso),
                ).fetchall()
                new_rows_all = conn.execute(
                    f"""SELECT {_CARD_SELECT}
                        FROM cards c
                        JOIN decks d ON d.id = c.deck_id
                        WHERE {base_where} AND c.state = 'new'
                        ORDER BY c.created_at ASC
                        LIMIT 400""",
                    params,
                ).fetchall()

                if clean_tag:
                    due_rev_rows = [
                        r
                        for r in due_rev_rows
                        if any(str(t).lower() == clean_tag for t in json_loads_safe(r["tags_json"], []))
                    ]
                    new_rows_all = [
                        r
                        for r in new_rows_all
                        if any(str(t).lower() == clean_tag for t in json_loads_safe(r["tags_json"], []))
                    ]

                # Enforce per-deck daily_new_limit on new cards
                per_deck_taken: dict[str, int] = defaultdict(int)
                eligible_new: list[sqlite3.Row] = []
                for r in new_rows_all:
                    did = str(r["deck_id"])
                    dk = deck_by_id.get(did)
                    lim = dk["daily_new_limit"] if dk else None
                    if lim is not None:
                        rem = max(0, int(lim) - intro_map.get(did, 0))
                        if per_deck_taken[did] >= rem:
                            continue
                    per_deck_taken[did] += 1
                    eligible_new.append(r)

                queue_due_count = len(due_rev_rows) + len(eligible_new)
                rev_slice = self._interleave_by_deck(due_rev_rows, limit)
                if len(rev_slice) < limit:
                    new_slice = self._interleave_by_deck(eligible_new, limit - len(rev_slice))
                    selected_rows = rev_slice + new_slice
                else:
                    selected_rows = rev_slice

        return {
            "cards": [self._serialize_card(r, include_previews=True) for r in selected_rows],
            "due_total": global_due_total,
            "queue_due_count": queue_due_count,
            "total_cards": global_total_cards,
            "reviewed_today": reviewed_today,
            "streak_days": self.compute_streak_days(user_id, tz_name=tz_name),
            "decks": decks,
        }

    def record_review(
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
        clean_cid = (client_review_id or "").strip()[:120]
        with self.transaction() as conn:
            if clean_cid:
                dup = conn.execute(
                    "SELECT id, card_id FROM review_logs WHERE user_id = ? AND client_review_id = ?",
                    (user_id, clean_cid),
                ).fetchone()
                if dup:
                    card = self._get_card_conn(conn, user_id, str(dup["card_id"]), include_previews=True)
                    return {
                        "duplicate": True,
                        "review_id": str(dup["id"]),
                        "card": card,
                    }

            row = conn.execute(
                "SELECT * FROM cards WHERE user_id = ? AND id = ?",
                (user_id, card_id),
            ).fetchone()
            if not row:
                return None

            prev_snapshot = extract_fsrs_snapshot(row)
            was_new = 1 if str(row["state"] or "new") == "new" else 0
            ts_dt = parse_iso_utc(reviewed_at) or datetime.now(UTC)
            nxt = schedule_review(dict(row), int(grade), now=ts_dt)
            rev_id = new_id("rev")

            conn.execute(
                """UPDATE cards
                   SET state = ?, stability = ?, difficulty = ?, reps = ?, lapses = ?,
                       interval_days = ?, due_at = ?, last_reviewed_at = ?, updated_at = ?
                   WHERE user_id = ? AND id = ?""",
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
                    user_id,
                    card_id,
                ),
            )
            conn.execute(
                """INSERT INTO review_logs (
                    id, client_review_id, card_id, deck_id, user_id, grade, elapsed_ms,
                    interval_days, was_new, prev_state_json, reviewed_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    rev_id,
                    clean_cid,
                    card_id,
                    str(row["deck_id"]),
                    user_id,
                    int(grade),
                    max(0, int(elapsed_ms or 0)),
                    nxt["interval_days"],
                    was_new,
                    json.dumps(prev_snapshot, separators=(",", ":")),
                    nxt["last_reviewed_at"],
                    now_iso,
                ),
            )
            updated = self._get_card_conn(conn, user_id, card_id, include_previews=True)
        return {"duplicate": False, "review_id": rev_id, "card": updated}

    def undo_review(
        self,
        user_id: str,
        *,
        review_id: str = "",
        client_review_id: str = "",
        card_id: str = "",
    ) -> dict[str, Any] | None:
        clean_rid = (review_id or "").strip()
        clean_cid = (client_review_id or "").strip()
        clean_card = (card_id or "").strip()
        if not (clean_rid or clean_cid or clean_card):
            raise ValueError("Provide review_id, client_review_id, or card_id to undo.")

        with self.transaction() as conn:
            if clean_rid:
                row = conn.execute(
                    "SELECT * FROM review_logs WHERE user_id = ? AND id = ?",
                    (user_id, clean_rid),
                ).fetchone()
            elif clean_cid:
                row = conn.execute(
                    "SELECT * FROM review_logs WHERE user_id = ? AND client_review_id = ?",
                    (user_id, clean_cid),
                ).fetchone()
            else:
                row = conn.execute(
                    """SELECT * FROM review_logs
                       WHERE user_id = ? AND card_id = ?
                       ORDER BY reviewed_at DESC, rowid DESC LIMIT 1""",
                    (user_id, clean_card),
                ).fetchone()
            if not row:
                return None

            target_card_id = str(row["card_id"])
            latest = conn.execute(
                """SELECT id FROM review_logs
                   WHERE user_id = ? AND card_id = ?
                   ORDER BY reviewed_at DESC, rowid DESC LIMIT 1""",
                (user_id, target_card_id),
            ).fetchone()
            if latest and str(latest["id"]) != str(row["id"]):
                raise LookupError("Only the most recent review for this card can be undone.")

            card_row = conn.execute(
                "SELECT * FROM cards WHERE user_id = ? AND id = ?",
                (user_id, target_card_id),
            ).fetchone()
            if not card_row:
                return None

            restored = restore_fsrs_snapshot(row["prev_state_json"], card=dict(card_row))
            conn.execute(
                """UPDATE cards
                   SET state = ?, stability = ?, difficulty = ?, reps = ?, lapses = ?,
                       interval_days = ?, due_at = ?, last_reviewed_at = ?, updated_at = ?
                   WHERE user_id = ? AND id = ?""",
                (
                    restored["state"],
                    restored["stability"],
                    restored["difficulty"],
                    restored["reps"],
                    restored["lapses"],
                    restored["interval_days"],
                    restored["due_at"],
                    restored["last_reviewed_at"],
                    utc_now_iso(),
                    user_id,
                    target_card_id,
                ),
            )
            conn.execute("DELETE FROM review_logs WHERE user_id = ? AND id = ?", (user_id, str(row["id"])))
            card = self._get_card_conn(conn, user_id, target_card_id, include_previews=True)
        return {"undone_review_id": str(row["id"]), "card": card}

    def compute_streak_days(self, user_id: str, *, tz_name: str | None = None) -> int:
        eff_tz = normalize_tz(tz_name)
        cutoff = to_iso_utc(datetime.now(UTC) - timedelta(days=90))
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT reviewed_at FROM review_logs WHERE user_id = ? AND reviewed_at >= ?",
                (user_id, cutoff),
            ).fetchall()
        active_dates = {
            utc_iso_to_local_date(str(r["reviewed_at"]), eff_tz)
            for r in rows
            if r["reviewed_at"]
        }
        today = today_in_tz(eff_tz)
        cursor = today if today in active_dates else (today - timedelta(days=1))
        streak = 0
        while cursor in active_dates:
            streak += 1
            cursor = cursor - timedelta(days=1)
        return streak

    def get_review_insights(
        self,
        user_id: str,
        *,
        deck_id: str = "",
        tz_name: str | None = None,
    ) -> dict[str, Any]:
        eff_tz = normalize_tz(tz_name)
        clauses = ["c.user_id = ?"]
        params: list[Any] = [user_id]
        if deck_id:
            clauses.append("c.deck_id = ?")
            params.append(deck_id)
        where = " AND ".join(clauses)
        cutoff_30d = to_iso_utc(datetime.now(UTC) - timedelta(days=30))

        with self.connect() as conn:
            rows = conn.execute(
                f"""SELECT {_CARD_SELECT}
                    FROM cards c
                    JOIN decks d ON d.id = c.deck_id
                    WHERE {where}""",
                params,
            ).fetchall()
            if deck_id:
                rev_rows = conn.execute(
                    """SELECT grade FROM review_logs
                       WHERE user_id = ? AND deck_id = ? AND reviewed_at >= ?""",
                    (user_id, deck_id, cutoff_30d),
                ).fetchall()
            else:
                rev_rows = conn.execute(
                    "SELECT grade FROM review_logs WHERE user_id = ? AND reviewed_at >= ?",
                    (user_id, cutoff_30d),
                ).fetchall()

        active_cards = [dict(r) for r in rows if not r["suspended"]]
        paused_count = sum(1 for r in rows if r["suspended"])
        boxes = {"1": 0, "2": 0, "3": 0, "4": 0, "5": 0}
        stabilities: list[float] = []
        needs_care = 0
        for c in active_cards:
            b = str(leitner_box(c))
            boxes[b] = boxes.get(b, 0) + 1
            if float(c.get("stability") or 0.0) > 0:
                stabilities.append(float(c["stability"]))
            if is_leech(c.get("lapses"), threshold=MEMORY_LEECH_THRESHOLD):
                needs_care += 1

        total_30d = len(rev_rows)
        recalled_30d = sum(1 for r in rev_rows if int(r["grade"] or 0) >= 2)
        rate_pct = round((recalled_30d / total_30d) * 100) if total_30d > 0 else None

        return {
            "forecast": forecast_due_load(active_cards, days=7, tz_name=eff_tz),
            "leitner_boxes": boxes,
            "counts": {
                "total": len(rows),
                "active": len(active_cards),
                "paused": paused_count,
                "needs_care": needs_care,
            },
            "recall_30d": {
                "total": total_30d,
                "recalled": recalled_30d,
                "rate_pct": rate_pct,
            },
            "median_stability_days": round(median(stabilities), 1) if stabilities else 0.0,
            "streak_days": self.compute_streak_days(user_id, tz_name=eff_tz),
        }

    # ── Cross-App Bridge Queries ──

    def get_summary_for_source(
        self,
        user_id: str,
        *,
        source_app: str = "",
        tz_name: str | None = None,
    ) -> dict[str, Any]:
        now_iso = utc_now_iso()
        day_start_iso = self._day_start_iso(tz_name)
        decks = self.list_decks(user_id, tz_name=tz_name)
        clean_src = source_app.strip().lower()
        with self.connect() as conn:
            reviewed_today = int(
                conn.execute(
                    "SELECT COUNT(*) FROM review_logs WHERE user_id = ? AND reviewed_at >= ?",
                    (user_id, day_start_iso),
                ).fetchone()[0]
            )
            if clean_src:
                src_rows = conn.execute(
                    """SELECT c.source_id, d.name AS deck_name, c.state, c.due_at, c.suspended
                       FROM cards c
                       JOIN decks d ON d.id = c.deck_id
                       WHERE c.user_id = ? AND c.source_app = ?""",
                    (user_id, clean_src),
                ).fetchall()
            else:
                src_rows = conn.execute(
                    """SELECT c.source_id, d.name AS deck_name, c.state, c.due_at, c.suspended
                       FROM cards c
                       JOIN decks d ON d.id = c.deck_id
                       WHERE c.user_id = ?""",
                    (user_id,),
                ).fetchall()

        by_source_id: dict[str, int] = defaultdict(int)
        by_deck: dict[str, dict[str, int]] = {}
        src_due = 0
        src_total = 0
        for r in src_rows:
            if r["suspended"]:
                continue
            src_total += 1
            sid = str(r["source_id"] or "").strip()
            if sid:
                by_source_id[sid] += 1
            is_due = str(r["state"]) == "new" or str(r["due_at"]) <= now_iso
            if is_due:
                src_due += 1

        for d in decks:
            by_deck[d["name"]] = {
                "deck_id": d["id"],
                "total": int(d["active_cards"]),
                "due": int(d["due_total"]),
                "due_review": int(d["due_review_count"]),
                "new_available": int(d["new_available_count"]),
            }

        return {
            "due_count": src_due if clean_src else sum(int(d["due_total"]) for d in decks),
            "global_due_count": sum(int(d["due_total"]) for d in decks),
            "total_cards": src_total if clean_src else sum(int(d["active_cards"]) for d in decks),
            "reviewed_today": reviewed_today,
            "by_source_id": dict(by_source_id),
            "by_deck": by_deck,
        }

    def list_cards_for_source(
        self,
        user_id: str,
        *,
        source_app: str,
        source_id: str = "",
    ) -> list[dict[str, Any]]:
        clauses = ["c.user_id = ?", "c.source_app = ?"]
        params: list[Any] = [user_id, source_app.strip().lower()]
        if source_id:
            clauses.append("c.source_id = ?")
            params.append(source_id.strip())
        with self.connect() as conn:
            rows = conn.execute(
                f"""SELECT {_CARD_SELECT}
                    FROM cards c
                    JOIN decks d ON d.id = c.deck_id
                    WHERE {' AND '.join(clauses)}
                    ORDER BY c.created_at DESC LIMIT 300""",
                params,
            ).fetchall()
        return [self._serialize_card(r) for r in rows]

    # ── Export & Cleanup ──

    def export_user_data(self, user_id: str) -> dict[str, Any]:
        decks = self.list_decks(user_id, include_archived=True)
        cards = self.list_cards(user_id, include_suspended=True, limit=5000)
        with self.connect() as conn:
            logs = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM review_logs WHERE user_id = ? ORDER BY reviewed_at DESC LIMIT 5000",
                    (user_id,),
                ).fetchall()
            ]
        return {
            "exported_at": utc_now_iso(),
            "decks": decks,
            "cards": cards,
            "review_logs": logs,
        }

    def clear_user_data(self, user_id: str) -> None:
        with self.transaction() as conn:
            for tbl in ("review_logs", "cards", "decks", "advisor_messages", "advisor_threads", "ai_usage"):
                conn.execute(f"DELETE FROM {tbl} WHERE user_id = ?", (user_id,))
