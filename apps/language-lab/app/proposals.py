"""Canonical Proposal Envelope v1 registry and 10s compensating Undo handlers for Language Lab."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.db import Database
from app.youtube import YouTubeError, extract_youtube_id
from toolbox_core.memory import SAVE_MEMORY_CARD_ACTION, MemoryBridgeClient, MemoryClientError
from toolbox_core.proposals import ProposalApplyResult, ProposalError, ProposalRegistry

PROPOSAL_FENCE_TAG = "language-proposal"
VALID_PROPOSAL_ACTIONS: frozenset[str] = frozenset(
    {"add_cards", SAVE_MEMORY_CARD_ACTION, "add_speak_drill", "queue_videos", "update_profile"}
)


@dataclass
class LanguageProposalContext:
    user_id: str
    profile_id: str
    db: Database
    memory_client: MemoryBridgeClient | None = None
    user_email: str = ""
    language_origin: str = ""


class AddCardsPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    cards: list[dict[str, Any]] = Field(
        default_factory=list,
        description="List of flashcard objects with deck, card_type, front, back, example, notes, voice_dialect.",
    )


class AddSpeakDrillPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    title: str = Field(default="Tutor Drill", max_length=140, description="Short speaking drill title")
    category: str = Field(default="scenario", description="'scenario', 'minimal_pairs', or 'shadowing'")
    difficulty: str = Field(default="", description="CEFR difficulty level (e.g. A2, B1)")
    prompt: str = Field(default="", description="Speaking scenario or pronunciation prompt instructions")
    target_phrase: str = Field(default="", description="Natural target-language reference phrase")
    focus_sounds: list[str] = Field(default_factory=list, description="Target sound tags to practice")


class QueueVideosPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    videos: list[dict[str, Any]] = Field(
        default_factory=list,
        description="List of verified YouTube video objects with youtube_id/url, title, channel, topic_tag.",
    )


class UpdateProfilePayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str | None = None
    target_lang: str | None = None
    spoken_dialect: str | None = None
    listening_dialect: str | None = None
    secondary_lang: str | None = None
    cefr_level: str | None = None
    goal_title: str | None = None
    goal_date: str | None = None
    interests: list[str] | None = None
    notes: str | None = None
    daily_new_limit: int | None = None


def _apply_add_cards(payload: AddCardsPayload, ctx: LanguageProposalContext) -> ProposalApplyResult:
    from app.routes.deps import convert_language_card_for_memory

    if ctx.memory_client is None or not ctx.memory_client.is_configured or not ctx.user_email:
        raise ProposalError("Memory bridge is not configured.", status_code=503)
    prof = ctx.db.get_profile(ctx.user_id, ctx.profile_id) or ctx.db.get_active_profile(ctx.user_id)
    cards_raw = [c for c in payload.cards if isinstance(c, dict)]
    converted = [
        convert_language_card_for_memory(
            item,
            prof=prof,
            language_origin=ctx.language_origin,
        )
        for item in cards_raw
        if str(item.get("front") or "").strip() and str(item.get("back") or "").strip()
    ]
    if not converted:
        raise ProposalError("Proposal contains no valid flashcards.", status_code=400)
    try:
        res = ctx.memory_client.create_cards_bulk(
            ctx.user_email,
            converted,
            deck=str(prof.get("name") or "Language"),
            daily_new_limit=int(prof.get("daily_new_limit") or 12),
            tts_dialect=str(prof.get("spoken_dialect") or ""),
        )
    except MemoryClientError as exc:
        raise ProposalError(str(exc), status_code=exc.status_code) from exc
    created = [c for c in (res.get("cards") or []) if isinstance(c, dict)]
    card_ids = [str(c["id"]) for c in created if c.get("id")]
    deck_name = str(prof.get("name") or "Language")
    return ProposalApplyResult(
        summary=f'Saved {len(card_ids)} flashcard(s) to Memory deck "{deck_name}".',
        undo_payload={"memory_card_ids": card_ids, "deck": deck_name} if card_ids else None,
        data={
            "cards": created,
            "count": len(card_ids),
            "memory_origin": ctx.memory_client.resolve_public_origin(),
        },
        refresh_hints=["profile", "memory"],
    )


def _undo_add_cards(undo_payload: dict[str, Any], ctx: LanguageProposalContext) -> ProposalApplyResult:
    if ctx.memory_client is None or not ctx.memory_client.is_configured or not ctx.user_email:
        raise ProposalError("Memory bridge is not configured.", status_code=503)
    raw_ids = undo_payload.get("memory_card_ids") or undo_payload.get("card_ids") or []
    removed = 0
    try:
        for cid in raw_ids:
            if ctx.memory_client.delete_card(ctx.user_email, str(cid)):
                removed += 1
    except MemoryClientError as exc:
        raise ProposalError(str(exc), status_code=exc.status_code) from exc
    return ProposalApplyResult(
        summary=f"Removed {removed} added flashcard(s) from Memory.",
        data={"removed": removed},
        refresh_hints=["profile", "memory"],
    )


def _apply_add_speak_drill(payload: AddSpeakDrillPayload, ctx: LanguageProposalContext) -> ProposalApplyResult:
    prof = ctx.db.get_profile(ctx.user_id, ctx.profile_id) or ctx.db.get_active_profile(ctx.user_id)
    drill = ctx.db.add_speak_drill(
        ctx.user_id,
        prof["id"],
        title=str(payload.title or "Tutor Drill").strip() or "Tutor Drill",
        category=str(payload.category or "scenario").strip() or "scenario",
        difficulty=str(payload.difficulty or prof.get("cefr_level") or "A2").strip() or "A2",
        prompt=str(payload.prompt or "Practice speaking clearly.").strip() or "Practice speaking clearly.",
        target_phrase=str(payload.target_phrase or "").strip(),
        focus_sounds=[str(s).strip() for s in (payload.focus_sounds or []) if str(s).strip()],
        source="tutor",
    )
    return ProposalApplyResult(
        summary="Added speaking drill to Speak Lab.",
        undo_payload={"drill_id": drill["id"], "title": drill["title"]},
        data={"drill": drill},
        refresh_hints=["speak"],
    )


def _undo_add_speak_drill(undo_payload: dict[str, Any], ctx: LanguageProposalContext) -> ProposalApplyResult:
    drill_id = str(undo_payload.get("drill_id") or "").strip()
    if not drill_id:
        raise ProposalError("Undo snapshot is missing drill_id.", status_code=400)
    deleted = ctx.db.delete_speak_drill(ctx.user_id, drill_id)
    title = str(undo_payload.get("title") or "speaking drill")
    return ProposalApplyResult(
        summary=f'Removed "{title}" from Speak Lab.' if deleted else f'"{title}" was already removed.',
        data={"deleted": deleted, "drill_id": drill_id},
        refresh_hints=["speak"],
    )


def _apply_queue_videos(payload: QueueVideosPayload, ctx: LanguageProposalContext) -> ProposalApplyResult:
    prof = ctx.db.get_profile(ctx.user_id, ctx.profile_id) or ctx.db.get_active_profile(ctx.user_id)
    created_ids: list[str] = []
    previous_snapshots: list[dict[str, Any]] = []
    added = 0
    for v in payload.videos[:10]:
        if not isinstance(v, dict):
            continue
        raw_id = str(v.get("youtube_id") or v.get("url") or "").strip()
        try:
            yt_id = extract_youtube_id(raw_id)
        except YouTubeError:
            continue
        existing = ctx.db.get_video_by_youtube_id(ctx.user_id, prof["id"], yt_id)
        saved = ctx.db.upsert_video(
            ctx.user_id,
            prof["id"],
            youtube_id=yt_id,
            title=str(v.get("title") or f"YouTube Video ({yt_id})"),
            channel=str(v.get("channel") or ""),
            topic_tag=str(v.get("topic_tag") or "Tutor Pick"),
            dialect_tag=prof["listening_dialect"],
        )
        if existing is None:
            created_ids.append(str(saved["id"]))
        else:
            previous_snapshots.append(existing)
        added += 1

    undo_payload = (
        {"created_video_ids": created_ids, "previous_videos": previous_snapshots}
        if (created_ids or previous_snapshots)
        else None
    )
    return ProposalApplyResult(
        summary=f"Queued {added} video(s) in Watch.",
        undo_payload=undo_payload,
        data={"added": added},
        refresh_hints=["watch"],
    )


def _undo_queue_videos(undo_payload: dict[str, Any], ctx: LanguageProposalContext) -> ProposalApplyResult:
    removed = 0
    for vid in undo_payload.get("created_video_ids") or []:
        if ctx.db.delete_video(ctx.user_id, str(vid)):
            removed += 1
    restored = 0
    for prev in undo_payload.get("previous_videos") or []:
        if isinstance(prev, dict) and prev.get("id"):
            if ctx.db.restore_video_snapshot(ctx.user_id, str(prev["id"]), prev):
                restored += 1
    return ProposalApplyResult(
        summary=f"Reverted video queue ({removed} removed, {restored} restored).",
        data={"removed": removed, "restored": restored},
        refresh_hints=["watch"],
    )


def _apply_update_profile(payload: UpdateProfilePayload, ctx: LanguageProposalContext) -> ProposalApplyResult:
    existing = ctx.db.get_profile(ctx.user_id, ctx.profile_id)
    if not existing:
        raise ProposalError("Active language profile not found.", status_code=404)
    patch = payload.model_dump(exclude_none=True)
    previous = {k: existing.get(k) for k in patch if k in existing}
    updated = ctx.db.update_profile(ctx.user_id, ctx.profile_id, patch)
    if updated and ctx.memory_client is not None and ctx.memory_client.is_configured and ctx.user_email:
        if "daily_new_limit" in patch or "spoken_dialect" in patch:
            ctx.memory_client.update_deck(
                ctx.user_email,
                str(updated["name"]),
                daily_new_limit=int(updated["daily_new_limit"]) if "daily_new_limit" in patch else None,
                tts_dialect=str(updated["spoken_dialect"]) if "spoken_dialect" in patch else None,
            )
    return ProposalApplyResult(
        summary="Updated language profile.",
        undo_payload={"profile_id": ctx.profile_id, "previous": previous} if previous else None,
        data={"profile": updated},
        refresh_hints=["profile"],
    )


def _undo_update_profile(undo_payload: dict[str, Any], ctx: LanguageProposalContext) -> ProposalApplyResult:
    profile_id = str(undo_payload.get("profile_id") or ctx.profile_id).strip()
    previous = undo_payload.get("previous")
    if not isinstance(previous, dict) or not previous:
        raise ProposalError("Undo snapshot is missing previous profile state.", status_code=400)
    restored = ctx.db.update_profile(ctx.user_id, profile_id, previous)
    if restored is None:
        raise ProposalError("Could not restore previous language profile.", status_code=404)
    return ProposalApplyResult(
        summary="Restored previous language profile settings.",
        data={"profile": restored},
        refresh_hints=["profile"],
    )


def build_proposal_registry(*, undo_window_seconds: float = 10.0) -> ProposalRegistry:
    """Create the canonical Language Lab ProposalRegistry with 10-second compensating Undo."""
    registry = ProposalRegistry(
        app_key="language",
        fence_tag=PROPOSAL_FENCE_TAG,
        undo_window_seconds=undo_window_seconds,
    )

    registry.register(
        "add_cards",
        schema=AddCardsPayload,
        description="Save 1 or more tailored spaced-repetition flashcards to the learner's Memory deck.",
        apply_fn=_apply_add_cards,
        undo_fn=_undo_add_cards,
        risk="low",
        refresh_hints=("profile", "memory"),
    )

    registry.register(
        "add_speak_drill",
        schema=AddSpeakDrillPayload,
        description="Add a targeted pronunciation, minimal-pair, or scenario drill to Speak Lab.",
        apply_fn=_apply_add_speak_drill,
        undo_fn=_undo_add_speak_drill,
        risk="low",
        refresh_hints=("speak",),
    )

    registry.register(
        "queue_videos",
        schema=QueueVideosPayload,
        description="Queue verified public YouTube immersion clips in Watch.",
        apply_fn=_apply_queue_videos,
        undo_fn=_undo_queue_videos,
        risk="low",
        refresh_hints=("watch",),
    )

    registry.register(
        "update_profile",
        schema=UpdateProfilePayload,
        description="Update CEFR level, dialects, daily limit, goals, or learner notes.",
        apply_fn=_apply_update_profile,
        undo_fn=_undo_update_profile,
        risk="low",
        refresh_hints=("profile",),
    )

    return registry
