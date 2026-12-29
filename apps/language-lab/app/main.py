"""FastAPI entrypoint for Language Lab (backed by toolbox_core shared UI chassis & agent kernel)."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import re
import time
import uuid
from collections.abc import AsyncIterator
from email.parser import BytesParser
from email.policy import default as email_default_policy
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.agent_runner import DockerAgyRunner, LanguageAgentRunner
from app.audio_coach import (
    MIME_TO_EXT,
    AudioCoachError,
    GeminiAudioCoach,
    GeminiTTSClient,
    normalize_audio_mime,
)
from app.auth import (
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    AuthError,
    TokenSigner,
    verify_google_credential,
)
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import Database, current_month_prefix
from app.extractor import extract_cards, extract_drill
from app.fsrs import parse_iso_utc
from app.prompts import (
    StreamingProposalSanitizer,
    export_tutor_workspace,
    extract_proposals_with_malformed,
)
from app.proposals import (
    VALID_PROPOSAL_ACTIONS,
    LanguageProposalContext,
    build_proposal_registry,
)
from app.starter_decks import PRESET_CATALOG, get_placement_items
from app.tz import resolve_request_tz, today_iso_in_tz
from app.youtube import YouTubeCurator, YouTubeError, extract_youtube_id
from toolbox_core.agent_runner import (
    ToolboxAgentRunner,
    format_recovery_transcript,
    format_sse_event,
)
from toolbox_core.auth import check_queue_owner, healthz_response, install_origin_csrf_middleware
from toolbox_core.bootstrap import register_bootstrap_routes
from toolbox_core.config import touch_activity
from toolbox_core.gemini_extract import ExtractionError
from toolbox_core.overrides import load_custom_prompt
from toolbox_core.proposals import ProposalError, ProposalUndoExpiredError
from toolbox_core.ui import (
    mount_app_static,
    mount_toolbox_ui,
    sw_response,
    toolbox_ui_head_tags,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"

_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,120}$")
_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
_RECORDING_RETENTION_SECONDS = 30 * 24 * 3600


async def _parse_form_or_json(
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
                if hasattr(val, "read"):
                    raw_bytes = await val.read()
                    mime = str(getattr(val, "content_type", "") or "")
                    fname = str(getattr(val, "filename", "") or "")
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
                    payload = part.get_payload(decode=True) or b""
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


class GoogleLoginPayload(BaseModel):
    credential: str


class CreateProfilePayload(BaseModel):
    preset_key: str = "spanish_travel"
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


class UpdateProfilePayload(BaseModel):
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


class PreferencesPayload(BaseModel):
    accent_mode: str


class CardCreatePayload(BaseModel):
    deck: str = "General"
    card_type: str = "recall"
    front: str
    back: str
    example: str = ""
    notes: str = ""
    voice_dialect: str = ""
    video_id: str = ""
    clip_start_sec: int = 0
    clip_end_sec: int = 0


class CardUpdatePayload(BaseModel):
    deck: str | None = None
    card_type: str | None = None
    front: str | None = None
    back: str | None = None
    example: str | None = None
    notes: str | None = None
    voice_dialect: str | None = None
    suspended: bool | None = None


class CardImportPayload(BaseModel):
    cards: list[dict[str, Any]]


class ReviewGradePayload(BaseModel):
    card_id: str
    grade: int
    elapsed_ms: int = 0
    speaking_attempt_id: str = ""
    client_review_id: str = ""
    reviewed_at: str = ""


class ReviewSyncPayload(BaseModel):
    reviews: list[ReviewGradePayload] = Field(max_length=200)


class TTSPhrasePayload(BaseModel):
    text: str
    voice_dialect: str = "es-MX"
    speed: str = "normal"


class DrillCreatePayload(BaseModel):
    title: str
    category: str = "scenario"
    difficulty: str = "A2"
    prompt: str
    target_phrase: str = ""
    focus_sounds: list[str] = Field(default_factory=list)


class TroubleUpdatePayload(BaseModel):
    resolved: bool


class PlacementEvalPayload(BaseModel):
    responses: list[dict[str, Any]]


class VideoCuratePayload(BaseModel):
    query: str = ""
    topic_tag: str = ""
    duration_bucket: str = "medium"
    max_results: int = 8


class VideoAddPayload(BaseModel):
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


class ThreadCreatePayload(BaseModel):
    title: str = "Language Tutor"


class TutorTurnPayload(BaseModel):
    message: str
    model: str = ""
    active_tab: str = ""


class ProposalActionPayload(BaseModel):
    message_id: str = ""
    proposal_id: str = ""
    proposal_ids: list[str] = Field(default_factory=list)
    reason: str = ""


def _touch_activity(settings: Settings) -> None:
    touch_activity(settings.activity_touch_path, data_dir=settings.data_dir)


def _prune_old_recordings(rec_dir: Path) -> None:
    cutoff = time.time() - _RECORDING_RETENTION_SECONDS
    try:
        for p in rec_dir.iterdir():
            if p.is_file() and p.stat().st_mtime < cutoff:
                p.unlink(missing_ok=True)
    except OSError:
        pass


def create_language_app(
    settings: Settings | None = None,
    *,
    audio_coach: GeminiAudioCoach | None = None,
    tts_client: GeminiTTSClient | None = None,
    youtube_curator: YouTubeCurator | None = None,
    runner: DockerAgyRunner | None = None,
    proposal_undo_window_seconds: float = 10.0,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    signer = TokenSigner(cfg.app_secret_key)
    coach = audio_coach or GeminiAudioCoach(cfg)
    tts = tts_client or GeminiTTSClient(cfg)
    yt = youtube_curator or YouTubeCurator(cfg)
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    agy_runner: Any = runner or LanguageAgentRunner(cfg, proposal_registry=proposal_registry)

    app = FastAPI(title="Language Lab", docs_url=None, redoc_url=None)
    mount_toolbox_ui(app)
    static_url = mount_app_static(app, STATIC_DIR, prefix="/static")
    install_origin_csrf_middleware(app, get_allowed_origins=lambda: (cfg.language_origin,))

    def _public_cfg_dict() -> dict[str, Any]:
        dev_enabled = bool(not cfg.secure_cookies and cfg.dev_bypass_email)
        return {
            "app": "language-lab",
            "app_key": "language",
            "app_name": "Language Lab",
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "dev_bypass_enabled": dev_enabled,
            "dev_bypass_active": dev_enabled,
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
        }

    def _set_session_cookie(response: Response, user: dict[str, Any]) -> None:
        token = signer.sign_session(user["id"], user["email"], user["role"])
        response.set_cookie(
            key=SESSION_COOKIE,
            value=token,
            max_age=SESSION_MAX_AGE,
            httponly=True,
            secure=cfg.secure_cookies,
            samesite="lax",
            path="/",
        )

    def _current_user(request: Request) -> dict[str, Any]:
        token = request.cookies.get(SESSION_COOKIE) or ""
        payload = signer.verify_session(token) if token else None
        if not payload:
            raise HTTPException(status_code=401, detail="Not signed in.")
        user = db.get_user(str(payload["uid"]))
        if not user:
            raise HTTPException(status_code=401, detail="Session expired.")
        live_role = cfg.role_for_email(user["email"])
        if not live_role and not (
            not cfg.secure_cookies and cfg.dev_bypass_email and user["email"] == cfg.dev_bypass_email
        ):
            raise HTTPException(status_code=403, detail="Account is no longer on the allowlist.")
        if live_role and live_role != user["role"]:
            user = db.upsert_user(
                email=user["email"], name=user["name"], picture=user["picture"], role=live_role
            )
        _touch_activity(cfg)
        check_queue_owner(request, user["id"])
        return user

    def _capabilities_for_user(_user: dict[str, Any]) -> dict[str, Any]:
        return {
            "gemini_configured": bool(cfg.gemini_api_key),
            "youtube_search_configured": bool(cfg.youtube_api_key),
            "accent_model": cfg.accent_model,
            "fast_accent_model": cfg.fast_accent_model,
            "tts_model": cfg.tts_model,
        }

    def _bootstrap_extra_for_user(user: dict[str, Any]) -> dict[str, Any]:
        profile = db.get_active_profile(user["id"])
        profiles = db.list_profiles(user["id"])
        return {
            "config": _public_cfg_dict(),
            "profile": profile,
            "profiles": profiles,
            "presets": list(PRESET_CATALOG.values()),
        }

    def _suite_for_user(user: dict[str, Any]) -> dict[str, Any]:
        return get_suite_apps_for_user(
            user["email"],
            cfg.allowlist_file,
            cfg.wake_origin,
            "language",
            base_domain=cfg.base_domain,
            user_role=str(user.get("role") or ""),
        )

    # ── Shared Strict-401 Bootstrap & Auth Boundaries (/api/bootstrap, /api/me, /api/auth/me) ──

    register_bootstrap_routes(
        app,
        app_key="language",
        get_current_user=_current_user,
        capabilities=_capabilities_for_user,
        extra_builder=_bootstrap_extra_for_user,
        suite_builder=_suite_for_user,
        also_auth_me=True,
        allowlist_file=cfg.allowlist_file,
        wake_origin=cfg.wake_origin,
        base_domain=cfg.base_domain,
    )

    def _enforce_usage_caps(user: dict[str, Any]) -> None:
        limits = cfg.effective_limits()
        app_tok_lim = int(limits.get("app_monthly_token_limit") or 0)
        app_usd_lim = float(limits.get("app_monthly_usd_limit") or 0.0)
        if app_tok_lim > 0 or app_usd_lim > 0:
            app_usage = db.get_monthly_usage()
            if app_tok_lim > 0 and app_usage["total_tokens"] >= app_tok_lim:
                raise HTTPException(status_code=429, detail="Monthly app token limit reached.")
            if app_usd_lim > 0 and app_usage["estimated_usd"] >= app_usd_lim:
                raise HTTPException(status_code=429, detail="Monthly app spending limit reached.")

        if user["role"] != "admin":
            mem_tok_lim = int(limits.get("member_monthly_token_limit") or 0)
            mem_usd_lim = float(limits.get("member_monthly_usd_limit") or 0.0)
            if mem_tok_lim > 0 or mem_usd_lim > 0:
                u_usage = db.get_monthly_usage(user_id=user["id"])
                if mem_tok_lim > 0 and u_usage["total_tokens"] >= mem_tok_lim:
                    raise HTTPException(status_code=429, detail="Monthly member token limit reached.")
                if mem_usd_lim > 0 and u_usage["estimated_usd"] >= mem_usd_lim:
                    raise HTTPException(status_code=429, detail="Monthly member spending limit reached.")

    # ── Public Shell, PWA & Health ──

    @app.get("/healthz")
    def healthz() -> Response:
        return healthz_response("language-lab", wake_origin=cfg.wake_origin)

    @app.get("/")
    def index() -> HTMLResponse:
        head_tags = toolbox_ui_head_tags("language", include_advisor=True, include_importmap=True)
        raw_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        rendered = raw_html.replace("<!-- TOOLBOX_UI_HEAD -->", head_tags)
        rendered = rendered.replace('href="/static/styles.css"', f'href="{static_url("styles.css")}"')
        rendered = rendered.replace('src="/static/app.js"', f'src="{static_url("app.js")}"')
        return HTMLResponse(content=rendered, headers={"Cache-Control": "no-store"})

    @app.get("/manifest.json")
    def manifest() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "manifest.json",
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/sw.js")
    def service_worker() -> Response:
        extra_routes_js = """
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
        return sw_response(
            "language",
            app_static_dir=STATIC_DIR,
            extra_precache=[
                "/",
                "/manifest.json",
                "/static/icon.svg",
                static_url("styles.css"),
                static_url("app.js"),
            ],
            extra_routes_js=extra_routes_js,
        )

    @app.get("/api/public-config")
    def public_config() -> dict[str, Any]:
        return _public_cfg_dict()

    # ── Auth ──

    @app.post("/api/auth/google")
    def auth_google(body: GoogleLoginPayload, response: Response) -> dict[str, Any]:
        try:
            info = verify_google_credential(body.credential, cfg)
        except AuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        user = db.upsert_user(
            email=info["email"], name=info["name"], picture=info["picture"], role=info["role"]
        )
        _set_session_cookie(response, user)
        return {"ok": True, "user": user}

    @app.post("/api/auth/dev-login")
    @app.post("/api/auth/dev")
    def auth_dev(response: Response) -> dict[str, Any]:
        if cfg.secure_cookies or not cfg.dev_bypass_email:
            raise HTTPException(status_code=403, detail="Local dev bypass is disabled.")
        role = cfg.role_for_email(cfg.dev_bypass_email) or "admin"
        user = db.upsert_user(
            email=cfg.dev_bypass_email,
            name="Local Learner",
            picture="",
            role=role,
        )
        _set_session_cookie(response, user)
        return {"ok": True, "user": user}

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, Any]:
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"ok": True}

    @app.patch("/api/preferences")
    def update_preferences(
        body: PreferencesPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        mode = db.set_user_accent_mode(user["id"], body.accent_mode)
        return {"ok": True, "accent_mode": mode}

    # ── Profiles & Placement ──

    @app.get("/api/profiles")
    def list_profiles(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {
            "active_profile": db.get_active_profile(user["id"]),
            "profiles": db.list_profiles(user["id"]),
            "presets": list(PRESET_CATALOG.values()),
        }

    @app.post("/api/profiles")
    def create_profile(
        body: CreateProfilePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        overrides = body.model_dump(exclude={"preset_key"}, exclude_none=True)
        prof = db.create_profile_from_preset(user["id"], body.preset_key, overrides=overrides)
        return {"ok": True, "profile": prof, "profiles": db.list_profiles(user["id"])}

    @app.patch("/api/profiles/{profile_id}")
    def update_profile(
        profile_id: str,
        body: UpdateProfilePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.update_profile(user["id"], profile_id, body.model_dump(exclude_none=True))
        if not prof:
            raise HTTPException(status_code=404, detail="Profile not found.")
        return {"ok": True, "profile": prof}

    @app.post("/api/profiles/{profile_id}/activate")
    def activate_profile(
        profile_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.get_profile(user["id"], profile_id)
        if not prof:
            raise HTTPException(status_code=404, detail="Profile not found.")
        db.set_active_profile(user["id"], profile_id)
        return {"ok": True, "profile": prof}

    @app.delete("/api/profiles/{profile_id}")
    def delete_profile(
        profile_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        if not db.delete_profile(user["id"], profile_id):
            raise HTTPException(
                status_code=400, detail="Cannot delete your only language profile."
            )
        return {
            "ok": True,
            "active_profile": db.get_active_profile(user["id"]),
            "profiles": db.list_profiles(user["id"]),
        }

    @app.get("/api/placement/items")
    def placement_items(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        return {"profile_id": prof["id"], "items": get_placement_items(prof["target_lang"])}

    @app.post("/api/placement/evaluate")
    def placement_evaluate(
        body: PlacementEvalPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        _enforce_usage_caps(user)
        prof = db.get_active_profile(user["id"])
        if not body.responses:
            raise HTTPException(status_code=400, detail="Submit at least one diagnostic answer.")
        try:
            result = coach.evaluate_placement(profile=prof, responses=body.responses)
        except AudioCoachError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        usage = result.pop("usage", {})
        db.log_usage(
            user_id=user["id"],
            workflow="placement",
            model=str(result.get("model_used") or cfg.accent_model),
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            cached_tokens=usage.get("cached_tokens", 0),
        )
        updated = db.update_profile(
            user["id"],
            prof["id"],
            {
                "cefr_level": result["cefr_level"],
                "daily_new_limit": result["recommended_daily_new"],
                "placement": result,
            },
        )
        return {"ok": True, "placement": result, "profile": updated}

    # ── FSRS Review Queue & Cards ──

    @app.get("/api/review/queue")
    def review_queue(
        request: Request,
        deck: str = Query(default=""),
        limit: int = Query(default=30, ge=1, le=100),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        tz = resolve_request_tz(request)
        queue = db.get_due_queue(user["id"], prof["id"], deck=deck, limit=limit, tz_name=tz)
        return {"profile": prof, "effective_timezone": tz, **queue}

    @app.post("/api/review/grade")
    def review_grade(
        body: ReviewGradePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        if body.grade not in {1, 2, 3, 4}:
            raise HTTPException(status_code=400, detail="Grade must be 1, 2, 3, or 4.")
        res = db.record_review(
            user["id"],
            body.card_id,
            grade=body.grade,
            elapsed_ms=body.elapsed_ms,
            speaking_attempt_id=body.speaking_attempt_id,
            client_review_id=body.client_review_id,
            reviewed_at=parse_iso_utc(body.reviewed_at),
        )
        if not res:
            raise HTTPException(status_code=404, detail="Card not found.")
        return {"ok": True, **res}

    @app.post("/api/review/sync")
    def review_sync(
        body: ReviewSyncPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        accepted_ids: list[str] = []
        duplicate_ids: list[str] = []
        rejected_ids: list[str] = []
        for item in body.reviews:
            rid = item.client_review_id
            if not rid.strip() or item.grade not in {1, 2, 3, 4}:
                rejected_ids.append(rid)
                continue
            res = db.record_review(
                user["id"],
                item.card_id,
                grade=item.grade,
                elapsed_ms=item.elapsed_ms,
                speaking_attempt_id=item.speaking_attempt_id,
                client_review_id=item.client_review_id,
                reviewed_at=parse_iso_utc(item.reviewed_at),
            )
            if not res:
                rejected_ids.append(rid)
            elif res.get("deduped"):
                duplicate_ids.append(rid)
            else:
                accepted_ids.append(rid)
        return {
            "ok": not rejected_ids,
            "synced": len(accepted_ids),
            "deduped": len(duplicate_ids),
            "accepted_ids": accepted_ids,
            "duplicate_ids": duplicate_ids,
            "rejected_ids": rejected_ids,
        }

    @app.get("/api/cards")
    def list_cards(
        deck: str = Query(default=""),
        card_type: str = Query(default=""),
        search: str = Query(default=""),
        include_suspended: bool = Query(default=True),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        cards = db.list_cards(
            user["id"],
            prof["id"],
            deck=deck,
            card_type=card_type,
            search=search,
            include_suspended=include_suspended,
        )
        return {"profile_id": prof["id"], "cards": cards}

    @app.post("/api/cards")
    def create_card(
        body: CardCreatePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        if not body.front.strip() or not body.back.strip():
            raise HTTPException(status_code=400, detail="Both front and back are required.")
        prof = db.get_active_profile(user["id"])
        card = db.add_card(
            user["id"],
            prof["id"],
            deck=body.deck,
            card_type=body.card_type,
            front=body.front,
            back=body.back,
            example=body.example,
            notes=body.notes,
            voice_dialect=body.voice_dialect or prof["spoken_dialect"],
            source="manual",
            video_id=body.video_id,
            clip_start_sec=body.clip_start_sec,
            clip_end_sec=body.clip_end_sec,
        )
        return {"ok": True, "card": card}

    @app.post("/api/cards/import")
    def import_cards(
        body: CardImportPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        created = db.add_cards_bulk(user["id"], prof["id"], body.cards[:250], source="import")
        return {"ok": True, "imported": len(created), "cards": created}

    @app.post("/api/cards/extract")
    async def extract_cards_route(
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        _enforce_usage_caps(user)
        fields, files = await _parse_form_or_json(request)
        text = fields.get("text", "")
        pid = fields.get("profile_id", "").strip()
        prof = (db.get_profile(user["id"], pid) if pid else None) or db.get_active_profile(user["id"])
        media_tuple = files.get("file") or files.get("image") or files.get("media")
        media_bytes = media_tuple[0] if media_tuple else None
        mime_type = media_tuple[1] if media_tuple else ""
        filename = media_tuple[2] if media_tuple else ""
        try:
            extracted = await asyncio.to_thread(
                extract_cards,
                api_key=cfg.gemini_api_key,
                profile=prof,
                text=text,
                media_bytes=media_bytes,
                mime_type=mime_type,
                filename=filename,
                model=cfg.fast_accent_model,
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        return {"ok": True, "profile_id": prof["id"], **extracted}

    @app.patch("/api/cards/{card_id}")
    def update_card(
        card_id: str,
        body: CardUpdatePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        card = db.update_card(user["id"], card_id, body.model_dump(exclude_none=True))
        if not card:
            raise HTTPException(status_code=404, detail="Card not found.")
        return {"ok": True, "card": card}

    @app.delete("/api/cards/{card_id}")
    def delete_card(
        card_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        if not db.delete_card(user["id"], card_id):
            raise HTTPException(status_code=404, detail="Card not found.")
        return {"ok": True}

    # ── Cached Native TTS ──

    @app.get("/api/tts/card/{card_id}")
    def tts_card(
        card_id: str,
        speed: str = Query(default="normal"),
        user: dict[str, Any] = Depends(_current_user),
    ) -> FileResponse:
        card = db.get_card(user["id"], card_id)
        if not card:
            raise HTTPException(status_code=404, detail="Card not found.")
        if card["card_type"] == "listen":
            quoted = re.search(r"«([^»]+)»", card["front"])
            spoken_text = quoted.group(1) if quoted else (card["example"] or card["front"])
        elif card["card_type"] == "sign":
            spoken_text = re.sub(r"^(?:SIGN|MENU):\s*", "", card["front"], flags=re.IGNORECASE)
        else:
            spoken_text = card["back"]

        _enforce_usage_caps(user)
        try:
            wav_path, cached, usage = tts.synthesize_or_get_cached(
                user_id=user["id"],
                text=spoken_text,
                voice_dialect=card.get("voice_dialect") or "es-MX",
                speed=speed,
            )
        except AudioCoachError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        if not cached and usage:
            db.log_usage(
                user_id=user["id"],
                workflow="tts",
                model=cfg.tts_model,
                input_tokens=usage.get("input_tokens", 0),
                output_tokens=usage.get("output_tokens", 0),
            )
        return FileResponse(
            wav_path,
            media_type="audio/wav",
            headers={"Cache-Control": "private, max-age=604800", "X-TTS-Cached": "1" if cached else "0"},
        )

    @app.post("/api/tts/phrase")
    def tts_phrase(
        body: TTSPhrasePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> FileResponse:
        _enforce_usage_caps(user)
        try:
            wav_path, cached, usage = tts.synthesize_or_get_cached(
                user_id=user["id"],
                text=body.text,
                voice_dialect=body.voice_dialect,
                speed=body.speed,
            )
        except AudioCoachError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        if not cached and usage:
            db.log_usage(
                user_id=user["id"],
                workflow="tts",
                model=cfg.tts_model,
                input_tokens=usage.get("input_tokens", 0),
                output_tokens=usage.get("output_tokens", 0),
            )
        return FileResponse(
            wav_path,
            media_type="audio/wav",
            headers={"Cache-Control": "private, max-age=604800", "X-TTS-Cached": "1" if cached else "0"},
        )

    # ── Speaking Lab & Two-Pass Neon Accent Coach ──

    @app.post("/api/speak/evaluate")
    async def speak_evaluate(
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        _enforce_usage_caps(user)
        fields, files = await _parse_form_or_json(request)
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
        try:
            duration_sec = float(fields.get("duration_sec") or 0.0)
        except ValueError:
            duration_sec = 0.0
        mode = fields.get("mode", "")

        prof = db.get_active_profile(user["id"])
        eval_mode = mode.strip().lower() or user.get("accent_mode") or "neon"

        try:
            result = await asyncio.to_thread(
                coach.evaluate_speech,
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
        rec_dir = cfg.user_recordings_dir(user["id"])
        _prune_old_recordings(rec_dir)
        rec_name = f"rec_{uuid.uuid4().hex[:12]}{ext}"
        (rec_dir / rec_name).write_bytes(raw_bytes)

        usage = result.pop("usage", {})
        db.log_usage(
            user_id=user["id"],
            workflow=f"accent_{result['eval_mode']}",
            model=str(result.get("model_used") or cfg.accent_model),
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            cached_tokens=usage.get("cached_tokens", 0),
        )
        attempt = db.record_speaking_attempt(
            user["id"],
            prof["id"],
            card_id=card_id,
            video_id=video_id,
            drill_id=drill_id,
            prompt_text=prompt_text,
            target_text=target_text,
            audio_filename=rec_name,
            audio_mime=clean_mime,
            duration_sec=duration_sec,
            blind_heard=result["blind_heard"],
            intelligibility=result["intelligibility"],
            headline=result["headline"],
            fixes=result["fixes"],
            natural_alt=result["natural_alt"],
            trouble_tags=result["trouble_tags"],
            model_used=result["model_used"],
            eval_mode=result["eval_mode"],
        )
        return {
            "ok": True,
            "attempt": attempt,
            "suggested_fsrs_grade": result["suggested_fsrs_grade"],
            "passes": result.get("passes", 2),
            "audio_url": f"/api/speak/recording/{rec_name}",
        }

    @app.get("/api/speak/recording/{filename}")
    def get_recording(
        filename: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> FileResponse:
        if ".." in filename or "/" in filename or "\\" in filename or not _SAFE_FILENAME_RE.match(filename):
            raise HTTPException(status_code=400, detail="Invalid filename.")
        rec_dir = cfg.user_recordings_dir(user["id"]).resolve()
        path = (rec_dir / filename).resolve()
        if not path.is_relative_to(rec_dir) or not path.is_file():
            raise HTTPException(status_code=404, detail="Recording not found.")
        return FileResponse(path, headers={"Cache-Control": "private, max-age=3600"})

    @app.get("/api/speak/drills")
    def list_drills(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        return {
            "profile_id": prof["id"],
            "drills": db.list_speak_drills(user["id"], prof["id"]),
            "attempts": db.list_speaking_attempts(user["id"], prof["id"], limit=15),
            "trouble_spots": db.list_trouble_spots(user["id"], prof["id"]),
        }

    @app.post("/api/speak/drills")
    def create_drill(
        body: DrillCreatePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        drill = db.add_speak_drill(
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

    @app.post("/api/drills/extract")
    async def extract_drill_route(
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        _enforce_usage_caps(user)
        fields, files = await _parse_form_or_json(request)
        text = fields.get("text", "")
        pid = fields.get("profile_id", "").strip()
        prof = (db.get_profile(user["id"], pid) if pid else None) or db.get_active_profile(user["id"])
        media_tuple = files.get("file") or files.get("image") or files.get("media")
        media_bytes = media_tuple[0] if media_tuple else None
        mime_type = media_tuple[1] if media_tuple else ""
        filename = media_tuple[2] if media_tuple else ""
        try:
            extracted = await asyncio.to_thread(
                extract_drill,
                api_key=cfg.gemini_api_key,
                profile=prof,
                text=text,
                media_bytes=media_bytes,
                mime_type=mime_type,
                filename=filename,
                model=cfg.fast_accent_model,
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        return {"ok": True, "profile_id": prof["id"], **extracted}

    @app.patch("/api/trouble-spots/{trouble_id}")
    def update_trouble_spot(
        trouble_id: str,
        body: TroubleUpdatePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        if not db.toggle_trouble_spot_resolved(user["id"], trouble_id, body.resolved):
            raise HTTPException(status_code=404, detail="Trouble spot not found.")
        return {"ok": True}

    # ── YouTube Immersion Watch Tab ──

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

    def _extract_region_code(dialect: str) -> str:
        clean = (dialect or "").strip()
        if "-" not in clean:
            return ""
        part = clean.rsplit("-", 1)[-1].upper()
        return part if len(part) == 2 and part.isalpha() else ""

    def _suggested_youtube_queries_for_profile(prof: dict[str, Any]) -> list[dict[str, str]]:
        preset = PRESET_CATALOG.get(prof.get("preset_key") or "")
        if preset:
            return list(preset.get("youtube_queries") or [])

        lang = (prof.get("target_lang") or "es").strip().lower()[:2] or "es"
        region = _extract_region_code(prof.get("listening_dialect") or "") or _extract_region_code(
            prof.get("spoken_dialect") or ""
        )
        lang_name = _LANG_DISPLAY_NAMES.get(lang, str(prof.get("name") or lang).strip() or lang)
        cefr = str(prof.get("cefr_level") or "A2").strip().upper()
        level = "beginner" if cefr.startswith("A") else ("advanced" if cefr.startswith("C") else "intermediate")
        goal = str(prof.get("goal_title") or "").strip()

        queries: list[dict[str, str]] = [
            {
                "topic": goal or f"Comprehensible {lang_name}",
                "query": " ".join(part for part in ("comprehensible input", lang_name, level, goal) if part),
                "region": region,
                "lang": lang,
            }
        ]
        interests = [str(it).strip() for it in (prof.get("interests") or []) if str(it).strip()]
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

    @app.get("/api/videos")
    def list_videos(
        status: str = Query(default="all"),
        topic_tag: str = Query(default=""),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        return {
            "profile_id": prof["id"],
            "youtube_search_configured": bool(cfg.youtube_api_key),
            "suggested_queries": _suggested_youtube_queries_for_profile(prof),
            "videos": db.list_videos(user["id"], prof["id"], status=status, topic_tag=topic_tag),
        }

    @app.post("/api/videos/curate")
    def curate_videos(
        body: VideoCuratePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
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
            found = yt.search_curated_videos(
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
                db.upsert_video(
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

    @app.post("/api/videos/add")
    def add_video_url(
        body: VideoAddPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        try:
            yt_id = extract_youtube_id(body.url)
            meta = yt.fetch_video_metadata(yt_id)
        except YouTubeError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        video = db.upsert_video(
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

    @app.post("/api/videos/{video_id}/analyze")
    def analyze_video(
        video_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        _enforce_usage_caps(user)
        prof = db.get_active_profile(user["id"])
        video = db.get_video(user["id"], video_id)
        if not video:
            raise HTTPException(status_code=404, detail="Video not found.")
        already_sec = db.analyzed_youtube_seconds_today()
        try:
            res = yt.analyze_video_with_gemini(
                youtube_id=video["youtube_id"],
                profile=prof,
                already_analyzed_sec_today=already_sec,
                video_duration_sec=int(video.get("duration_sec") or 0),
            )
        except YouTubeError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        usage = res.get("usage") or {}
        db.log_usage(
            user_id=user["id"],
            workflow="youtube_breakdown",
            model=str(res.get("model_used") or cfg.youtube_breakdown_model),
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            cached_tokens=usage.get("cached_tokens", 0),
        )
        bd = res["breakdown"]
        updated = db.save_video_breakdown(
            user["id"],
            video_id,
            bd,
            dialect_tag=bd.get("dialect_tag") or "",
            cefr_estimate=bd.get("cefr_estimate") or "",
        )
        return {"ok": True, "video": updated}

    @app.post("/api/videos/{video_id}/mine")
    def mine_video_phrase(
        video_id: str,
        body: MinePhrasePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        video = db.get_video(user["id"], video_id)
        if not video:
            raise HTTPException(status_code=404, detail="Video not found.")
        if not body.phrase.strip() or not body.meaning.strip():
            raise HTTPException(status_code=400, detail="Phrase and meaning are required.")
        card = db.add_card(
            user["id"],
            prof["id"],
            deck=body.deck or "YouTube Immersion",
            card_type=body.card_type,
            front=body.meaning if body.card_type in {"speak", "recall"} else f"«{body.phrase}»",
            back=body.phrase if body.card_type in {"speak", "recall"} else body.meaning,
            example=body.phrase,
            notes=body.note or f"From YouTube: {video['title']}",
            voice_dialect=prof["listening_dialect"] if body.card_type == "listen" else prof["spoken_dialect"],
            source="youtube",
            video_id=video["youtube_id"],
            clip_start_sec=body.start_sec,
            clip_end_sec=body.end_sec,
        )
        return {"ok": True, "card": card}

    @app.patch("/api/videos/{video_id}")
    def patch_video(
        video_id: str,
        body: VideoStatusPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        updated = db.update_video_status(user["id"], video_id, body.status)
        if not updated:
            raise HTTPException(status_code=404, detail="Video not found or invalid status.")
        return {"ok": True, "video": updated}

    @app.delete("/api/videos/{video_id}")
    def delete_video(
        video_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        if not db.delete_video(user["id"], video_id):
            raise HTTPException(status_code=404, detail="Video not found.")
        return {"ok": True}

    # ── AI Tutor Drawer (Shared ToolboxAgentRunner + Canonical Proposals v1 & 10s Undo) ──

    @app.get("/api/tutor/threads")
    def list_tutor_threads(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        threads = db.list_threads(user["id"], prof["id"])
        if not threads:
            threads = [db.create_thread(user["id"], prof["id"], f"{prof['name']} Tutor")]
        return {"threads": threads}

    @app.post("/api/tutor/threads")
    def create_tutor_thread(
        body: ThreadCreatePayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        prof = db.get_active_profile(user["id"])
        thread = db.create_thread(user["id"], prof["id"], body.title or f"{prof['name']} Tutor")
        return {"ok": True, "thread": thread}

    @app.get("/api/tutor/threads/{thread_id}/messages")
    def get_tutor_messages(
        thread_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        thread = db.get_thread(user["id"], thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {"thread": thread, "messages": db.list_messages(user["id"], thread_id)}

    @app.delete("/api/tutor/threads/{thread_id}")
    def delete_tutor_thread(
        thread_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        if not db.delete_thread(user["id"], thread_id):
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {"ok": True}

    @app.post("/api/tutor/cancel")
    async def cancel_tutor_turn(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        ok = await agy_runner.cancel(user["id"])
        return {"ok": ok}

    @app.post("/api/tutor/threads/{thread_id}/stream")
    async def stream_tutor_turn(
        request: Request,
        thread_id: str,
        body: TutorTurnPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> StreamingResponse:
        _enforce_usage_caps(user)
        thread = db.get_thread(user["id"], thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail="Thread not found.")
        msg_text = body.message.strip()
        if not msg_text:
            raise HTTPException(status_code=400, detail="Message cannot be empty.")

        prof = db.get_active_profile(user["id"])
        db.add_message(user["id"], thread_id, role="user", content=msg_text)

        existing_msgs = db.list_messages(user["id"], thread_id)
        if len(existing_msgs) <= 1 and thread["title"].endswith("Tutor"):
            short_title = msg_text.splitlines()[0][:52].strip()
            if len(short_title) >= 4:
                db.update_thread(user["id"], thread_id, title=short_title)

        tz = resolve_request_tz(request)
        custom_prompt = load_custom_prompt(cfg.data_dir)
        ws = export_tutor_workspace(
            cfg.user_workspace_dir(user["id"]),
            profile=prof,
            trouble_spots=db.list_trouble_spots(user["id"], prof["id"]),
            review_stats=db.get_due_queue(user["id"], prof["id"], limit=10, tz_name=tz),
            recent_speaking=db.list_speaking_attempts(user["id"], prof["id"], limit=10),
            recent_videos=db.list_videos(user["id"], prof["id"], status="all"),
            custom_prompt=custom_prompt,
        )
        turn_prompt = (
            f"{msg_text}\n\n## Custom User Instructions\n{custom_prompt}"
            if custom_prompt and not thread.get("conversation_id")
            else msg_text
        )
        chosen_model = body.model.strip() or cfg.resolve_auto_model(user["role"], workflow="chat")
        turn_id = uuid.uuid4().hex[:10]

        def _finalize_assistant_message(ev: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
            raw_proposals = ev.get("proposals")
            malformed: list[str] = list(ev.get("malformed_proposals") or [])
            if isinstance(raw_proposals, list) and "clean_text" in ev:
                clean_prose = str(ev.get("clean_text") or "")
                proposals: list[dict[str, Any]] = []
                for p in raw_proposals:
                    if not isinstance(p, dict):
                        continue
                    act = str(p.get("action") or p.get("kind") or "").strip().lower()
                    if act not in VALID_PROPOSAL_ACTIONS:
                        malformed.append(json.dumps(p, ensure_ascii=False))
                        continue
                    item = dict(p)
                    item["action"] = act
                    item["kind"] = act
                    proposals.append(item)
            else:
                raw_out = str(ev.get("raw_text") or ev.get("content") or "")
                clean_prose, proposals, parsed_malformed = extract_proposals_with_malformed(raw_out)
                malformed.extend(parsed_malformed)

            saved_msg = db.add_message(
                user["id"],
                thread_id,
                role="assistant",
                content=clean_prose,
                proposals=proposals,
                steps=list(ev.get("steps") or []),
                model=str(ev.get("model") or chosen_model),
                duration_seconds=float(ev.get("duration_seconds") or 0.0),
            )
            if ev.get("conversation_id"):
                db.update_thread(user["id"], thread_id, conversation_id=str(ev["conversation_id"]))
            usage = ev.get("usage") or {}
            db.log_usage(
                user_id=user["id"],
                workflow="tutor_chat",
                model=str(ev.get("model") or chosen_model),
                auth_mode=str(ev.get("auth_mode") or "api_key"),
                input_tokens=usage.get("input_tokens", 0),
                output_tokens=usage.get("output_tokens", 0),
                cached_tokens=usage.get("cached_tokens", 0),
            )
            return saved_msg, malformed

        def _build_recovery_prompt() -> str:
            prior = existing_msgs[:-1] if existing_msgs else []
            transcript = format_recovery_transcript(prior)
            base = (
                f"{msg_text}\n\n## Custom User Instructions\n{custom_prompt}"
                if custom_prompt
                else msg_text
            )
            return f"{transcript}\n\n{base}" if transcript else base

        async def _sse() -> AsyncIterator[str]:
            sanitizer = StreamingProposalSanitizer()
            if isinstance(agy_runner, ToolboxAgentRunner):
                stream_iter = agy_runner.stream_turn(
                    scope_id=user["id"],
                    turn_id=turn_id,
                    user_id=user["id"],
                    user_role=user["role"],
                    workspace_dir=ws,
                    prompt=turn_prompt,
                    conversation_id=thread.get("conversation_id") or "",
                    model=chosen_model,
                    effort=cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort,
                    active_tab=body.active_tab,
                    fallback_prompt=_build_recovery_prompt,
                )
            else:
                stream_iter = agy_runner.run_turn(
                    scope_key=user["id"],
                    turn_id=turn_id,
                    user_id=user["id"],
                    user_role=user["role"],
                    workspace_dir=ws,
                    prompt=turn_prompt,
                    conversation_id=thread.get("conversation_id") or "",
                    model=chosen_model,
                    active_tab=body.active_tab,
                )

            try:
                async for ev in stream_iter:
                    kind = ev.get("type")
                    if kind == "delta":
                        safe_text, prop_ev = sanitizer.feed_snapshot(str(ev.get("content") or ""))
                        yield format_sse_event({"type": "delta", "content": safe_text})
                        if prop_ev is not None:
                            yield format_sse_event({"type": "proposal_building", **prop_ev})
                    elif kind == "done":
                        saved_msg, malformed = _finalize_assistant_message(ev)
                        yield format_sse_event(
                            {
                                **ev,
                                "type": "done",
                                "clean_text": saved_msg["content"],
                                "proposals": saved_msg["proposals"],
                                "malformed_proposals": malformed,
                                "message": saved_msg,
                            }
                        )
                    else:
                        yield format_sse_event(ev)
            except Exception as exc:
                yield format_sse_event({"type": "error", "error": str(exc), "message": str(exc)})

        return StreamingResponse(
            _sse(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/tutor/proposals/apply")
    def apply_proposal(
        body: ProposalActionPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        found = db.find_proposal(user["id"], body.proposal_id, message_id=body.message_id)
        if found is None:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        mid, proposals, idx = found
        target = proposals[idx]
        if target.get("status") == "applied":
            return {"ok": True, "already_applied": True, "proposal": target}

        prof = db.get_active_profile(user["id"])
        ctx = LanguageProposalContext(user_id=user["id"], profile_id=prof["id"], db=db)
        try:
            res = proposal_registry.apply_one(target, context=ctx, raise_on_error=True)
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        updated = dict(res["proposal"])
        updated["kind"] = updated["action"]
        updated["applied_summary"] = res.get("summary", "")
        proposals[idx] = updated
        db.update_message_proposals(user["id"], mid, proposals)
        return {
            "ok": True,
            "summary": res.get("summary", ""),
            "proposal": updated,
            "undoable": bool(res.get("undoable")),
            "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
            "refresh_hints": list(res.get("refresh_hints") or []),
            "data": dict(res.get("data") or {}),
        }

    @app.post("/api/tutor/proposals/batch-apply")
    def batch_apply_proposals(
        body: ProposalActionPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        ids = [str(pid).strip() for pid in body.proposal_ids if str(pid).strip()]
        if body.proposal_id.strip():
            ids.insert(0, body.proposal_id.strip())
        ids = list(dict.fromkeys(ids))
        if not ids:
            raise HTTPException(status_code=400, detail="No proposal_ids provided to apply.")

        prof = db.get_active_profile(user["id"])
        ctx = LanguageProposalContext(user_id=user["id"], profile_id=prof["id"], db=db)

        targets: list[tuple[str, dict[str, Any]]] = []
        for pid in ids:
            found = db.find_proposal(user["id"], pid, message_id=body.message_id)
            if found is not None:
                mid, proposals, idx = found
                targets.append((mid, proposals[idx]))

        if not targets:
            raise HTTPException(status_code=404, detail="No matching proposals found.")

        batch_res = proposal_registry.apply_batch([p for _, p in targets], context=ctx)
        mid_by_pid = {str(p.get("id") or ""): mid for mid, p in targets}
        for prop in [*(batch_res.get("applied") or []), *(batch_res.get("failed") or [])]:
            if isinstance(prop, dict) and prop.get("id"):
                updated = dict(prop)
                updated["kind"] = updated.get("action") or updated.get("kind") or ""
                if updated.get("meta", {}).get("result_summary"):
                    updated["applied_summary"] = updated["meta"]["result_summary"]
                db.replace_proposal(
                    user["id"],
                    str(updated["id"]),
                    updated,
                    message_id=mid_by_pid.get(str(updated["id"]), body.message_id),
                )
        return batch_res

    @app.post("/api/tutor/proposals/dismiss")
    def dismiss_proposal(
        body: ProposalActionPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        ids = [str(pid).strip() for pid in body.proposal_ids if str(pid).strip()]
        if body.proposal_id.strip():
            ids.insert(0, body.proposal_id.strip())
        ids = list(dict.fromkeys(ids))
        if not ids:
            raise HTTPException(status_code=400, detail="No proposal_id provided to dismiss.")

        dismissed: list[dict[str, Any]] = []
        for pid in ids:
            found = db.find_proposal(user["id"], pid, message_id=body.message_id)
            if found is None:
                if len(ids) == 1:
                    raise HTTPException(status_code=404, detail="Proposal not found.")
                continue
            mid, proposals, idx = found
            target = proposals[idx]
            if target.get("status") != "pending":
                continue
            res = proposal_registry.dismiss_one(target, reason=body.reason)
            updated = dict(res["proposal"])
            updated["kind"] = updated["action"]
            proposals[idx] = updated
            db.update_message_proposals(user["id"], mid, proposals)
            dismissed.append(updated)

        return {
            "ok": True,
            "proposal": dismissed[0] if dismissed else None,
            "dismissed": dismissed,
            "count": len(dismissed),
        }

    @app.post("/api/tutor/proposals/{proposal_id}/undo")
    def undo_proposal(
        proposal_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        found = db.find_proposal(user["id"], proposal_id)
        if found is None:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        mid, proposals, idx = found
        target = proposals[idx]
        prof = db.get_active_profile(user["id"])
        ctx = LanguageProposalContext(user_id=user["id"], profile_id=prof["id"], db=db)
        try:
            res = proposal_registry.undo_applied(target, context=ctx)
        except ProposalUndoExpiredError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        updated = dict(res["proposal"])
        updated["kind"] = updated["action"]
        proposals[idx] = updated
        db.update_message_proposals(user["id"], mid, proposals)
        return {
            "ok": True,
            "proposal": updated,
            "summary": res.get("summary", ""),
            "refresh_hints": list(res.get("refresh_hints") or []),
            "data": dict(res.get("data") or {}),
        }

    # ── Export & Admin Usage ──

    @app.get("/api/export")
    def export_data(
        request: Request,
        format: str = Query(default="json"),
        user: dict[str, Any] = Depends(_current_user),
    ) -> Response:
        prof = db.get_active_profile(user["id"])
        today_local = today_iso_in_tz(resolve_request_tz(request))
        data = db.export_user_data(user["id"], prof["id"])
        if format.lower() == "csv":
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(["deck", "card_type", "front", "back", "example", "notes", "voice_dialect", "state", "reps", "due_at"])
            for c in data["cards"]:
                writer.writerow([
                    c["deck"],
                    c["card_type"],
                    c["front"],
                    c["back"],
                    c["example"],
                    c["notes"],
                    c["voice_dialect"],
                    c["state"],
                    c["reps"],
                    c["due_at"],
                ])
            return Response(
                content=buf.getvalue(),
                media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="language-lab-cards-{today_local}.csv"'},
            )
        return Response(
            content=json.dumps(data, indent=2, ensure_ascii=False),
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="language-lab-export-{today_local}.json"'},
        )

    @app.get("/api/admin/usage")
    def admin_usage(
        month: str = Query(default=""),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        if user["role"] != "admin":
            raise HTTPException(status_code=403, detail="Admin access required.")
        mk = month.strip() if _MONTH_RE.match(month.strip()) else current_month_prefix()
        return db.get_monthly_usage(month_key=mk)

    return app
