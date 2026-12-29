"""Shared route dependencies, multipart/JSON parser, usage caps, and SW rules for Language Lab."""

from __future__ import annotations

import time
from dataclasses import dataclass
from email.parser import BytesParser
from email.policy import default as email_default_policy
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import HTTPException, Request, Response
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.audio_coach import GeminiAudioCoach, GeminiTTSClient
from app.config import Settings
from app.db import Database
from app.youtube import YouTubeCurator
from toolbox_core.auth import TokenSigner, is_dev_bypass_allowed
from toolbox_core.config import check_usage_budget
from toolbox_core.proposals import ProposalRegistry

RECORDING_RETENTION_SECONDS = 30 * 24 * 3600

LANGUAGE_SW_EXTRA_JS = """
self.__TOOLBOX_SW__.cacheableApiPaths = [
  "/api/review/queue",
  "/api/cards",
  "/api/speak/drills",
  "/api/videos",
  "/api/profiles"
];
self.__TOOLBOX_SW__.extraKeepCaches = ["language-data-audio-v1"];
self.__TOOLBOX_SW__.offlineHeader = "X-Language-Offline-Cache";
self.__TOOLBOX_SW__.offlineMessage = "Server asleep or offline; review grades will queue locally.";
self.__TOOLBOX_SW__.extraFetchHandler = function handleLanguageTtsCache(event) {
  const req = event.request;
  if (req.method !== "GET") return false;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin || !url.pathname.startsWith("/api/tts/card/")) {
    return false;
  }
  event.respondWith((async () => {
    const cache = await caches.open("language-data-audio-v1");
    const cached = await cache.match(req);
    if (cached) return cached;
    try {
      const resp = await fetch(req);
      if (resp && resp.status === 200) cache.put(req, resp.clone());
      return resp;
    } catch {
      return new Response(JSON.stringify({ error: "Audio unavailable offline." }), {
        status: 503,
        headers: { "Content-Type": "application/json" }
      });
    }
  })());
  return true;
};
""".strip()


@dataclass
class AppRuntime:
    """Per-app runtime state attached to ``app.state.runtime``."""

    cfg: Settings
    db: Database
    signer: TokenSigner
    coach: GeminiAudioCoach
    tts: GeminiTTSClient
    yt: YouTubeCurator
    proposal_registry: ProposalRegistry
    agy_runner: Any


def get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


def get_current_user(request: Request, response: Response) -> dict[str, Any]:
    return request.app.state.current_user(request, response)


def public_boot_config(cfg: Settings, *, request: Request | None = None) -> dict[str, Any]:
    dev_enabled = bool(not cfg.secure_cookies and cfg.dev_bypass_email)
    dev_active = (
        is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request)
        if request is not None
        else dev_enabled
    )
    return {
        "app": "language-lab",
        "app_key": cfg.app_key,
        "app_name": cfg.app_name,
        "tagline": cfg.tagline,
        "google_oauth_client_id": cfg.google_oauth_client_id,
        "dev_bypass_enabled": dev_enabled,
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
) -> tuple[dict[str, str], dict[str, tuple[bytes, str, str]]]:
    """Parse JSON, form-urlencoded, or multipart requests with stdlib fallback when python-multipart is absent."""
    raw_ct = request.headers.get("content-type") or ""
    content_type = raw_ct.lower()
    fields: dict[str, str] = {}
    files: dict[str, tuple[bytes, str, str]] = {}

    if "application/json" in content_type:
        try:
            body = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON request body.") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Request body must be a JSON object.")
        for k, v in body.items():
            if v is not None:
                fields[str(k)] = str(v)
        return fields, files

    if not content_type:
        return fields, files

    if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        try:
            form = await request.form()
            for key, val in form.multi_items():
                if isinstance(val, StarletteUploadFile):
                    raw_bytes = await val.read()
                    mime = str(val.content_type or "")
                    fname = str(val.filename or "")
                    files[str(key)] = (raw_bytes, mime, fname)
                else:
                    fields[str(key)] = str(val)
            return fields, files
        except (RuntimeError, AssertionError) as exc:
            if "python-multipart" not in str(exc):
                raise HTTPException(status_code=400, detail="Could not parse form payload.") from exc

        raw_body = await request.body()
        if "multipart/form-data" in content_type:
            header_bytes = f"Content-Type: {raw_ct}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1")
            msg = BytesParser(policy=email_default_policy).parsebytes(header_bytes + raw_body)
            if msg.is_multipart():
                for part in msg.iter_parts():
                    disp_name = str(part.get_param("name", header="content-disposition") or "").strip()
                    part_filename = part.get_filename() or ""
                    raw_payload = part.get_payload(decode=True)
                    payload: bytes = raw_payload if isinstance(raw_payload, bytes) else b""
                    if part_filename or disp_name.lower() in {"file", "audio", "image", "media"}:
                        if disp_name:
                            files[disp_name] = (payload, part.get_content_type() or "", part_filename)
                    elif disp_name:
                        fields[disp_name] = payload.decode("utf-8", errors="replace")
        else:
            parsed = parse_qs(raw_body.decode("utf-8", errors="replace"), keep_blank_values=True)
            for k, vals in parsed.items():
                if vals:
                    fields[k] = vals[0]
        return fields, files

    raise HTTPException(
        status_code=415,
        detail="Unsupported Content-Type. Send application/json or multipart/form-data.",
    )
