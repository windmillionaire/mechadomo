"""Library CRUD, search, deduplication, and sync state persistence for Picks."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from typing import Any

from app.db.schema import (
    STACK_CAPS,
    VALID_MEDIA,
    VALID_RATINGS,
    VALID_STATUSES,
    BasePicksDB,
    StackCapError,
    _clean_genres,
    _clean_rating,
    _clean_year,
    _json_loads,
    _row_to_item,
    new_id,
    normalize_key,
    parse_length_value,
    sanitize_http_url,
    utc_now,
)


class LibraryMixin(BasePicksDB):
    """Library item storage, filtering, dedupe index, and external sync state."""

    def _match_item_in_conn(
        self,
        conn: sqlite3.Connection,
        user_email: str,
        medium: str,
        *,
        title: str = "",
        creator: str = "",
        external_id: str = "",
    ) -> dict[str, Any] | None:
        if external_id.strip():
            row = conn.execute(
                "SELECT * FROM library_items WHERE user_email = ? AND external_id = ? LIMIT 1",
                (user_email, external_id.strip()),
            ).fetchone()
            if row:
                return _row_to_item(row)

        t_norm = normalize_key(title, strip_article=True)
        if not t_norm:
            return None
        c_norm = normalize_key(creator)
        if c_norm:
            row = conn.execute(
                """
                SELECT * FROM library_items
                WHERE user_email = ? AND medium = ? AND title_norm = ? AND creator_norm = ?
                LIMIT 1
                """,
                (user_email, medium, t_norm, c_norm),
            ).fetchone()
            if row:
                return _row_to_item(row)

        rows = conn.execute(
            """
            SELECT * FROM library_items
            WHERE user_email = ? AND medium = ? AND title_norm = ?
            """,
            (user_email, medium, t_norm),
        ).fetchall()
        if not rows:
            return None
        if not c_norm:
            return _row_to_item(rows[0])
        # Partial creator match (e.g. "Min Jin Lee" vs "Lee, Min Jin" or first/last token overlap)
        c_tokens = {tok for tok in c_norm.split() if len(tok) > 1}
        for row in rows:
            rc = str(row["creator_norm"] or "")
            if not rc:
                return _row_to_item(row)
            r_tokens = {tok for tok in rc.split() if len(tok) > 1}
            if c_tokens and r_tokens and (c_tokens & r_tokens):
                return _row_to_item(row)
        return None

    def find_matching_item(
        self,
        user_email: str,
        medium: str,
        *,
        title: str = "",
        creator: str = "",
        external_id: str = "",
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            return self._match_item_in_conn(
                conn,
                user_email,
                medium,
                title=title,
                creator=creator,
                external_id=external_id,
            )

    @staticmethod
    def _count_pinned_in_conn(
        conn: sqlite3.Connection,
        user_email: str,
        medium: str,
        *,
        exclude_id: str | None = None,
    ) -> int:
        if exclude_id:
            row = conn.execute(
                """
                SELECT COUNT(*) FROM library_items
                WHERE user_email = ? AND medium = ? AND status = 'want'
                  AND stack_rank IS NOT NULL AND id != ?
                """,
                (user_email, medium, exclude_id),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT COUNT(*) FROM library_items
                WHERE user_email = ? AND medium = ? AND status = 'want'
                  AND stack_rank IS NOT NULL
                """,
                (user_email, medium),
            ).fetchone()
        return int(row[0]) if row else 0

    @staticmethod
    def _next_stack_rank_in_conn(conn: sqlite3.Connection, user_email: str, medium: str) -> int:
        row = conn.execute(
            """
            SELECT MAX(stack_rank) FROM library_items
            WHERE user_email = ? AND medium = ? AND status = 'want' AND stack_rank IS NOT NULL
            """,
            (user_email, medium),
        ).fetchone()
        current_max = int(row[0]) if (row and row[0] is not None) else 0
        return current_max + 1

    def list_stack_items(self, user_email: str, medium: str) -> list[dict[str, Any]]:
        if medium not in VALID_MEDIA:
            return []
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM library_items
                WHERE user_email = ? AND medium = ? AND status = 'want' AND stack_rank IS NOT NULL
                ORDER BY stack_rank ASC, updated_at DESC, id ASC
                """,
                (user_email, medium),
            ).fetchall()
        return [_row_to_item(r) for r in rows]

    def get_item(self, user_email: str, item_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM library_items WHERE user_email = ? AND id = ?",
                (user_email, item_id),
            ).fetchone()
            return _row_to_item(row) if row else None

    def upsert_item(
        self,
        user_email: str,
        *,
        medium: str,
        title: str,
        creator: str = "",
        translator: str = "",
        release_year: Any = None,
        genres: Any = None,
        subgenre: str = "",
        description: str = "",
        cover_url: str = "",
        trailer_url: str = "",
        runtime_or_pages: str = "",
        status: str = "want",
        rating: str = "",
        pass_reason: str = "",
        notes: str = "",
        source: str = "manual",
        external_id: str = "",
        external_url: str = "",
        external_sync_status: str | None = None,
        mark_consumed_sync_pending: bool = False,
        mark_sync_pending: bool = False,
        item_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Insert or update a library item. Returns (item_dict, created)."""
        if medium not in VALID_MEDIA:
            raise ValueError(f"Unsupported medium: {medium}")
        clean_title = " ".join(str(title or "").split())[:240]
        if not clean_title:
            raise ValueError("Title is required.")
        clean_status = status if status in VALID_STATUSES else "want"
        clean_rating = _clean_rating(rating)
        clean_creator = " ".join(str(creator or "").split())[:180]
        clean_genres = _clean_genres(genres)
        clean_year = _clean_year(release_year)
        t_norm = normalize_key(clean_title, strip_article=True)
        c_norm = normalize_key(clean_creator)
        now = utc_now()

        clean_cover = sanitize_http_url(cover_url)
        clean_trailer = sanitize_http_url(trailer_url)
        clean_ext_url = sanitize_http_url(external_url)

        with self.transaction() as conn:
            existing: dict[str, Any] | None = None
            if item_id:
                existing = self.get_item(user_email, item_id)
            if existing is None:
                existing = self.find_matching_item(
                    user_email,
                    medium,
                    title=clean_title,
                    creator=clean_creator,
                    external_id=external_id,
                )

            if existing is not None:
                merged_creator = clean_creator or existing["creator"]
                merged_translator = translator.strip() or existing["translator"]
                merged_year = clean_year if clean_year is not None else existing["release_year"]
                merged_genres = clean_genres if clean_genres else existing["genres"]
                merged_subgenre = subgenre.strip() or existing["subgenre"]
                merged_desc = description.strip() or existing["description"]
                merged_cover = clean_cover or sanitize_http_url(existing["cover_url"])
                merged_trailer = clean_trailer or sanitize_http_url(existing["trailer_url"])
                merged_runtime = runtime_or_pages.strip() or existing["runtime_or_pages"]
                merged_rating = clean_rating if (rating != "" or clean_status != "consumed") else existing["rating"]
                if clean_status != "consumed" and rating == "":
                    merged_rating = existing["rating"]
                merged_pass_reason = pass_reason.strip() if clean_status == "passed" else ""
                merged_notes = notes if notes != "" else existing["notes"]
                merged_ext_id = external_id.strip() or existing["external_id"]
                merged_ext_url = clean_ext_url or sanitize_http_url(existing["external_url"])
                consumed_at = existing["consumed_at"]
                if clean_status == "consumed" and not consumed_at:
                    consumed_at = now
                next_stack_rank = existing["stack_rank"] if clean_status == "want" else None
                next_in_progress = 1 if (clean_status == "want" and existing["in_progress"]) else 0

                sync_status = existing["external_sync_status"]
                sync_error = existing["external_sync_error"]
                synced_at = existing["external_synced_at"]
                if external_sync_status is not None:
                    sync_status = external_sync_status
                    if external_sync_status == "synced":
                        sync_error = ""
                        synced_at = now
                elif mark_sync_pending or (mark_consumed_sync_pending and clean_status == "consumed"):
                    sync_status = "pending"
                    sync_error = ""

                conn.execute(
                    """
                    UPDATE library_items
                    SET title = ?, title_norm = ?, creator = ?, creator_norm = ?,
                        translator = ?, release_year = ?, genres_json = ?, subgenre = ?,
                        description = ?, cover_url = ?, trailer_url = ?, runtime_or_pages = ?,
                        status = ?, rating = ?, pass_reason = ?, notes = ?,
                        external_id = ?, external_url = ?,
                        external_sync_status = ?, external_sync_error = ?, external_synced_at = ?,
                        consumed_at = ?, stack_rank = ?, in_progress = ?, updated_at = ?
                    WHERE id = ? AND user_email = ?
                    """,
                    (
                        clean_title,
                        t_norm,
                        merged_creator,
                        normalize_key(merged_creator),
                        merged_translator[:160],
                        merged_year,
                        json.dumps(merged_genres, ensure_ascii=False),
                        merged_subgenre[:140],
                        merged_desc[:2000],
                        merged_cover[:800],
                        merged_trailer[:800],
                        merged_runtime[:80],
                        clean_status,
                        merged_rating,
                        merged_pass_reason[:120],
                        merged_notes[:2000],
                        merged_ext_id[:120],
                        merged_ext_url[:800],
                        sync_status,
                        sync_error[:500],
                        synced_at,
                        consumed_at,
                        next_stack_rank,
                        next_in_progress,
                        now,
                        existing["id"],
                        user_email,
                    ),
                )
                updated = self.get_item(user_email, existing["id"])
                assert updated is not None
                return updated, False

            new_item_id = new_id("itm")
            consumed_at = now if clean_status == "consumed" else ""
            sync_status = external_sync_status or (
                "pending"
                if (mark_sync_pending or (mark_consumed_sync_pending and clean_status == "consumed"))
                else ""
            )
            synced_at = now if sync_status == "synced" else ""
            conn.execute(
                """
                INSERT INTO library_items (
                    id, user_email, medium, title, title_norm, creator, creator_norm,
                    translator, release_year, genres_json, subgenre, description,
                    cover_url, trailer_url, runtime_or_pages, status, rating,
                    pass_reason, notes, source, external_id, external_url,
                    external_sync_status, external_sync_error, external_synced_at,
                    consumed_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_item_id,
                    user_email,
                    medium,
                    clean_title,
                    t_norm,
                    clean_creator,
                    c_norm,
                    translator.strip()[:160],
                    clean_year,
                    json.dumps(clean_genres, ensure_ascii=False),
                    subgenre.strip()[:140],
                    description.strip()[:2000],
                    clean_cover,
                    clean_trailer,
                    runtime_or_pages.strip()[:80],
                    clean_status,
                    clean_rating,
                    pass_reason.strip()[:120] if clean_status == "passed" else "",
                    notes.strip()[:2000],
                    source[:40],
                    external_id.strip()[:120],
                    clean_ext_url,
                    sync_status,
                    "",
                    synced_at,
                    consumed_at,
                    now,
                    now,
                ),
            )
            created_item = self.get_item(user_email, new_item_id)
            assert created_item is not None
            return created_item, True

    def patch_item(
        self,
        user_email: str,
        item_id: str,
        updates: dict[str, Any],
        *,
        mark_consumed_sync_pending: bool = False,
        touch_updated_at: bool = True,
    ) -> dict[str, Any] | None:
        with self.transaction() as conn:
            existing = self.get_item(user_email, item_id)
            if not existing:
                return None
            now = utc_now()
            title = " ".join(str(updates.get("title", existing["title"]) or "").split())[:240] or existing["title"]
            creator = " ".join(str(updates.get("creator", existing["creator"]) or "").split())[:180]
            translator = str(updates.get("translator", existing["translator"]) or "").strip()[:160]
            release_year = (
                _clean_year(updates["release_year"])
                if "release_year" in updates
                else existing["release_year"]
            )
            genres = _clean_genres(updates["genres"]) if "genres" in updates else existing["genres"]
            subgenre = str(updates.get("subgenre", existing["subgenre"]) or "").strip()[:140]
            description = str(updates.get("description", existing["description"]) or "").strip()[:2000]
            cover_url = (
                sanitize_http_url(updates["cover_url"])
                if "cover_url" in updates
                else sanitize_http_url(existing["cover_url"])
            )
            trailer_url = (
                sanitize_http_url(updates["trailer_url"])
                if "trailer_url" in updates
                else sanitize_http_url(existing["trailer_url"])
            )
            runtime_or_pages = str(
                updates.get("runtime_or_pages", existing["runtime_or_pages"]) or ""
            ).strip()[:80]
            status = updates.get("status", existing["status"])
            if status not in VALID_STATUSES:
                status = existing["status"]
            rating = (
                _clean_rating(updates["rating"]) if "rating" in updates else existing["rating"]
            )
            pass_reason = (
                str(updates.get("pass_reason", existing["pass_reason"]) or "").strip()[:120]
                if status == "passed"
                else ""
            )
            notes = str(updates.get("notes", existing["notes"]) or "").strip()[:2000]
            consumed_at = existing["consumed_at"]
            if status == "consumed" and not consumed_at:
                consumed_at = now
            elif status != "consumed" and existing["status"] == "consumed":
                consumed_at = ""

            medium = str(existing["medium"])
            stack_rank: int | None = existing["stack_rank"]
            in_progress = bool(existing["in_progress"])

            if status != "want":
                if "stack_rank" in updates and updates["stack_rank"] is not None:
                    raise ValueError("Only items in your Next list can be pinned to the active stack.")
                if "in_progress" in updates and bool(updates["in_progress"]):
                    raise ValueError("Only items in your Next list can be marked in progress.")
                stack_rank = None
                in_progress = False
            else:
                if "stack_rank" in updates:
                    raw_rank = updates["stack_rank"]
                    if raw_rank is None:
                        stack_rank = None
                    else:
                        if isinstance(raw_rank, bool):
                            raise ValueError("stack_rank must be a positive integer or null.")
                        try:
                            parsed_rank = int(raw_rank)
                        except (TypeError, ValueError) as exc:
                            raise ValueError("stack_rank must be a positive integer or null.") from exc
                        if parsed_rank < 1 or parsed_rank > 10_000:
                            raise ValueError("stack_rank must be between 1 and 10000.")
                        stack_rank = parsed_rank

                explicitly_unpinned = "stack_rank" in updates and updates["stack_rank"] is None
                if "in_progress" in updates and updates["in_progress"] is not None:
                    next_in_prog = bool(updates["in_progress"])
                    if explicitly_unpinned and next_in_prog:
                        raise ValueError("Cannot mark an unpinned item in progress.")
                    in_progress = next_in_prog
                    if in_progress and stack_rank is None:
                        stack_rank = self._next_stack_rank_in_conn(conn, user_email, medium)
                elif explicitly_unpinned:
                    in_progress = False

                if stack_rank is not None:
                    cap = STACK_CAPS.get(medium, 3)
                    other_pinned = self._count_pinned_in_conn(
                        conn, user_email, medium, exclude_id=item_id
                    )
                    if other_pinned >= cap:
                        stack_name = "On the Nightstand" if medium == "book" else "Up Next Queue"
                        raise StackCapError(
                            f"{stack_name} is full ({cap}/{cap}). Finish or shelve one item first."
                        )

            sync_status = existing["external_sync_status"]
            sync_error = existing["external_sync_error"]
            if mark_consumed_sync_pending and status == "consumed":
                sync_status = "pending"
                sync_error = ""

            conn.execute(
                """
                UPDATE library_items
                SET title = ?, title_norm = ?, creator = ?, creator_norm = ?,
                    translator = ?, release_year = ?, genres_json = ?, subgenre = ?,
                    description = ?, cover_url = ?, trailer_url = ?, runtime_or_pages = ?,
                    status = ?, rating = ?, pass_reason = ?, notes = ?,
                    external_sync_status = ?, external_sync_error = ?,
                    consumed_at = ?, stack_rank = ?, in_progress = ?, updated_at = ?
                WHERE id = ? AND user_email = ?
                """,
                (
                    title,
                    normalize_key(title, strip_article=True),
                    creator,
                    normalize_key(creator),
                    translator,
                    release_year,
                    json.dumps(genres, ensure_ascii=False),
                    subgenre,
                    description,
                    cover_url,
                    trailer_url,
                    runtime_or_pages,
                    status,
                    rating,
                    pass_reason,
                    notes,
                    sync_status,
                    sync_error,
                    consumed_at,
                    stack_rank,
                    1 if in_progress else 0,
                    now if touch_updated_at else existing["updated_at"],
                    item_id,
                    user_email,
                ),
            )
            return self.get_item(user_email, item_id)

    def delete_item(self, user_email: str, item_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM library_items WHERE id = ? AND user_email = ?",
                (item_id, user_email),
            )
            return cur.rowcount > 0

    def restore_item_snapshot(
        self,
        user_email: str,
        item_id: str,
        snapshot: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Restore a library item to an exact prior snapshot (used for 10s compensating proposal Undo)."""
        with self.transaction() as conn:
            existing = self.get_item(user_email, item_id)
            if not existing:
                return None
            title = " ".join(str(snapshot.get("title") or existing["title"]).split())[:240] or existing["title"]
            creator = " ".join(str(snapshot.get("creator") or "").split())[:180]
            translator = str(snapshot.get("translator") or "").strip()[:160]
            release_year = _clean_year(snapshot.get("release_year"))
            genres = _clean_genres(snapshot.get("genres"))
            subgenre = str(snapshot.get("subgenre") or "").strip()[:140]
            description = str(snapshot.get("description") or "").strip()[:2000]
            cover_url = sanitize_http_url(snapshot.get("cover_url"))
            trailer_url = sanitize_http_url(snapshot.get("trailer_url"))
            runtime_or_pages = str(snapshot.get("runtime_or_pages") or "").strip()[:80]
            status = str(snapshot.get("status") or existing["status"])
            if status not in VALID_STATUSES:
                status = existing["status"]
            rating = _clean_rating(snapshot.get("rating"))
            pass_reason = str(snapshot.get("pass_reason") or "").strip()[:120] if status == "passed" else ""
            notes = str(snapshot.get("notes") or "").strip()[:2000]
            ext_status = str(snapshot.get("external_sync_status") or "")
            ext_error = str(snapshot.get("external_sync_error") or "")[:500]
            consumed_at = str(snapshot.get("consumed_at") or "")
            raw_rank = snapshot.get("stack_rank")
            restored_rank: int | None = None
            restored_in_prog = 0
            if status == "want" and raw_rank is not None:
                medium = str(existing["medium"])
                cap = STACK_CAPS.get(medium, 3)
                if self._count_pinned_in_conn(conn, user_email, medium, exclude_id=item_id) < cap:
                    try:
                        parsed = int(raw_rank)
                        if parsed >= 1:
                            restored_rank = parsed
                            restored_in_prog = 1 if snapshot.get("in_progress") else 0
                    except (TypeError, ValueError):
                        restored_rank = None
                        restored_in_prog = 0
            now = utc_now()
            conn.execute(
                """
                UPDATE library_items
                SET title = ?, title_norm = ?, creator = ?, creator_norm = ?,
                    translator = ?, release_year = ?, genres_json = ?, subgenre = ?,
                    description = ?, cover_url = ?, trailer_url = ?, runtime_or_pages = ?,
                    status = ?, rating = ?, pass_reason = ?, notes = ?,
                    external_sync_status = ?, external_sync_error = ?,
                    consumed_at = ?, stack_rank = ?, in_progress = ?, updated_at = ?
                WHERE id = ? AND user_email = ?
                """,
                (
                    title,
                    normalize_key(title, strip_article=True),
                    creator,
                    normalize_key(creator),
                    translator,
                    release_year,
                    json.dumps(genres, ensure_ascii=False),
                    subgenre,
                    description,
                    cover_url,
                    trailer_url,
                    runtime_or_pages,
                    status,
                    rating,
                    pass_reason,
                    notes,
                    ext_status,
                    ext_error,
                    consumed_at,
                    restored_rank,
                    restored_in_prog,
                    now,
                    item_id,
                    user_email,
                ),
            )
            return self.get_item(user_email, item_id)

    def list_items(
        self,
        user_email: str,
        *,
        medium: str | None = None,
        status: str | None = None,
        rating: str | None = None,
        genre: str | None = None,
        search: str = "",
        sort: str | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        where = ["user_email = ?"]
        params: list[Any] = [user_email]
        if medium in VALID_MEDIA:
            where.append("medium = ?")
            params.append(medium)
        if status in VALID_STATUSES:
            where.append("status = ?")
            params.append(status)
        if rating and rating in VALID_RATINGS:
            where.append("rating = ?")
            params.append(rating)
        if genre and genre.strip():
            where.append("LOWER(genres_json) LIKE ?")
            params.append(f'%"{genre.strip().casefold()}"%')
        if search.strip():
            q = f"%{search.strip().casefold()}%"
            where.append(
                "(LOWER(title) LIKE ? OR LOWER(creator) LIKE ? OR LOWER(subgenre) LIKE ? OR LOWER(notes) LIKE ?)"
            )
            params.extend([q, q, q, q])

        clause = " AND ".join(where)
        norm_sort = str(sort or "").strip().lower()
        clamped_limit = max(1, min(limit, 2000))
        clamped_offset = max(0, offset)

        with self.connect() as conn:
            total = int(
                conn.execute(f"SELECT COUNT(*) FROM library_items WHERE {clause}", params).fetchone()[0]
            )
            if norm_sort == "shortest":
                rows = conn.execute(
                    f"SELECT * FROM library_items WHERE {clause}",
                    params,
                ).fetchall()
                items = [_row_to_item(r) for r in rows]
                items.sort(
                    key=lambda it: (
                        1 if parse_length_value(it.get("runtime_or_pages"), str(it.get("medium") or "")) is None else 0,
                        parse_length_value(it.get("runtime_or_pages"), str(it.get("medium") or "")) or 0,
                        str(it.get("title") or "").casefold(),
                        str(it.get("id") or ""),
                    )
                )
                return items[clamped_offset : clamped_offset + clamped_limit], total

            if norm_sort == "recent":
                order_sql = "created_at DESC, updated_at DESC, id DESC"
            elif norm_sort == "year":
                order_sql = (
                    "CASE WHEN release_year IS NULL THEN 1 ELSE 0 END ASC, "
                    "release_year ASC, LOWER(title) ASC, id ASC"
                )
            elif norm_sort == "title":
                order_sql = "LOWER(title) ASC, id ASC"
            else:
                order_sql = (
                    "CASE status WHEN 'want' THEN 0 WHEN 'consumed' THEN 1 ELSE 2 END, "
                    "CASE rating WHEN 'Great' THEN 0 WHEN 'Good' THEN 1 WHEN 'Meh' THEN 2 WHEN 'Bad' THEN 3 ELSE 4 END, "
                    "updated_at DESC"
                )

            rows = conn.execute(
                f"""
                SELECT * FROM library_items
                WHERE {clause}
                ORDER BY {order_sql}
                LIMIT ? OFFSET ?
                """,
                [*params, clamped_limit, clamped_offset],
            ).fetchall()
        return [_row_to_item(r) for r in rows], total

    def count_genres(
        self,
        user_email: str,
        *,
        medium: str | None = None,
        status: str | None = None,
        rating: str | None = None,
        search: str = "",
    ) -> list[dict[str, Any]]:
        where = ["user_email = ?"]
        params: list[Any] = [user_email]
        if medium in VALID_MEDIA:
            where.append("medium = ?")
            params.append(medium)
        if status in VALID_STATUSES:
            where.append("status = ?")
            params.append(status)
        if rating and rating in VALID_RATINGS:
            where.append("rating = ?")
            params.append(rating)
        if search.strip():
            q = f"%{search.strip().casefold()}%"
            where.append(
                "(LOWER(title) LIKE ? OR LOWER(creator) LIKE ? OR LOWER(subgenre) LIKE ? OR LOWER(notes) LIKE ?)"
            )
            params.extend([q, q, q, q])
        clause = " AND ".join(where)
        counts: Counter[str] = Counter()
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT genres_json FROM library_items WHERE {clause}",
                params,
            ).fetchall()
        for row in rows:
            for g in _json_loads(row["genres_json"], []):
                name = str(g or "").strip()
                if name:
                    counts[name] += 1
        return [
            {"name": name, "count": cnt}
            for name, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]

    def list_pending_sync_items(self, user_email: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM library_items
                WHERE user_email = ?
                  AND status IN ('want', 'consumed')
                  AND external_sync_status IN ('pending', 'error')
                ORDER BY updated_at ASC
                """,
                (user_email,),
            ).fetchall()
        return [_row_to_item(r) for r in rows]

    def update_item_sync_state(
        self,
        user_email: str,
        item_id: str,
        *,
        status: str,
        external_id: str = "",
        external_url: str = "",
        error: str = "",
    ) -> None:
        now = utc_now()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT external_id, external_url, external_synced_at FROM library_items WHERE id = ? AND user_email = ?",
                (item_id, user_email),
            ).fetchone()
            if not row:
                return
            ext_id = external_id.strip() or row["external_id"]
            ext_url = sanitize_http_url(external_url) or sanitize_http_url(row["external_url"])
            synced_at = now if status == "synced" else row["external_synced_at"]
            conn.execute(
                """
                UPDATE library_items
                SET external_id = ?, external_url = ?,
                    external_sync_status = ?, external_sync_error = ?,
                    external_synced_at = ?
                WHERE id = ? AND user_email = ?
                """,
                (ext_id, ext_url, status, error[:500], synced_at, item_id, user_email),
            )

    def build_dedupe_index(self, user_email: str, medium: str) -> dict[str, list[dict[str, Any]]]:
        """Fast lookup map keyed by normalized title -> items for deterministic deduplication."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM library_items WHERE user_email = ? AND medium = ?",
                (user_email, medium),
            ).fetchall()
        idx: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            item = _row_to_item(r)
            idx.setdefault(item["title_norm"], []).append(item)
        return idx

    def export_items(self, user_email: str, medium: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            return self._all_items(conn, user_email, medium)
