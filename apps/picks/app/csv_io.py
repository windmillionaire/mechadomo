"""Generic CSV import and export for Picks (Books & Movies)."""

from __future__ import annotations

import csv
import io
from typing import Any

from app.db import VALID_MEDIA, VALID_STATUSES, PicksDB, sanitize_http_url
from app.media_verify import persisted_trailer_url

_RATING_NUMERIC_MAP = {
    "5": "Great",
    "4.5": "Great",
    "4": "Good",
    "3.5": "Good",
    "3": "Meh",
    "2.5": "Meh",
    "2": "Bad",
    "1.5": "Bad",
    "1": "Bad",
    "0.5": "Bad",
}

_TRUTHY = {"true", "1", "yes", "y", "read", "watched", "finished", "completed", "done"}


def _pick_col(row: dict[str, str], candidates: tuple[str, ...]) -> str:
    lower_map = {k.strip().casefold(): (v or "").strip() for k, v in row.items() if k is not None}
    for cand in candidates:
        val = lower_map.get(cand)
        if val:
            return val
    return ""


def _parse_rating(raw: str) -> str:
    clean = raw.strip()
    if not clean:
        return ""
    if clean in _RATING_NUMERIC_MAP:
        return _RATING_NUMERIC_MAP[clean]
    low = clean.casefold()
    for label in ("Great", "Good", "Meh", "Bad"):
        if low == label.casefold():
            return label
    # Star symbols like ★★★★★
    stars = clean.count("★")
    if stars >= 5:
        return "Great"
    if stars == 4:
        return "Good"
    if stars == 3:
        return "Meh"
    if 1 <= stars <= 2:
        return "Bad"
    return ""


def import_csv_text(
    db: PicksDB,
    user_email: str,
    medium: str,
    csv_text: str,
) -> dict[str, Any]:
    if medium not in VALID_MEDIA:
        raise ValueError(f"Unsupported medium: {medium}")
    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
    if not reader.fieldnames:
        raise ValueError("CSV file has no header row.")

    created = 0
    updated = 0
    skipped = 0
    for row in reader:
        title = _pick_col(row, ("title", "name", "book title", "film", "movie"))
        if not title:
            skipped += 1
            continue
        creator = _pick_col(
            row,
            ("author", "authors", "creator")
            if medium == "book"
            else ("director", "directors", "creator"),
        )
        translator = _pick_col(row, ("translator",)) if medium == "book" else ""
        year = _pick_col(
            row,
            ("release year", "year", "original publication year", "year published", "release_year"),
        )
        genre_raw = _pick_col(row, ("genre", "genres", "bookshelves", "shelf", "tags"))
        subgenre = _pick_col(row, ("subgenre", "sub-genre"))
        description = _pick_col(row, ("description", "summary", "synopsis"))
        notes = _pick_col(row, ("notes",))
        trailer = (
            persisted_trailer_url(
                sanitize_http_url(_pick_col(row, ("trailer", "trailer_url", "trailer url")))
            )
            if medium == "movie"
            else ""
        )
        cover = sanitize_http_url(_pick_col(row, ("cover", "cover_url", "cover url", "poster", "poster_url")))
        external_url = sanitize_http_url(_pick_col(row, ("external_url", "url", "link")))
        rating_raw = _pick_col(row, ("rating", "my rating", "score"))
        rating = _parse_rating(rating_raw)
        consumed_raw = _pick_col(
            row,
            ("read", "watched", "status", "exclusive shelf", "consumed"),
        ).casefold()

        explicit_status = _pick_col(row, ("status",)).casefold()
        if explicit_status in VALID_STATUSES:
            status = explicit_status
        elif consumed_raw in {"passed", "pass", "dnf", "skipped"}:
            status = "passed"
        elif consumed_raw in _TRUTHY or (rating and consumed_raw not in {"want", "to-read", "watchlist", "false", "0", "no"}):
            status = "consumed"
        else:
            status = "want"

        _, was_created = db.upsert_item(
            user_email,
            medium=medium,
            title=title,
            creator=creator,
            translator=translator,
            release_year=year,
            genres=genre_raw,
            subgenre=subgenre,
            description=description,
            notes=notes,
            cover_url=cover,
            trailer_url=trailer,
            external_url=external_url,
            status=status,
            rating=rating,
            source="csv",
            mark_consumed_sync_pending=False,
        )
        if was_created:
            created += 1
        else:
            updated += 1

    return {
        "medium": medium,
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "total_processed": created + updated,
    }


def export_csv_text(items: list[dict[str, Any]], medium: str) -> str:
    buf = io.StringIO()
    if medium == "book":
        fields = [
            "Title",
            "Author",
            "Translator",
            "Release Year",
            "Genre",
            "Subgenre",
            "Read",
            "Rating",
            "Status",
            "Description",
            "Notes",
        ]
    else:
        fields = [
            "Name",
            "Director",
            "Release Year",
            "Genre",
            "Subgenre",
            "Trailer",
            "Watched",
            "Rating",
            "Status",
            "Description",
            "Notes",
        ]
    writer = csv.DictWriter(buf, fieldnames=fields)
    writer.writeheader()
    for it in items:
        genres = ", ".join(it.get("genres") or [])
        consumed = "true" if it.get("status") == "consumed" else "false"
        if medium == "book":
            writer.writerow(
                {
                    "Title": it.get("title", ""),
                    "Author": it.get("creator", ""),
                    "Translator": it.get("translator", ""),
                    "Release Year": it.get("release_year") or "",
                    "Genre": genres,
                    "Subgenre": it.get("subgenre", ""),
                    "Read": consumed,
                    "Rating": it.get("rating", ""),
                    "Status": it.get("status", ""),
                    "Description": it.get("description", ""),
                    "Notes": it.get("notes", ""),
                }
            )
        else:
            writer.writerow(
                {
                    "Name": it.get("title", ""),
                    "Director": it.get("creator", ""),
                    "Release Year": it.get("release_year") or "",
                    "Genre": genres,
                    "Subgenre": it.get("subgenre", ""),
                    "Trailer": it.get("trailer_url", ""),
                    "Watched": consumed,
                    "Rating": it.get("rating", ""),
                    "Status": it.get("status", ""),
                    "Description": it.get("description", ""),
                    "Notes": it.get("notes", ""),
                }
            )
    return buf.getvalue()
