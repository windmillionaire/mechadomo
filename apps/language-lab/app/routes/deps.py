"""Shared route dependencies, Memory bridge helpers, multipart parser, and usage caps for Language Lab."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import HTTPException, Request, Response

from app.audio_coach import GeminiAudioCoach, GeminiTTSClient
from app.config import Settings
from app.db import Database
from app.starter_decks import get_starter_cards
from app.youtube import YouTubeCurator
from toolbox_core.auth import TokenSigner, is_dev_bypass_allowed
from toolbox_core.config import check_usage_budget
from toolbox_core.memory import MemoryBridgeClient, MemoryClientError
from toolbox_core.preferences import SuitePrefsDB, effective_suite_tz
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.tz import resolve_request_tz
from toolbox_core.uploads import MAX_UPLOAD_BYTES, parse_multipart_or_json

logger = logging.getLogger("language_lab.deps")

RECORDING_RETENTION_SECONDS = 30 * 24 * 3600
_LISTEN_QUOTED_RE = re.compile(r"«([^»]+)»")
_SIGN_PREFIX_RE = re.compile(r"^(?:SIGN|MENU):\s*", re.IGNORECASE)


@dataclass
class AppRuntime:
    """Per-app runtime state attached to ``app.state.runtime``."""

    cfg: Settings
    db: Database
    suite_prefs_db: SuitePrefsDB
    signer: TokenSigner
    coach: GeminiAudioCoach
    tts: GeminiTTSClient
    yt: YouTubeCurator
    proposal_registry: ProposalRegistry
    agy_runner: Any
    memory_client: MemoryBridgeClient


def get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


def resolve_user_tz(request: Request, rt: AppRuntime, user: dict[str, Any]) -> str:
    """Resolve request timezone honoring the user's pinned Suite timezone."""
    suite_tz = effective_suite_tz(rt.suite_prefs_db.get_prefs(str(user.get("email") or "")))
    return resolve_request_tz(request, suite_tz=suite_tz)


def resolve_user_profile(rt: AppRuntime, user_id: str, profile_id: str = "") -> dict[str, Any]:
    """Resolve an explicit user-owned profile_id (404 if missing) or the active profile."""
    pid = (profile_id or "").strip()
    if pid:
        prof = rt.db.get_profile(user_id, pid)
        if not prof:
            raise HTTPException(status_code=404, detail="Profile not found.")
        return prof
    return rt.db.get_active_profile(user_id)


def get_current_user(request: Request, response: Response) -> dict[str, Any]:
    return request.app.state.current_user(request, response)


def convert_language_card_for_memory(
    raw: dict[str, Any],
    *,
    prof: dict[str, Any],
    language_origin: str = "",
    dedupe_key: str = "",
) -> dict[str, Any]:
    """Translate a Language Lab starter/tutor/mined card dict into a Memory card payload."""
    old_type = str(raw.get("card_type") or "recall").strip().lower()
    mem_type = "cloze" if old_type == "cloze" else "basic"
    front = str(raw.get("front") or "").strip()
    back = str(raw.get("back") or "").strip()
    example = str(raw.get("example") or "").strip()
    raw_notes = str(raw.get("notes") or "").strip()
    notes_parts = []
    if example:
        notes_parts.append(f"Example: {example}")
    if raw_notes:
        notes_parts.append(raw_notes)
    notes = "\n\n".join(notes_parts)[:1200]

    deck_name = str(prof.get("name") or "Language").strip()[:80] or "Language"
    sub_deck = str(raw.get("deck") or "").strip()
    tags: list[str] = []
    if sub_deck and sub_deck.lower() != deck_name.lower():
        tags.append(sub_deck[:40])
    if old_type in {"speak", "listen", "sign", "cloze"} and old_type not in {t.lower() for t in tags}:
        tags.append(old_type)

    voice_dialect = str(raw.get("voice_dialect") or raw.get("tts_dialect") or "").strip()
    if not voice_dialect:
        voice_dialect = str(
            prof.get("listening_dialect") if old_type == "listen" else prof.get("spoken_dialect") or "es-MX"
        ).strip()

    audio_first = old_type == "listen"
    audio_text = ""
    if old_type == "listen":
        m = _LISTEN_QUOTED_RE.search(front)
        audio_text = (m.group(1).strip() if m else (example or front))[:500]
    elif old_type == "sign":
        audio_text = _SIGN_PREFIX_RE.sub("", front).strip()[:500]

    pid = str(prof.get("id") or "")
    clean_origin = language_origin.rstrip("/")
    source_ref: dict[str, Any] = {"profile_id": pid} if pid else {}
    if sub_deck:
        source_ref["sub_deck"] = sub_deck
    source_url = ""
    vid = str(raw.get("video_id") or "").strip()
    if vid:
        c_start = int(raw.get("clip_start_sec") or 0)
        c_end = int(raw.get("clip_end_sec") or 0)
        source_ref.update({"video_id": vid, "clip_start_sec": c_start, "clip_end_sec": c_end})
        if clean_origin:
            source_url = (
                f"{clean_origin}/#tab=watch&profile={quote(pid)}"
                f"&video={quote(vid)}&start={c_start}&end={c_end}"
            )
    elif old_type == "speak" and back:
        source_ref.update({"card_type": "speak", "phrase": back[:240], "dialect": voice_dialect})
        if clean_origin:
            source_url = (
                f"{clean_origin}/#tab=speak&profile={quote(pid)}"
                f"&phrase={quote(back[:240])}&dialect={quote(voice_dialect)}"
            )

    return {
        "deck": deck_name,
        "card_type": mem_type,
        "front": front,
        "back": back,
        "hint": str(raw.get("hint") or "").strip()[:300],
        "notes": notes,
        "tags": tags[:8],
        "tts_dialect": voice_dialect[:24],
        "audio_first": audio_first,
        "audio_text": audio_text,
        "source_app": "language",
        "source_id": pid,
        "source_ref": source_ref,
        "source_label": deck_name[:180],
        "source_url": source_url,
        "dedupe_key": dedupe_key,
    }


def push_starter_cards_to_memory(
    rt: AppRuntime,
    user: dict[str, Any],
    prof: dict[str, Any],
    preset_key: str,
) -> int:
    """Push starter preset cards to Memory idempotently via dedupe_key when Memory bridge is configured."""
    if not rt.memory_client.is_configured:
        return 0
    starter_cards = get_starter_cards(preset_key)
    if not starter_cards:
        return 0
    pid = str(prof.get("id") or "")
    payload_cards = [
        convert_language_card_for_memory(
            item,
            prof=prof,
            language_origin=rt.cfg.language_origin,
            dedupe_key=f"starter:{preset_key}:{pid}:{idx}",
        )
        for idx, item in enumerate(starter_cards)
        if str(item.get("front") or "").strip() and str(item.get("back") or "").strip()
    ]
    if not payload_cards:
        return 0
    try:
        res = rt.memory_client.create_cards_bulk(
            str(user["email"]),
            payload_cards,
            deck=str(prof.get("name") or "Language"),
            daily_new_limit=int(prof.get("daily_new_limit") or 12),
            tts_dialect=str(prof.get("spoken_dialect") or ""),
        )
        return int(res.get("created") or 0)
    except MemoryClientError as exc:
        logger.warning("Could not push starter cards for %s to Memory: %s", preset_key, exc)
        return 0


def overlay_profiles_memory_stats(
    rt: AppRuntime,
    user: dict[str, Any],
    profiles: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Overlay Memory card & due counts onto Language Lab profile dicts."""
    if not rt.memory_client.is_configured:
        for prof in profiles:
            prof["card_count"] = 0
            prof["deck_count"] = 0
            prof["due_review_count"] = 0
            prof["new_available_count"] = 0
            prof["due_count"] = 0
            prof["memory_origin"] = ""
        return profiles

    summary = rt.memory_client.get_summary(str(user["email"]), source_app="language")
    raw_by_source = summary.get("by_source_id")
    by_source: dict[str, Any] = raw_by_source if isinstance(raw_by_source, dict) else {}
    raw_by_deck = summary.get("by_deck")
    by_deck: dict[str, Any] = raw_by_deck if isinstance(raw_by_deck, dict) else {}
    origin = rt.memory_client.resolve_public_origin()
    for prof in profiles:
        pid = str(prof.get("id") or "")
        pname = str(prof.get("name") or "")
        cand = by_source.get(pid)
        bucket: dict[str, Any] | None = cand if isinstance(cand, dict) else None
        if bucket is None and pname:
            cand_deck = by_deck.get(pname)
            if isinstance(cand_deck, dict):
                bucket = cand_deck
        total = int(bucket.get("total") or 0) if isinstance(bucket, dict) else 0
        due = int(bucket.get("due") or 0) if isinstance(bucket, dict) else 0
        prof["card_count"] = total
        prof["deck_count"] = 1 if total > 0 else 0
        prof["due_review_count"] = due
        prof["new_available_count"] = 0
        prof["due_count"] = due
        prof["memory_origin"] = origin
    return profiles


def public_boot_config(cfg: Settings, *, request: Request | None = None) -> dict[str, Any]:
    dev_active = is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request)
    return {
        "app": "language-lab",
        "app_key": cfg.app_key,
        "app_name": cfg.app_name,
        "tagline": cfg.tagline,
        "google_oauth_client_id": cfg.google_oauth_client_id,
        "dev_bypass_enabled": dev_active,
        "dev_bypass_active": dev_active,
        "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
        "sentry_environment": cfg.sentry_environment,
        "sentry_release": cfg.sentry_release,
    }


def enforce_usage_caps(rt: AppRuntime, user: dict[str, Any]) -> None:
    def _get_monthly_usage(email: str | None) -> dict[str, Any]:
        usage = rt.db.get_monthly_usage(user_id=user["id"] if email is not None else None)
        return {
            "total_tokens": usage["total_tokens"],
            "cost_usd": usage["estimated_usd"],
        }

    check_usage_budget(rt.cfg, user, _get_monthly_usage)


def prune_old_recordings(rec_dir: Path) -> None:
    cutoff = time.time() - RECORDING_RETENTION_SECONDS
    try:
        for p in rec_dir.iterdir():
            if p.is_file() and p.stat().st_mtime < cutoff:
                p.unlink(missing_ok=True)
    except OSError:
        pass


async def parse_form_or_json(
    request: Request,
    *,
    max_file_bytes: int = MAX_UPLOAD_BYTES,
    max_files: int = 4,
) -> tuple[dict[str, str], dict[str, tuple[bytes, str, str]]]:
    """Parse JSON, form-urlencoded, or multipart requests with streaming byte caps."""
    parsed = await parse_multipart_or_json(
        request,
        max_file_bytes=max_file_bytes,
        max_files=max_files,
        allow_json=True,
        file_field_hints=("file", "audio", "image", "media"),
    )
    fields = {k: vals[-1] for k, vals in parsed.fields.items() if vals}
    files: dict[str, tuple[bytes, str, str]] = {}
    for up in parsed.files:
        if up.field_name:
            files[up.field_name] = (up.data, up.content_type, up.filename)
    return fields, files
