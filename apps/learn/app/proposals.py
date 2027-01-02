"""Canonical Proposal Envelope v1 registry and 10s compensating Undo handlers for Learn."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, Field

from app.config import Settings
from app.db import Database
from toolbox_core.memory import MemoryBridgeClient, MemoryClientError
from toolbox_core.proposals import ProposalApplyResult, ProposalError, ProposalRegistry

PROPOSAL_FENCE_TAG = "learn-proposal"


@dataclass
class LearnProposalContext:
    """Execution context passed into Learn proposal apply/undo handlers."""

    user: dict[str, Any]
    db: Database
    cfg: Settings
    lesson_id: str | None = None
    memory_client: MemoryBridgeClient | None = None
    generate_media_sync: Callable[..., tuple[dict[str, Any], str, list[dict[str, Any]]]] | None = None
    create_lesson_sync: Callable[..., tuple[dict[str, Any], bool]] | None = None
    unlink_media_file: Callable[[str, str, str], None] | None = None
    delete_lesson_workspace: Callable[[str, str], None] | None = None
    last_http_status: int | None = None


class AddCardPayload(BaseModel):
    front: str = Field(min_length=1, max_length=800, description="Question or prompt on the front of the flashcard")
    back: str = Field(min_length=1, max_length=1600, description="Answer or explanation on the back")
    hint: str = Field(default="", max_length=300, description="Optional brief memory cue")
    lesson_id: str | None = Field(default=None, description="Optional lesson ID to attach the card to")


class SaveShelfItemPayload(BaseModel):
    kind: str = Field(default="book", description="'book' or 'video'")
    title: str = Field(min_length=1, max_length=220, description="Book or video title")
    creator: str = Field(default="", max_length=160, description="Author, speaker, or channel")
    why: str = Field(default="", max_length=500, description="One-sentence reason to read or watch")
    url: str = Field(default="", max_length=500, description="Optional reference URL")
    lesson_id: str | None = Field(default=None, description="Optional source lesson ID")


class BranchLessonPayload(BaseModel):
    title: str = Field(min_length=1, max_length=240, description="Focused topic title for the branched lesson")
    domain_key: str = Field(default="general", max_length=80, description="Domain slug such as 'art' or 'physics'")
    teaser: str = Field(default="", max_length=400, description="Optional teaser for why to explore this branch")
    parent_lesson_id: str | None = Field(default=None, description="Optional parent lesson ID")


class GenerateIllustrationPayload(BaseModel):
    prompt: str = Field(default="", max_length=600, description="Detailed visual generation prompt")
    prompt_hint: str = Field(default="", max_length=600, description="Alias for prompt")
    style: str = Field(
        default="diagram",
        description="Visual style: 'diagram', 'drawing', 'painting', or 'photorealistic'",
    )
    section_id: str = Field(default="", max_length=80, description="Optional section ID from lesson_context.json")
    replace_media_id: str = Field(
        default="",
        max_length=80,
        description="Optional existing media ID from lesson_context.json.media to replace in place",
    )
    lesson_id: str | None = Field(default=None, description="Optional target lesson ID")


class RemoveIllustrationPayload(BaseModel):
    media_id: str = Field(min_length=1, max_length=80, description="Media ID from lesson_context.json.media")
    lesson_id: str | None = Field(default=None, description="Optional target lesson ID")


def _apply_add_card(payload: AddCardPayload, ctx: LearnProposalContext) -> ProposalApplyResult:
    front = payload.front.strip()
    back = payload.back.strip()
    if not front or not back:
        ctx.last_http_status = 400
        raise ProposalError("Proposal missing card front/back.", status_code=400)
    mem_client = ctx.memory_client
    if mem_client is None or not mem_client.is_configured:
        ctx.last_http_status = 503
        raise ProposalError("Memory bridge is not configured.", status_code=503)

    lesson_id = payload.lesson_id or ctx.lesson_id
    deck_name = "General"
    source_label = ""
    source_url = ""
    if lesson_id:
        row = ctx.db.get_lesson_row(ctx.user["id"], lesson_id)
        if row:
            deck_name = str(row.get("domain_name") or "General").strip() or "General"
            source_label = str(row.get("title") or "").strip()
            source_url = f"{ctx.cfg.app_origin.rstrip('/')}/#lesson={lesson_id}"
        else:
            lesson_id = None

    try:
        card = mem_client.create_card(
            str(ctx.user["email"]),
            {
                "deck": deck_name,
                "card_type": "basic",
                "front": front,
                "back": back,
                "hint": payload.hint.strip(),
                "source_app": "learn",
                "source_id": lesson_id or "",
                "source_label": source_label,
                "source_url": source_url,
            },
        )
    except MemoryClientError as exc:
        ctx.last_http_status = exc.status_code
        raise ProposalError(str(exc), status_code=exc.status_code) from exc

    card_out = {**card, "lesson_id": lesson_id or "", "section_id": ""}
    return ProposalApplyResult(
        summary=f'Saved flashcard "{front[:60]}" to Memory deck "{deck_name}".',
        undo_payload={"card_id": card["id"], "front": front[:80], "deck": deck_name},
        data={"action": "add_card", "card": card_out},
        refresh_hints=["cards", "lesson"],
    )


def _undo_add_card(undo_payload: dict[str, Any], ctx: LearnProposalContext) -> ProposalApplyResult:
    card_id = str(undo_payload.get("card_id") or "").strip()
    if not card_id:
        raise ProposalError("Undo snapshot is missing card_id.", status_code=400)
    mem_client = ctx.memory_client
    if mem_client is None or not mem_client.is_configured:
        ctx.last_http_status = 503
        raise ProposalError("Memory bridge is not configured.", status_code=503)
    try:
        deleted = mem_client.delete_card(str(ctx.user["email"]), card_id)
    except MemoryClientError as exc:
        ctx.last_http_status = exc.status_code
        raise ProposalError(str(exc), status_code=exc.status_code) from exc
    label = str(undo_payload.get("front") or "flashcard")
    return ProposalApplyResult(
        summary=f'Removed flashcard "{label}" from Memory.' if deleted else "Flashcard was already removed.",
        data={"deleted": deleted, "card_id": card_id},
        refresh_hints=["cards", "lesson"],
    )


def _apply_save_shelf_item(payload: SaveShelfItemPayload, ctx: LearnProposalContext) -> ProposalApplyResult:
    title = payload.title.strip()
    if not title:
        ctx.last_http_status = 400
        raise ProposalError("Proposal missing title.", status_code=400)
    kind = "video" if str(payload.kind or "").strip().lower() == "video" else "book"
    url = payload.url.strip()
    lesson_id = payload.lesson_id or ctx.lesson_id

    existing_id = ctx.db.find_shelf_item_id(ctx.user["id"], kind=kind, title=title, url=url)
    item = ctx.db.add_shelf_item(
        ctx.user["id"],
        kind=kind,
        title=title,
        creator=payload.creator.strip(),
        why=payload.why.strip(),
        url=url,
        lesson_id=lesson_id,
    )
    created = existing_id is None
    return ProposalApplyResult(
        summary=f'Saved "{item["title"]}" to your Shelf.',
        undo_payload={"item_id": item["id"], "title": item["title"]} if created else None,
        data={"action": "save_shelf_item", "item": item, "created": created},
        refresh_hints=["shelf", "atlas"],
    )


def _undo_save_shelf_item(undo_payload: dict[str, Any], ctx: LearnProposalContext) -> ProposalApplyResult:
    item_id = str(undo_payload.get("item_id") or "").strip()
    if not item_id:
        raise ProposalError("Undo snapshot is missing item_id.", status_code=400)
    deleted = ctx.db.delete_shelf_item(ctx.user["id"], item_id)
    title = str(undo_payload.get("title") or "item")
    return ProposalApplyResult(
        summary=f'Removed "{title}" from your Shelf.' if deleted else f'"{title}" was already removed.',
        data={"deleted": deleted, "item_id": item_id},
        refresh_hints=["shelf", "atlas"],
    )


def _apply_branch_lesson(payload: BranchLessonPayload, ctx: LearnProposalContext) -> ProposalApplyResult:
    topic = payload.title.strip()
    if not topic:
        ctx.last_http_status = 400
        raise ProposalError("Proposal missing topic title.", status_code=400)
    if ctx.create_lesson_sync is None:
        ctx.last_http_status = 500
        raise ProposalError("Lesson generator is unavailable.", status_code=500)
    parent_id = payload.parent_lesson_id or ctx.lesson_id
    try:
        lesson, reused = ctx.create_lesson_sync(
            ctx.user,
            topic=topic,
            domain_key=str(payload.domain_key or "general").strip() or "general",
            parent_lesson_id=parent_id,
        )
    except HTTPException as exc:
        ctx.last_http_status = exc.status_code
        raise ProposalError(str(exc.detail), status_code=exc.status_code) from exc
    return ProposalApplyResult(
        summary=f'Opened lesson "{lesson["title"]}".' if reused else f'Created lesson "{lesson["title"]}".',
        undo_payload={"lesson_id": lesson["id"], "title": lesson["title"]} if not reused else None,
        data={"action": "branch_lesson", "lesson": lesson, "reused": reused},
        refresh_hints=["lesson", "atlas"],
    )


def _undo_branch_lesson(undo_payload: dict[str, Any], ctx: LearnProposalContext) -> ProposalApplyResult:
    lesson_id = str(undo_payload.get("lesson_id") or "").strip()
    if not lesson_id:
        raise ProposalError("Undo snapshot is missing lesson_id.", status_code=400)
    deleted = ctx.db.delete_lesson(ctx.user["id"], lesson_id)
    if deleted and ctx.delete_lesson_workspace is not None:
        ctx.delete_lesson_workspace(ctx.user["id"], lesson_id)
    title = str(undo_payload.get("title") or "lesson")
    return ProposalApplyResult(
        summary=f'Removed branched lesson "{title}".' if deleted else f'"{title}" was already removed.',
        data={"deleted": deleted, "lesson_id": lesson_id},
        refresh_hints=["atlas"],
    )


def _apply_generate_illustration(
    payload: GenerateIllustrationPayload,
    ctx: LearnProposalContext,
) -> ProposalApplyResult:
    lesson_id = payload.lesson_id or ctx.lesson_id
    if not lesson_id:
        ctx.last_http_status = 400
        raise ProposalError("Proposal requires an active lesson.", status_code=400)
    if ctx.generate_media_sync is None:
        ctx.last_http_status = 500
        raise ProposalError("Illustration generator is unavailable.", status_code=500)
    prompt_text = (payload.prompt or payload.prompt_hint or "").strip()[:600]
    style = (payload.style or "diagram").strip().lower()
    section_id = payload.section_id.strip()[:80]
    replace_media_id = payload.replace_media_id.strip()[:80]
    try:
        media, replaced_id, all_media = ctx.generate_media_sync(
            ctx.user,
            lesson_id,
            section_id=section_id,
            prompt_hint=prompt_text,
            style=style,
            replace_media_id=replace_media_id,
        )
    except HTTPException as exc:
        ctx.last_http_status = exc.status_code
        raise ProposalError(str(exc.detail), status_code=exc.status_code) from exc

    # New illustrations are cleanly undoable; in-place replacements unlink the prior image permanently.
    undo_payload = (
        {
            "lesson_id": lesson_id,
            "media_id": media["id"],
            "filename": media.get("filename", ""),
            "title": media.get("title", "illustration"),
        }
        if not replaced_id
        else None
    )
    verb = "Replaced" if replaced_id else "Generated"
    return ProposalApplyResult(
        summary=f"{verb} illustration for lesson.",
        undo_payload=undo_payload,
        data={
            "action": "generate_illustration",
            "media": media,
            "replaced_media_id": replaced_id,
            "all_media": all_media,
        },
        refresh_hints=["lesson", "media"],
    )


def _undo_generate_illustration(undo_payload: dict[str, Any], ctx: LearnProposalContext) -> ProposalApplyResult:
    lesson_id = str(undo_payload.get("lesson_id") or "").strip()
    media_id = str(undo_payload.get("media_id") or "").strip()
    if not lesson_id or not media_id:
        raise ProposalError("Undo snapshot is missing lesson_id or media_id.", status_code=400)
    deleted = ctx.db.delete_lesson_media(ctx.user["id"], lesson_id, media_id)
    if deleted and ctx.unlink_media_file is not None:
        ctx.unlink_media_file(ctx.user["id"], lesson_id, deleted.get("filename", ""))
    all_media = ctx.db.list_lesson_media(ctx.user["id"], lesson_id)
    return ProposalApplyResult(
        summary="Removed generated illustration." if deleted else "Illustration was already removed.",
        data={"removed_media_id": media_id, "all_media": all_media, "lesson_id": lesson_id},
        refresh_hints=["lesson", "media"],
    )


def _apply_remove_illustration(
    payload: RemoveIllustrationPayload,
    ctx: LearnProposalContext,
) -> ProposalApplyResult:
    lesson_id = payload.lesson_id or ctx.lesson_id
    if not lesson_id:
        ctx.last_http_status = 400
        raise ProposalError("Proposal requires an active lesson.", status_code=400)
    media_id = payload.media_id.strip()[:80]
    if not media_id:
        ctx.last_http_status = 400
        raise ProposalError("Proposal missing media_id.", status_code=400)
    deleted = ctx.db.delete_lesson_media(ctx.user["id"], lesson_id, media_id)
    if not deleted:
        ctx.last_http_status = 404
        raise ProposalError("Illustration not found.", status_code=404)
    if ctx.unlink_media_file is not None:
        ctx.unlink_media_file(ctx.user["id"], lesson_id, deleted.get("filename", ""))
    all_media = ctx.db.list_lesson_media(ctx.user["id"], lesson_id)
    return ProposalApplyResult(
        summary="Removed illustration from lesson.",
        undo_payload=None,
        data={
            "action": "remove_illustration",
            "removed_media_id": media_id,
            "all_media": all_media,
        },
        refresh_hints=["lesson", "media"],
    )


def build_proposal_registry(*, undo_window_seconds: float = 10.0) -> ProposalRegistry:
    """Create the canonical Learn ProposalRegistry with 10-second compensating Undo."""
    registry = ProposalRegistry(
        app_key="learn",
        fence_tag=PROPOSAL_FENCE_TAG,
        undo_window_seconds=undo_window_seconds,
    )

    registry.register(
        "add_card",
        schema=AddCardPayload,
        description="Save a spaced-repetition flashcard to the user's Review deck.",
        apply_fn=_apply_add_card,
        undo_fn=_undo_add_card,
        risk="low",
        example={
            "front": "Why did Mannerist painters elongate figures and twist poses?",
            "back": "To break High Renaissance symmetry in favor of elegance, artifice, and emotional tension.",
            "hint": "Parmigianino, Madonna with the Long Neck",
        },
        refresh_hints=("cards", "lesson"),
    )

    registry.register(
        "save_shelf_item",
        schema=SaveShelfItemPayload,
        description="Save a book or YouTube video recommendation to the user's Reading & Watch Shelf.",
        apply_fn=_apply_save_shelf_item,
        undo_fn=_undo_save_shelf_item,
        risk="low",
        example={
            "kind": "book",
            "title": "Ways of Seeing",
            "creator": "John Berger",
            "why": "Sharp essay on how framing and perspective shape visual meaning.",
        },
        refresh_hints=("shelf", "atlas"),
    )

    registry.register(
        "branch_lesson",
        schema=BranchLessonPayload,
        description="Create and branch a new follow-up lesson connected to the current topic.",
        apply_fn=_apply_branch_lesson,
        undo_fn=_undo_branch_lesson,
        risk="low",
        example={
            "title": "Parmigianino and the Court of Parma",
            "domain_key": "art",
            "teaser": "How northern Italian court patronage fueled Mannerist experimentation.",
        },
        refresh_hints=("lesson", "atlas"),
    )

    registry.register(
        "generate_illustration",
        schema=GenerateIllustrationPayload,
        description="Generate or replace a custom lesson illustration.",
        apply_fn=_apply_generate_illustration,
        undo_fn=_undo_generate_illustration,
        risk="low",
        example={
            "prompt": "Annotated cross-section diagram of a Roman concrete dome with coffered ceiling.",
            "style": "diagram",
        },
        refresh_hints=("lesson", "media"),
    )

    registry.register(
        "remove_illustration",
        schema=RemoveIllustrationPayload,
        description="Remove an existing illustration from the active lesson.",
        apply_fn=_apply_remove_illustration,
        undo_fn=None,
        risk="medium",
        example={"media_id": "med_example123"},
        refresh_hints=("lesson", "media"),
    )

    return registry
