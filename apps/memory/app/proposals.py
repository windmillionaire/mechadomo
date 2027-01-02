"""Canonical Proposal Envelope v1 registry and 10s compensating Undo handlers for Memory."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field
from toolbox_core.proposals import ProposalApplyResult, ProposalError, ProposalRegistry

from app.db import MemoryDB

PROPOSAL_FENCE_TAG = "memory-proposal"


@dataclass
class MemoryProposalContext:
    user: dict[str, Any]
    db: MemoryDB


class CardDraftItem(BaseModel):
    front: str = Field(min_length=1, max_length=1200)
    back: str = Field(default="", max_length=2000)
    hint: str = Field(default="", max_length=300)
    notes: str = Field(default="", max_length=1200)
    card_type: Literal["basic", "cloze"] = "basic"
    tags: list[str] = Field(default_factory=list)
    tts_dialect: str = Field(default="", max_length=24)
    audio_first: bool = False


class CreateCardsPayload(BaseModel):
    deck: str = Field(default="General", min_length=1, max_length=80)
    daily_new_limit: int | None = Field(default=None, ge=1, le=200)
    tts_dialect: str = Field(default="", max_length=24)
    cards: list[CardDraftItem] = Field(default_factory=list, max_length=30)
    front: str = Field(default="", max_length=1200)
    back: str = Field(default="", max_length=2000)
    hint: str = Field(default="", max_length=300)
    card_type: Literal["basic", "cloze"] = "basic"
    tags: list[str] = Field(default_factory=list)


class UpdateCardPayload(BaseModel):
    card_id: str = Field(min_length=1, max_length=80)
    deck: str | None = Field(default=None, max_length=80)
    card_type: Literal["basic", "cloze"] | None = None
    front: str | None = Field(default=None, max_length=1200)
    back: str | None = Field(default=None, max_length=2000)
    hint: str | None = Field(default=None, max_length=300)
    notes: str | None = Field(default=None, max_length=1200)
    tags: list[str] | None = None


class SuspendCardPayload(BaseModel):
    card_id: str = Field(min_length=1, max_length=80)
    suspended: bool = True


class CreateDeckPayload(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)
    daily_new_limit: int | None = Field(default=None, ge=1, le=200)
    tts_dialect: str = Field(default="", max_length=24)


class UpdateDeckPayload(BaseModel):
    deck_id: str = Field(min_length=1, max_length=80)
    name: str | None = Field(default=None, max_length=80)
    description: str | None = Field(default=None, max_length=300)
    daily_new_limit: int | None = Field(default=None, ge=1, le=200)
    clear_daily_new_limit: bool = False
    tts_dialect: str | None = Field(default=None, max_length=24)


def _apply_create_cards(payload: CreateCardsPayload, ctx: MemoryProposalContext) -> ProposalApplyResult:
    uid = ctx.user["id"]
    items: list[dict[str, Any]] = []
    if payload.cards:
        for item in payload.cards:
            items.append(item.model_dump())
    elif payload.front.strip():
        items.append(
            {
                "front": payload.front.strip(),
                "back": payload.back.strip(),
                "hint": payload.hint.strip(),
                "card_type": payload.card_type,
                "tags": payload.tags,
            }
        )
    if not items:
        raise ProposalError("Provide at least one card to create.", status_code=400)
    res = ctx.db.create_cards_bulk(
        uid,
        items,
        default_deck=payload.deck,
        daily_new_limit=payload.daily_new_limit,
        tts_dialect=payload.tts_dialect,
    )
    created = res["cards"]
    ids = [str(c["id"]) for c in created]
    if not ids:
        raise ProposalError("No valid cards were created.", status_code=400)
    return ProposalApplyResult(
        summary=f'Added {len(ids)} card{"s" if len(ids) != 1 else ""} to "{payload.deck}".',
        undo_payload={"card_ids": ids, "deck": payload.deck},
        data={"action": "create_cards", "cards": created},
        refresh_hints=["review", "decks", "cards"],
    )


def _undo_create_cards(undo_payload: dict[str, Any], ctx: MemoryProposalContext) -> ProposalApplyResult:
    uid = ctx.user["id"]
    deleted = sum(1 for cid in (undo_payload.get("card_ids") or []) if ctx.db.delete_card(uid, str(cid)))
    return ProposalApplyResult(
        summary=f'Removed {deleted} card{"s" if deleted != 1 else ""}.',
        data={"deleted": deleted},
        refresh_hints=["review", "decks", "cards"],
    )


def _apply_update_card(payload: UpdateCardPayload, ctx: MemoryProposalContext) -> ProposalApplyResult:
    uid = ctx.user["id"]
    before = ctx.db.get_card(uid, payload.card_id)
    if not before:
        raise ProposalError("Card not found.", status_code=404)
    patch = payload.model_dump(exclude_none=True, exclude={"card_id"})
    updated = ctx.db.update_card(uid, payload.card_id, patch)
    assert updated is not None
    return ProposalApplyResult(
        summary=f'Updated card "{updated["front"][:50]}".',
        undo_payload={
            "card_id": payload.card_id,
            "prev": {
                "deck": before["deck"],
                "card_type": before["card_type"],
                "front": before["front"],
                "back": before["back"],
                "hint": before["hint"],
                "notes": before["notes"],
                "tags": before["tags"],
            },
        },
        data={"action": "update_card", "card": updated},
        refresh_hints=["review", "cards"],
    )


def _undo_update_card(undo_payload: dict[str, Any], ctx: MemoryProposalContext) -> ProposalApplyResult:
    uid = ctx.user["id"]
    card_id = str(undo_payload.get("card_id") or "")
    prev = undo_payload.get("prev") or {}
    restored = ctx.db.update_card(uid, card_id, prev)
    return ProposalApplyResult(
        summary="Restored previous card text.",
        data={"card": restored},
        refresh_hints=["review", "cards"],
    )


def _apply_suspend_card(payload: SuspendCardPayload, ctx: MemoryProposalContext) -> ProposalApplyResult:
    uid = ctx.user["id"]
    before = ctx.db.get_card(uid, payload.card_id)
    if not before:
        raise ProposalError("Card not found.", status_code=404)
    updated = ctx.db.update_card(uid, payload.card_id, {"suspended": payload.suspended})
    verb = "Paused" if payload.suspended else "Resumed"
    return ProposalApplyResult(
        summary=f'{verb} card "{before["front"][:50]}".',
        undo_payload={"card_id": payload.card_id, "prev_suspended": bool(before["suspended"])},
        data={"action": "suspend_card", "card": updated},
        refresh_hints=["review", "decks", "cards"],
    )


def _undo_suspend_card(undo_payload: dict[str, Any], ctx: MemoryProposalContext) -> ProposalApplyResult:
    uid = ctx.user["id"]
    card_id = str(undo_payload.get("card_id") or "")
    prev = bool(undo_payload.get("prev_suspended"))
    restored = ctx.db.update_card(uid, card_id, {"suspended": prev})
    return ProposalApplyResult(
        summary="Restored card pause state.",
        data={"card": restored},
        refresh_hints=["review", "decks", "cards"],
    )


def _apply_create_deck(payload: CreateDeckPayload, ctx: MemoryProposalContext) -> ProposalApplyResult:
    uid = ctx.user["id"]
    deck = ctx.db.ensure_deck(
        uid,
        payload.name,
        description=payload.description,
        daily_new_limit=payload.daily_new_limit,
        tts_dialect=payload.tts_dialect,
    )
    return ProposalApplyResult(
        summary=f'Created deck "{deck["name"]}".',
        undo_payload={"deck_id": deck["id"], "name": deck["name"]},
        data={"action": "create_deck", "deck": deck},
        refresh_hints=["decks"],
    )


def _undo_create_deck(undo_payload: dict[str, Any], ctx: MemoryProposalContext) -> ProposalApplyResult:
    uid = ctx.user["id"]
    did = str(undo_payload.get("deck_id") or "")
    deleted = ctx.db.delete_deck(uid, did) if did else False
    return ProposalApplyResult(
        summary=f'Removed deck "{undo_payload.get("name") or ""}".' if deleted else "Deck already removed.",
        data={"deleted": deleted},
        refresh_hints=["decks"],
    )


def _apply_update_deck(payload: UpdateDeckPayload, ctx: MemoryProposalContext) -> ProposalApplyResult:
    uid = ctx.user["id"]
    before = ctx.db.get_deck(uid, payload.deck_id)
    if not before:
        raise ProposalError("Deck not found.", status_code=404)
    try:
        updated = ctx.db.update_deck(
            uid,
            payload.deck_id,
            name=payload.name,
            description=payload.description,
            daily_new_limit=payload.daily_new_limit,
            clear_daily_new_limit=payload.clear_daily_new_limit,
            tts_dialect=payload.tts_dialect,
        )
    except ValueError as exc:
        raise ProposalError(str(exc), status_code=400) from exc
    return ProposalApplyResult(
        summary=f'Updated deck "{updated["name"] if updated else before["name"]}".',
        undo_payload={
            "deck_id": payload.deck_id,
            "prev": {
                "name": before["name"],
                "description": before["description"],
                "daily_new_limit": before["daily_new_limit"],
                "clear_daily_new_limit": before["daily_new_limit"] is None,
                "tts_dialect": before["tts_dialect"],
            },
        },
        data={"action": "update_deck", "deck": updated},
        refresh_hints=["decks", "review"],
    )


def _undo_update_deck(undo_payload: dict[str, Any], ctx: MemoryProposalContext) -> ProposalApplyResult:
    uid = ctx.user["id"]
    did = str(undo_payload.get("deck_id") or "")
    prev = undo_payload.get("prev") or {}
    restored = ctx.db.update_deck(
        uid,
        did,
        name=prev.get("name"),
        description=prev.get("description"),
        daily_new_limit=prev.get("daily_new_limit"),
        clear_daily_new_limit=bool(prev.get("clear_daily_new_limit")),
        tts_dialect=prev.get("tts_dialect"),
    )
    return ProposalApplyResult(
        summary="Restored previous deck settings.",
        data={"deck": restored},
        refresh_hints=["decks", "review"],
    )


def build_proposal_registry(*, undo_window_seconds: float = 10.0) -> ProposalRegistry:
    reg = ProposalRegistry(undo_window_seconds=undo_window_seconds)
    reg.register(
        "create_cards",
        CreateCardsPayload,
        "Add 1-30 flashcards (basic or cloze) into a Memory deck.",
        apply_fn=_apply_create_cards,
        undo_fn=_undo_create_cards,
    )
    reg.register(
        "update_card",
        UpdateCardPayload,
        "Rewrite or refine an existing card (especially leeches).",
        apply_fn=_apply_update_card,
        undo_fn=_undo_update_card,
    )
    reg.register(
        "suspend_card",
        SuspendCardPayload,
        "Pause or resume a card in review queues.",
        apply_fn=_apply_suspend_card,
        undo_fn=_undo_suspend_card,
    )
    reg.register(
        "create_deck",
        CreateDeckPayload,
        "Create a new deck with optional daily_new_limit and tts_dialect.",
        apply_fn=_apply_create_deck,
        undo_fn=_undo_create_deck,
    )
    reg.register(
        "update_deck",
        UpdateDeckPayload,
        "Update deck name, daily_new_limit, or default tts_dialect.",
        apply_fn=_apply_update_deck,
        undo_fn=_undo_update_deck,
    )
    return reg
