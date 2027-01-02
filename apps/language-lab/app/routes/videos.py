"""YouTube immersion Watch tab curation, breakdown analysis, and phrase mining routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.routes.deps import (
    AppRuntime,
    convert_language_card_for_memory,
    enforce_usage_caps,
    get_current_user,
    get_runtime,
    resolve_user_profile,
)
from app.starter_decks import PRESET_CATALOG
from app.youtube import YouTubeError, extract_youtube_id
from toolbox_core.memory import MemoryClientError

router = APIRouter()

_LANG_DISPLAY_NAMES: dict[str, str] = {
    "es": "Spanish",
    "fr": "French",
    "ja": "Japanese",
    "de": "German",
    "it": "Italian",
    "pt": "Portuguese",
    "ko": "Korean",
    "zh": "Chinese",
    "nl": "Dutch",
    "ca": "Catalan",
    "sv": "Swedish",
    "pl": "Polish",
    "ru": "Russian",
    "ar": "Arabic",
    "hi": "Hindi",
    "el": "Greek",
    "tr": "Turkish",
    "vi": "Vietnamese",
    "th": "Thai",
    "en": "English",
}


class VideoCuratePayload(BaseModel):
    profile_id: str = ""
    query: str = ""
    topic_tag: str = ""
    duration_bucket: str = "medium"
    max_results: int = 8


class VideoAddPayload(BaseModel):
    profile_id: str = ""
    url: str
    topic_tag: str = "Custom"


class VideoStatusPayload(BaseModel):
    status: str


class MinePhrasePayload(BaseModel):
    phrase: str
    meaning: str
    note: str = ""
    card_type: str = "speak"
    deck: str = "YouTube Immersion"
    start_sec: int = 0
    end_sec: int = 0


def _extract_region_code(dialect: str) -> str:
    clean = (dialect or "").strip()
    if "-" not in clean:
        return ""
    part = clean.rsplit("-", 1)[-1].upper()
    return part if len(part) == 2 and part.isalpha() else ""


def _suggested_youtube_queries_for_profile(prof: dict[str, Any]) -> list[dict[str, str]]:
    lang = (prof.get("target_lang") or "es").strip().lower()[:2] or "es"
    region = _extract_region_code(prof.get("listening_dialect") or "") or _extract_region_code(
        prof.get("spoken_dialect") or ""
    )
    lang_name = _LANG_DISPLAY_NAMES.get(lang, str(prof.get("name") or lang).strip() or lang)
    interests = [str(it).strip() for it in (prof.get("interests") or []) if str(it).strip()]

    preset = PRESET_CATALOG.get(prof.get("preset_key") or "")
    if preset:
        queries = [dict(q) for q in (preset.get("youtube_queries") or [])]
        default_interests = {
            str(it).strip().lower()
            for it in ((preset.get("profile") or {}).get("interests") or [])
            if str(it).strip()
        }
        seen_topics = {str(q.get("topic") or "").strip().lower() for q in queries}
        custom_added = 0
        for interest in interests:
            if interest.lower() in default_interests or interest[:48].lower() in seen_topics:
                continue
            queries.append(
                {
                    "topic": interest[:48],
                    "query": f"{lang_name} {interest} vlog",
                    "region": region,
                    "lang": lang,
                }
            )
            seen_topics.add(interest[:48].lower())
            custom_added += 1
            if custom_added >= 3:
                break
        return queries

    cefr = str(prof.get("cefr_level") or "A2").strip().upper()
    level = "beginner" if cefr.startswith("A") else ("advanced" if cefr.startswith("C") else "intermediate")
    goal = str(prof.get("goal_title") or "").strip()

    queries = [
        {
            "topic": goal or f"Comprehensible {lang_name}",
            "query": " ".join(part for part in ("comprehensible input", lang_name, level, goal) if part),
            "region": region,
            "lang": lang,
        }
    ]
    for interest in interests[:3]:
        queries.append(
            {
                "topic": interest[:48],
                "query": f"{lang_name} {interest} vlog",
                "region": region,
                "lang": lang,
            }
        )
    if not interests:
        queries.append(
            {
                "topic": "Everyday Conversation",
                "query": f"{lang_name} everyday conversation vlog",
                "region": region,
                "lang": lang,
            }
        )
    return queries


@router.get("/api/videos")
def list_videos(
    profile_id: str = Query(default=""),
    status: str = Query(default="all"),
    topic_tag: str = Query(default=""),
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    prof = resolve_user_profile(rt, user["id"], profile_id)
    return {
        "profile_id": prof["id"],
        "youtube_search_configured": bool(rt.cfg.youtube_api_key),
        "suggested_queries": _suggested_youtube_queries_for_profile(prof),
        "videos": rt.db.list_videos(user["id"], prof["id"], status=status, topic_tag=topic_tag),
    }


@router.post("/api/videos/curate")
def curate_videos(
    body: VideoCuratePayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    prof = resolve_user_profile(rt, user["id"], body.profile_id)
    queries = _suggested_youtube_queries_for_profile(prof)
    chosen_query = body.query.strip()
    topic = body.topic_tag.strip()
    region = _extract_region_code(prof.get("listening_dialect") or "") or _extract_region_code(
        prof.get("spoken_dialect") or ""
    )
    lang = (prof.get("target_lang") or "es").strip().lower()[:2]

    if not chosen_query and queries:
        q0 = queries[0]
        chosen_query = q0["query"]
        topic = topic or q0.get("topic", "Curated")
        region = q0.get("region", region)
        lang = q0.get("lang", lang)

    try:
        found = rt.yt.search_curated_videos(
            query=chosen_query,
            relevance_language=lang,
            region_code=region,
            duration_bucket=body.duration_bucket,
            max_results=body.max_results,
        )
    except YouTubeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    saved = []
    for item in found:
        saved.append(
            rt.db.upsert_video(
                user["id"],
                prof["id"],
                youtube_id=item["youtube_id"],
                title=item["title"],
                channel=item["channel"],
                duration_sec=item["duration_sec"],
                thumbnail_url=item["thumbnail_url"],
                topic_tag=topic or "Curated",
                dialect_tag=prof.get("listening_dialect") or "",
            )
        )
    return {"ok": True, "added_count": len(saved), "videos": saved}


@router.post("/api/videos/add")
def add_video_url(
    body: VideoAddPayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    prof = resolve_user_profile(rt, user["id"], body.profile_id)
    try:
        yt_id = extract_youtube_id(body.url)
        meta = rt.yt.fetch_video_metadata(yt_id)
    except YouTubeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    video = rt.db.upsert_video(
        user["id"],
        prof["id"],
        youtube_id=meta["youtube_id"],
        title=meta["title"],
        channel=meta["channel"],
        duration_sec=meta["duration_sec"],
        thumbnail_url=meta["thumbnail_url"],
        topic_tag=body.topic_tag or "Custom",
        dialect_tag=prof.get("listening_dialect") or "",
    )
    return {"ok": True, "video": video}


@router.post("/api/videos/{video_id}/analyze")
def analyze_video(
    video_id: str,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    enforce_usage_caps(rt, user)
    video = rt.db.get_video(user["id"], video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found.")
    prof = rt.db.get_profile(user["id"], str(video.get("profile_id") or "")) or rt.db.get_active_profile(user["id"])
    already_sec = rt.db.analyzed_youtube_seconds_today()
    try:
        res = rt.yt.analyze_video_with_gemini(
            youtube_id=video["youtube_id"],
            profile=prof,
            already_analyzed_sec_today=already_sec,
            video_duration_sec=int(video.get("duration_sec") or 0),
        )
    except YouTubeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    usage = res.get("usage") or {}
    rt.db.log_usage(
        user_id=user["id"],
        workflow="youtube_breakdown",
        model=str(res.get("model_used") or rt.cfg.youtube_breakdown_model),
        input_tokens=usage.get("input_tokens", 0),
        output_tokens=usage.get("output_tokens", 0),
        cached_tokens=usage.get("cached_tokens", 0),
    )
    bd = res["breakdown"]
    updated = rt.db.save_video_breakdown(
        user["id"],
        video_id,
        bd,
        dialect_tag=bd.get("dialect_tag") or "",
        cefr_estimate=bd.get("cefr_estimate") or "",
    )
    return {"ok": True, "video": updated}


@router.post("/api/videos/{video_id}/mine")
def mine_video_phrase(
    video_id: str,
    body: MinePhrasePayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    video = rt.db.get_video(user["id"], video_id)
    if not video:
        raise HTTPException(status_code=404, detail="Video not found.")
    prof = rt.db.get_profile(user["id"], str(video.get("profile_id") or "")) or rt.db.get_active_profile(user["id"])
    if not body.phrase.strip() or not body.meaning.strip():
        raise HTTPException(status_code=400, detail="Phrase and meaning are required.")
    if not rt.memory_client.is_configured:
        raise HTTPException(status_code=503, detail="Memory bridge is not configured.")
    card_payload = convert_language_card_for_memory(
        {
            "deck": body.deck or "YouTube Immersion",
            "card_type": body.card_type,
            "front": body.meaning if body.card_type in {"speak", "recall"} else f"«{body.phrase}»",
            "back": body.phrase if body.card_type in {"speak", "recall"} else body.meaning,
            "example": body.phrase,
            "notes": body.note or f"From YouTube: {video['title']}",
            "voice_dialect": prof["listening_dialect"] if body.card_type == "listen" else prof["spoken_dialect"],
            "video_id": video["youtube_id"],
            "clip_start_sec": body.start_sec,
            "clip_end_sec": body.end_sec,
        },
        prof=prof,
        language_origin=rt.cfg.language_origin,
    )
    try:
        card = rt.memory_client.create_card(str(user["email"]), card_payload)
    except MemoryClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return {"ok": True, "card": card, "memory_origin": rt.memory_client.resolve_public_origin()}


@router.patch("/api/videos/{video_id}")
def patch_video(
    video_id: str,
    body: VideoStatusPayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    updated = rt.db.update_video_status(user["id"], video_id, body.status)
    if not updated:
        raise HTTPException(status_code=404, detail="Video not found or invalid status.")
    return {"ok": True, "video": updated}


@router.delete("/api/videos/{video_id}")
def delete_video(
    video_id: str,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if not rt.db.delete_video(user["id"], video_id):
        raise HTTPException(status_code=404, detail="Video not found.")
    return {"ok": True}
