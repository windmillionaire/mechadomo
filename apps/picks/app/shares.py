"""Public ShareCard builders for Picks (books & movies from the user's library)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from toolbox_core.shares import (
    ShareAction,
    ShareCard,
    ShareFact,
    ShareOptions,
    SharePreview,
)

from app.db import PicksDB
from app.media_verify import google_search_url, persisted_trailer_url


def _format_picks_subtitle(item: Mapping[str, Any]) -> str:
    parts = [
        str(item.get("creator") or "").strip(),
        str(item["release_year"]) if item.get("release_year") else "",
    ]
    return " · ".join(p for p in parts if p)


def build_picks_share_handlers(
    db: PicksDB,
) -> tuple[
    dict[str, Callable[..., ShareCard | None]],
    dict[str, Callable[..., SharePreview | None]],
]:
    """Return ``(card_builders, preview_builders)`` for Picks ``book`` and ``movie`` items."""

    def _load_owned(user: Mapping[str, Any], item_type: str, item_id: str) -> dict[str, Any] | None:
        item = db.get_item(str(user["email"]), item_id)
        if not item:
            return None
        if str(item.get("medium") or "").strip().lower() != item_type:
            return None
        return item

    def _make_preview(item_type: str) -> Callable[..., SharePreview | None]:
        def _preview(user: Mapping[str, Any], item_id: str) -> SharePreview | None:
            item = _load_owned(user, item_type, item_id)
            if not item:
                return None
            return SharePreview(
                item_type=item_type,
                item_id=str(item["id"]),
                title=str(item.get("title") or ""),
                subtitle=_format_picks_subtitle(item),
                badge="Book Pick" if item_type == "book" else "Movie Pick",
                rating=str(item.get("rating") or ""),
                notes=str(item.get("notes") or ""),
            )

        return _preview

    def _make_builder(item_type: str) -> Callable[..., ShareCard | None]:
        def _build(
            user: Mapping[str, Any],
            item_id: str,
            options: ShareOptions,
        ) -> ShareCard | None:
            item = _load_owned(user, item_type, item_id)
            if not item:
                return None

            is_book = item_type == "book"
            title = str(item.get("title") or "").strip()
            creator = str(item.get("creator") or "").strip()
            year = item.get("release_year")
            length = str(item.get("runtime_or_pages") or "").strip()
            translator = str(item.get("translator") or "").strip() if is_book else ""
            subgenre = str(item.get("subgenre") or "").strip()
            genres = [str(g).strip() for g in (item.get("genres") or []) if str(g).strip()]
            description = str(item.get("description") or "").strip()
            cover_url = str(item.get("cover_url") or "").strip()
            trailer_url = persisted_trailer_url(item.get("trailer_url")) if not is_book else ""
            rating = str(item.get("rating") or "").strip() if options.include_rating else ""

            pills: list[str] = [*genres[:4]]
            if subgenre:
                pills.append(subgenre)
            if length:
                pills.append(length)

            facts: list[ShareFact] = []
            if creator:
                facts.append(ShareFact("Author" if is_book else "Director", creator))
            if translator:
                facts.append(ShareFact("Translator", translator))
            if year:
                facts.append(ShareFact("Released", str(year)))
            if length:
                facts.append(ShareFact("Length" if is_book else "Runtime", length))

            actions: list[ShareAction] = []
            if trailer_url:
                actions.append(ShareAction("Watch Trailer", trailer_url, primary=True))
            lookup = google_search_url(item_type, title, creator)
            actions.append(
                ShareAction(
                    "Look up Book" if is_book else "Look up Movie",
                    lookup,
                    primary=not actions,
                )
            )

            return ShareCard(
                kind=item_type,
                badge="Book Pick" if is_book else "Movie Pick",
                title=title,
                subtitle=_format_picks_subtitle(item),
                rating=rating,
                image_url=cover_url,
                image_alt=f"{title} cover" if cover_url else "",
                meta_pills=tuple(pills),
                facts=tuple(facts),
                description=description,
                personal_note=options.personal_note,
                shared_by=options.shared_by if options.include_byline else "",
                actions=tuple(actions),
                title_slug=title,
            )

        return _build

    card_builders = {
        "book": _make_builder("book"),
        "movie": _make_builder("movie"),
    }
    preview_builders = {
        "book": _make_preview("book"),
        "movie": _make_preview("movie"),
    }
    return card_builders, preview_builders
