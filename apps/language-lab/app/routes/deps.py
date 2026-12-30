"""Shared route dependencies, multipart/JSON parser, and usage caps for Language Lab."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request, Response

from app.audio_coach import GeminiAudioCoach, GeminiTTSClient
from app.config import Settings
from app.db import Database
from app.youtube import YouTubeCurator
from toolbox_core.auth import TokenSigner, is_dev_bypass_allowed
from toolbox_core.config import check_usage_budget
from toolbox_core.preferences import SuitePrefsDB, effective_suite_tz
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.tz import resolve_request_tz
from toolbox_core.uploads import MAX_UPLOAD_BYTES, parse_multipart_or_json

RECORDING_RETENTION_SECONDS = 30 * 24 * 3600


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
