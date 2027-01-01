"""Canonical Proposal Envelope v1 registry and 10s compensating Undo handlers for Picks."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field
from toolbox_core.proposals import ProposalApplyResult, ProposalError, ProposalRegistry
from toolbox_core.sample_workspace import is_sample_email

from app.db import VALID_MEDIA, VALID_RATINGS, PicksDB
from app.media_verify import persisted_trailer_url
from app.sync_hooks import ExternalSyncManager

PROPOSAL_FENCE_TAG = "picks-proposal"


@dataclass
class PicksProposalContext:
    user_email: str
    db: PicksDB
    sync_mgr: ExternalSyncManager


class SaveWantPayload(BaseModel):
    medium: str = Field(default="book", description="'book' or 'movie'")
    title: str = Field(min_length=1, max_length=240, description="Canonical book or movie title")
    creator: str = Field(default="", description="Author (books) or Director (movies)")
    translator: str = Field(default="", description="Translator name for translated books")
    release_year: int | str | None = Field(default=None, description="Original publication or release year")
    genres: list[str] | str = Field(default_factory=list, description="1-3 primary genres")
    subgenre: str = Field(default="", description="Crisp 2-5 word subgenre")
    description: str = Field(default="", description="Short spoiler-free premise")
    cover_url: str = Field(default="", description="Verified cover or poster URL if known")
    trailer_url: str = Field(default="", description="Trailer URL for movies if known")
    runtime_or_pages: str = Field(default="", description="Approximate runtime or page count")
    notes: str = Field(default="", description="Optional note")


class LogConsumedPayload(SaveWantPayload):
    rating: str = Field(default="", description="Optional rating: Great, Good, Meh, or Bad")


class StartTrailPayload(BaseModel):
    medium: str = Field(default="book", description="'book' or 'movie'")
    query: str = Field(default="", description="Steering prompt or vibe for the new exploration trail")
    genre: str = Field(default="", description="Optional primary genre seed")


def _apply_library_mutation(
    payload: SaveWantPayload | LogConsumedPayload,
    ctx: PicksProposalContext,
    *,
    action: str,
    status: str,
) -> ProposalApplyResult:
    medium = str(payload.medium or "book").strip().lower()
    if medium not in VALID_MEDIA:
        medium = "book"

    rating = ""
    if isinstance(payload, LogConsumedPayload):
        raw_rating = str(payload.rating or "").strip()
        if raw_rating:
            lookup = {r.casefold(): r for r in VALID_RATINGS}
            rating = lookup.get(raw_rating.casefold(), "")

    existing = ctx.db.find_matching_item(
        ctx.user_email,
        medium,
        title=payload.title,
        creator=payload.creator,
    )
    hook_active = ctx.sync_mgr.hook_path.is_file() and not is_sample_email(ctx.user_email)
    queue_wb = hook_active and status == "consumed"

    try:
        item, created = ctx.db.upsert_item(
            ctx.user_email,
            medium=medium,
            title=payload.title,
            creator=payload.creator,
            translator=payload.translator,
            release_year=payload.release_year,
            genres=payload.genres,
            subgenre=payload.subgenre,
            description=payload.description,
            cover_url=payload.cover_url,
            trailer_url=persisted_trailer_url(payload.trailer_url) if medium == "movie" else "",
            runtime_or_pages=payload.runtime_or_pages,
            status=status,
            rating=rating,
            notes=payload.notes,
            source="advisor",
            mark_consumed_sync_pending=queue_wb,
        )
    except ValueError as exc:
        raise ProposalError(str(exc), status_code=400) from exc

    if queue_wb:
        ctx.sync_mgr.schedule_push(ctx.user_email)

    undo_payload: dict[str, Any]
    if created or existing is None:
        undo_payload = {"mode": "delete", "item_id": item["id"], "title": item["title"]}
    else:
        undo_payload = {"mode": "restore", "item_id": existing["id"], "previous": existing}

    verb = "Saved" if status == "want" else ("Logged" if not rating else f"Logged ({rating})")
    dest = "Library" if status == "want" else ("Read" if medium == "book" else "Watched")
    return ProposalApplyResult(
        summary=f'{verb} "{item["title"]}" to {dest}.',
        undo_payload=undo_payload,
        data={
            "action": action,
            "item": item,
            "created": created,
            "sync_queued": queue_wb,
        },
        refresh_hints=["library", "taste", *(["sync"] if queue_wb else [])],
    )


def _undo_library_mutation(undo_payload: dict[str, Any], ctx: PicksProposalContext) -> ProposalApplyResult:
    mode = str(undo_payload.get("mode") or "").strip().lower()
    item_id = str(undo_payload.get("item_id") or "").strip()
    if not item_id:
        raise ProposalError("Undo snapshot is missing item_id.", status_code=400)

    if mode == "delete":
        deleted = ctx.db.delete_item(ctx.user_email, item_id)
        title = str(undo_payload.get("title") or "item")
        return ProposalApplyResult(
            summary=f'Removed "{title}" from Library.' if deleted else f'"{title}" was already removed.',
            data={"deleted": deleted, "item_id": item_id},
            refresh_hints=["library", "taste"],
        )

    if mode == "restore":
        previous = undo_payload.get("previous")
        if not isinstance(previous, dict):
            raise ProposalError("Undo snapshot is missing previous item state.", status_code=400)
        restored = ctx.db.restore_item_snapshot(ctx.user_email, item_id, previous)
        if restored is None:
            raise ProposalError("Could not restore previous Library item.", status_code=404)
        return ProposalApplyResult(
            summary=f'Restored "{restored["title"]}" to previous state.',
            data={"item": restored},
            refresh_hints=["library", "taste"],
        )

    raise ProposalError(f"Unsupported undo mode: {mode!r}", status_code=400)


def _apply_start_trail(payload: StartTrailPayload, _ctx: PicksProposalContext | None = None) -> ProposalApplyResult:
    medium = str(payload.medium or "book").strip().lower()
    if medium not in VALID_MEDIA:
        medium = "book"
    clean_payload = {
        "medium": medium,
        "query": str(payload.query or "").strip(),
        "genre": str(payload.genre or "").strip(),
    }
    label = clean_payload["query"] or clean_payload["genre"] or f"{medium.title()} suggestions"
    return ProposalApplyResult(
        summary=f"Start exploration trail: {label}",
        undo_payload=None,
        data={"action": "start_trail", "payload": clean_payload},
        refresh_hints=["explore"],
    )


def build_proposal_registry(*, undo_window_seconds: float = 10.0) -> ProposalRegistry:
    """Create the canonical Picks ProposalRegistry with 10-second compensating Undo."""
    registry = ProposalRegistry(
        app_key="picks",
        fence_tag=PROPOSAL_FENCE_TAG,
        undo_window_seconds=undo_window_seconds,
    )

    registry.register(
        "save_want",
        schema=SaveWantPayload,
        description="Save a book or movie to the user's Library (To Read / To Watch).",
        apply_fn=lambda payload, ctx: _apply_library_mutation(
            payload, ctx, action="save_want", status="want"
        ),
        undo_fn=_undo_library_mutation,
        risk="low",
        example={
            "medium": "book",
            "title": "The Gone World",
            "creator": "Tom Sweterlitsch",
            "release_year": 2018,
            "genres": ["Sci-Fi", "Crime", "Horror"],
            "subgenre": "Time-travel noir",
            "description": "NCIS investigator Shannon Moss investigates a Navy SEAL's missing family using deep-time travel.",
        },
        refresh_hints=("library", "taste"),
    )

    registry.register(
        "log_consumed",
        schema=LogConsumedPayload,
        description="Log a book or movie the user has already Read/Watched with an optional rating.",
        apply_fn=lambda payload, ctx: _apply_library_mutation(
            payload, ctx, action="log_consumed", status="consumed"
        ),
        undo_fn=_undo_library_mutation,
        risk="low",
        example={
            "medium": "movie",
            "title": "Thief",
            "creator": "Michael Mann",
            "release_year": 1981,
            "genres": ["Action", "Thriller"],
            "subgenre": "Neo-noir heist",
            "rating": "Great",
        },
        refresh_hints=("library", "taste", "sync"),
    )

    registry.register(
        "start_trail",
        schema=StartTrailPayload,
        description="Launch a new Exploration Trail seeded by a query and/or genre.",
        apply_fn=_apply_start_trail,
        undo_fn=None,
        risk="low",
        example={
            "medium": "movie",
            "query": "Tight 1970s paranoid thrillers",
            "genre": "Thriller",
        },
        refresh_hints=("explore",),
    )

    return registry
