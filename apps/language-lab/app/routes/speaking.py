"""Speaking Lab, two-pass Neon accent evaluation, drills, and trouble spot routes."""

from __future__ import annotations

import asyncio
import re
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.audio_coach import MAX_AUDIO_BYTES, MIME_TO_EXT, AudioCoachError, normalize_audio_mime
from app.extractor import extract_drill
from app.routes.deps import (
    AppRuntime,
    enforce_usage_caps,
    get_current_user,
    get_runtime,
    parse_form_or_json,
    prune_old_recordings,
    resolve_user_profile,
)
from toolbox_core.gemini_extract import DEFAULT_MAX_MEDIA_BYTES, ExtractionError

router = APIRouter()

_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,120}$")


def _attach_audio_availability(rec_dir: Path, attempt: dict[str, Any]) -> dict[str, Any]:
    fname = str(attempt.get("audio_filename") or "").strip()
    is_valid_name = bool(fname and ".." not in fname and _SAFE_FILENAME_RE.match(fname))
    has_file = False
    if is_valid_name:
        resolved_dir = rec_dir.resolve()
        candidate = (resolved_dir / fname).resolve()
        has_file = candidate.is_relative_to(resolved_dir) and candidate.is_file()
    return {
        **attempt,
        "audio_available": has_file,
        "audio_expired": bool(fname and not has_file),
        "audio_url": f"/api/speak/recording/{fname}" if has_file else "",
    }


class DrillCreatePayload(BaseModel):
    profile_id: str = ""
    title: str
    category: str = "scenario"
    difficulty: str = "A2"
    prompt: str
    target_phrase: str = ""
    focus_sounds: list[str] = Field(default_factory=list)


class TroubleUpdatePayload(BaseModel):
    resolved: bool
    profile_id: str = ""


class TTSPhrasePayload(BaseModel):
    text: str
    voice_dialect: str = "es-MX"
    speed: str = "normal"


@router.post("/api/speak/evaluate")
async def speak_evaluate(
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    await asyncio.to_thread(enforce_usage_caps, rt, user)
    fields, files = await parse_form_or_json(request, max_file_bytes=MAX_AUDIO_BYTES)
    audio_tuple = files.get("audio") or files.get("file")
    if audio_tuple is None or not audio_tuple[0]:
        raise HTTPException(status_code=400, detail="Audio recording is required.")
    raw_bytes, raw_mime_part, _ = audio_tuple
    raw_mime = raw_mime_part or "audio/webm"

    prompt_text = fields.get("prompt_text", "")
    target_text = fields.get("target_text", "")
    card_id = fields.get("card_id", "")
    video_id = fields.get("video_id", "")
    drill_id = fields.get("drill_id", "")
    req_profile_id = fields.get("profile_id", "").strip()
    try:
        duration_sec = float(fields.get("duration_sec") or 0.0)
    except ValueError:
        duration_sec = 0.0
    mode = fields.get("mode", "")

    def _resolve_speak_profile() -> dict[str, Any]:
        if req_profile_id:
            found = rt.db.get_profile(user["id"], req_profile_id)
            if not found:
                raise HTTPException(status_code=404, detail="Profile not found.")
            if drill_id:
                drill = rt.db.get_speak_drill(user["id"], drill_id)
                if not drill or str(drill["profile_id"]) != str(found["id"]):
                    raise HTTPException(status_code=404, detail="Speaking drill not found in this profile.")
            if video_id:
                video = rt.db.get_video(user["id"], video_id) or rt.db.get_video_by_youtube_id(
                    user["id"], str(found["id"]), video_id
                )
                if not video or str(video["profile_id"]) != str(found["id"]):
                    raise HTTPException(status_code=404, detail="Video not found in this profile.")
            return found
        if drill_id:
            drill = rt.db.get_speak_drill(user["id"], drill_id)
            if not drill:
                raise HTTPException(status_code=404, detail="Speaking drill not found.")
            drill_prof = rt.db.get_profile(user["id"], str(drill["profile_id"]))
            if drill_prof:
                return drill_prof
        if video_id:
            video = rt.db.get_video(user["id"], video_id)
            if not video:
                raise HTTPException(status_code=404, detail="Video not found.")
            video_prof = rt.db.get_profile(user["id"], str(video["profile_id"]))
            if video_prof:
                return video_prof
        return rt.db.get_active_profile(user["id"])

    prof = await asyncio.to_thread(_resolve_speak_profile)
    raw_mode = mode.strip().lower() or str(user.get("accent_mode") or "deep").strip().lower()
    eval_mode = "fast" if raw_mode == "fast" else "deep"

    try:
        result = await asyncio.to_thread(
            rt.coach.evaluate_speech,
            raw_bytes=raw_bytes,
            mime_type=raw_mime,
            profile=prof,
            prompt_text=prompt_text,
            target_text=target_text,
            mode=eval_mode,
            duration_sec=duration_sec,
        )
    except AudioCoachError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    clean_mime = normalize_audio_mime(raw_mime)
    ext = MIME_TO_EXT.get(clean_mime, ".webm")

    def _persist_recording_and_attempt() -> tuple[str, dict[str, Any]]:
        rec_dir = rt.cfg.user_recordings_dir(user["id"])
        prune_old_recordings(rec_dir)
        rec_filename = f"rec_{uuid.uuid4().hex[:12]}{ext}"
        (rec_dir / rec_filename).write_bytes(raw_bytes)

        usage = result.pop("usage", {})
        rt.db.log_usage(
            user_id=user["id"],
            workflow=f"accent_{result['eval_mode']}",
            model=str(result.get("model_used") or rt.cfg.accent_model),
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            cached_tokens=usage.get("cached_tokens", 0),
        )
        saved_attempt = rt.db.record_speaking_attempt(
            user["id"],
            prof["id"],
            card_id=card_id,
            video_id=video_id,
            drill_id=drill_id,
            prompt_text=prompt_text,
            target_text=target_text,
            audio_filename=rec_filename,
            audio_mime=clean_mime,
            duration_sec=duration_sec,
            blind_heard=result["blind_heard"],
            intelligibility=result["intelligibility"],
            headline=result["headline"],
            fixes=result["fixes"],
            natural_alt=result["natural_alt"],
            trouble_tags=result["trouble_tags"],
            ambiguous_spans=result.get("ambiguous_spans") or [],
            first_listen_clarity=str(result.get("first_listen_clarity") or ""),
            model_used=result["model_used"],
            eval_mode=result["eval_mode"],
        )
        return rec_filename, _attach_audio_availability(rec_dir, saved_attempt)

    rec_name, attempt = await asyncio.to_thread(_persist_recording_and_attempt)
    return {
        "ok": True,
        "attempt": attempt,
        "suggested_fsrs_grade": result["suggested_fsrs_grade"],
        "passes": result.get("passes", 2),
        "audio_url": f"/api/speak/recording/{rec_name}",
    }


@router.get("/api/speak/recording/{filename}")
def get_recording(
    filename: str,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> FileResponse:
    if ".." in filename or "/" in filename or "\\" in filename or not _SAFE_FILENAME_RE.match(filename):
        raise HTTPException(status_code=400, detail="Invalid filename.")
    rec_dir = rt.cfg.user_recordings_dir(user["id"]).resolve()
    path = (rec_dir / filename).resolve()
    if not path.is_relative_to(rec_dir) or not path.is_file():
        raise HTTPException(status_code=404, detail="Recording not found.")
    return FileResponse(path, headers={"Cache-Control": "private, max-age=3600"})


@router.get("/api/speak/drills")
def list_drills(
    profile_id: str = Query(default=""),
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    prof = resolve_user_profile(rt, user["id"], profile_id)
    rec_dir = rt.cfg.user_recordings_dir(user["id"])
    prune_old_recordings(rec_dir)
    attempts = [
        _attach_audio_availability(rec_dir, att)
        for att in rt.db.list_speaking_attempts(user["id"], prof["id"], limit=25)
    ]
    return {
        "profile_id": prof["id"],
        "drills": rt.db.list_speak_drills(user["id"], prof["id"]),
        "attempts": attempts,
        "trouble_spots": rt.db.list_trouble_spots(user["id"], prof["id"]),
    }


@router.post("/api/speak/drills")
def create_drill(
    body: DrillCreatePayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    prof = resolve_user_profile(rt, user["id"], body.profile_id)
    drill = rt.db.add_speak_drill(
        user["id"],
        prof["id"],
        title=body.title,
        category=body.category,
        difficulty=body.difficulty,
        prompt=body.prompt,
        target_phrase=body.target_phrase,
        focus_sounds=body.focus_sounds,
        source="manual",
    )
    return {"ok": True, "drill": drill}


@router.delete("/api/speak/drills/{drill_id}")
def delete_drill(
    drill_id: str,
    profile_id: str = Query(default=""),
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    pid = ""
    if profile_id.strip():
        prof = resolve_user_profile(rt, user["id"], profile_id)
        pid = str(prof["id"])
    if not rt.db.delete_speak_drill(user["id"], drill_id, profile_id=pid):
        raise HTTPException(status_code=404, detail="Speaking drill not found.")
    return {"ok": True, "deleted_id": drill_id}


@router.post("/api/drills/extract")
async def extract_drill_route(
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    await asyncio.to_thread(enforce_usage_caps, rt, user)
    fields, files = await parse_form_or_json(request, max_file_bytes=DEFAULT_MAX_MEDIA_BYTES)
    text = fields.get("text", "")
    pid = fields.get("profile_id", "").strip()

    def _resolve_profile() -> dict[str, Any]:
        return resolve_user_profile(rt, user["id"], pid)

    prof = await asyncio.to_thread(_resolve_profile)
    media_tuple = files.get("file") or files.get("image") or files.get("media")
    media_bytes = media_tuple[0] if media_tuple else None
    mime_type = media_tuple[1] if media_tuple else ""
    filename = media_tuple[2] if media_tuple else ""
    try:
        extracted = await asyncio.to_thread(
            extract_drill,
            api_key=rt.cfg.gemini_api_key,
            profile=prof,
            text=text,
            media_bytes=media_bytes,
            mime_type=mime_type,
            filename=filename,
            model=rt.cfg.fast_accent_model,
        )
    except ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return {"ok": True, "profile_id": prof["id"], **extracted}


@router.patch("/api/trouble-spots/{trouble_id}")
def update_trouble_spot(
    trouble_id: str,
    body: TroubleUpdatePayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    pid = ""
    if body.profile_id.strip():
        prof = resolve_user_profile(rt, user["id"], body.profile_id)
        pid = str(prof["id"])
    if not rt.db.toggle_trouble_spot_resolved(user["id"], trouble_id, body.resolved, profile_id=pid):
        raise HTTPException(status_code=404, detail="Trouble spot not found.")
    return {"ok": True}


@router.post("/api/tts/phrase")
def tts_phrase(
    body: TTSPhrasePayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> FileResponse:
    enforce_usage_caps(rt, user)
    try:
        wav_path, cached, usage = rt.tts.synthesize_or_get_cached(
            user_id=user["id"],
            text=body.text,
            voice_dialect=body.voice_dialect,
            speed=body.speed,
        )
    except AudioCoachError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    if not cached and usage:
        rt.db.log_usage(
            user_id=user["id"],
            workflow="tts",
            model=rt.cfg.tts_model,
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
        )
    return FileResponse(
        wav_path,
        media_type="audio/wav",
        headers={"Cache-Control": "private, max-age=604800", "X-TTS-Cached": "1" if cached else "0"},
    )
