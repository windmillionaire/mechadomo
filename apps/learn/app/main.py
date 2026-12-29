"""FastAPI application for Learn (curiosity & rabbit-hole micro-learning PWA)."""

from __future__ import annotations

import asyncio
import logging
import os
import random
import re
import shutil
import uuid
from collections.abc import AsyncIterator
from email.parser import BytesParser
from email.policy import default as email_default_policy
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, ValidationError

from app.agent_runner import LearnAgentRunner
from app.auth import AuthError, TokenSigner, verify_google_credential
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import Database
from app.domains import load_domains_catalog, merge_user_domains, pick_featured_domains
from app.learn_ai import (
    deal_topics,
    deepen_lesson,
    draft_flashcard,
    expand_section,
    extract_flashcard_draft,
    generate_lesson,
    generate_lesson_cards,
    generate_quiz,
    generate_static_illustration,
    grade_short_answer,
    sanitize_svg,
)
from app.prompts import list_lesson_artifacts, write_workspace_context
from app.proposals import LearnProposalContext, build_proposal_registry
from app.recommendations import generate_recommendations
from app.wikimedia import fetch_and_cache_wikimedia_media
from toolbox_core.agent_runner import (
    ToolboxAgentRunner,
    format_recovery_transcript,
    format_sse_event,
)
from toolbox_core.auth import (
    check_queue_owner,
    healthz_response,
    install_origin_csrf_middleware,
    is_dev_bypass_allowed,
)
from toolbox_core.bootstrap import register_bootstrap_routes
from toolbox_core.config import touch_activity
from toolbox_core.gemini_extract import ExtractionError
from toolbox_core.proposals import ProposalError, ProposalUndoExpiredError, normalize_proposal
from toolbox_core.ui import mount_app_static, mount_toolbox_ui, sw_response, toolbox_ui_head_tags

logger = logging.getLogger("learn.main")

STATIC_DIR = Path(__file__).resolve().parent / "static"
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

ADMIN_MODELS: tuple[tuple[str, str], ...] = (
    ("auto", "Auto (Role Default)"),
    ("gemini-4-neon-low", "Gemini Neon (Low)"),
    ("gemini-4-neon-medium", "Gemini Neon (Medium)"),
    ("gemini-4-neon-high", "Gemini Neon (High)"),
    ("gemini-helium-medium", "Gemini Helium (Medium)"),
    ("gemini-helium-high", "Gemini Helium (High)"),
)
MEMBER_MODELS: tuple[tuple[str, str], ...] = (
    ("auto", "Auto (Role Default)"),
    ("gemini-helium-medium", "Gemini Helium (Medium)"),
    ("gemini-helium-high", "Gemini Helium (High)"),
    ("gemini-4-neon-low", "Gemini Neon (Low)"),
)


# ── Request Models ──────────────────────────────────────────────────────────


class GoogleAuthRequest(BaseModel):
    credential: str = Field(min_length=10)


class PreferencesPatchRequest(BaseModel):
    fast_mode: bool | None = None
    pinned_domains: list[str] | None = None
    hidden_domains: list[str] | None = None
    custom_domains: list[dict[str, Any]] | None = None


class DealTopicsRequest(BaseModel):
    count: int = Field(default=4, ge=2, le=6)


class SurpriseRequest(BaseModel):
    domain_key: str = ""
    deep: bool = False
    fast_mode: bool | None = None


class LessonCreateRequest(BaseModel):
    topic: str = Field(min_length=1, max_length=240)
    domain_key: str = "general"
    domain_name: str = ""
    parent_lesson_id: str | None = None
    parent_section_id: str = ""
    deep: bool = False
    fast_mode: bool | None = None
    force_new: bool = False


class LessonPatchRequest(BaseModel):
    status: str = Field(pattern="^(reading|completed)$")


class LessonDeepenRequest(BaseModel):
    fast_mode: bool | None = None


class SectionExpandRequest(BaseModel):
    focus: str = Field(default="", max_length=240)
    fast_mode: bool | None = None


class MediaGenerateRequest(BaseModel):
    section_id: str = Field(default="", max_length=80)
    prompt_hint: str = Field(default="", max_length=600)
    style: str = Field(default="diagram", pattern="^(|diagram|drawing|painting|photorealistic)$")
    replace_media_id: str = Field(default="", max_length=80)


class QuizSubmitRequest(BaseModel):
    answers: dict[str, Any] = Field(default_factory=dict)


class CardDraftRequest(BaseModel):
    lesson_id: str = ""
    section_id: str = ""
    source_heading: str = ""
    source_text: str = Field(min_length=1, max_length=3000)


class CardCreateRequest(BaseModel):
    front: str = Field(min_length=1, max_length=800)
    back: str = Field(min_length=1, max_length=1600)
    hint: str = Field(default="", max_length=300)
    lesson_id: str | None = None
    section_id: str = ""
    domain_key: str = "general"
    domain_name: str = "General"
    lesson_title: str = ""
    media_id: str = ""
    svg_markup: str = ""


class CardPatchRequest(BaseModel):
    front: str | None = None
    back: str | None = None
    hint: str | None = None
    suspended: bool | None = None


class ReviewGradeRequest(BaseModel):
    card_id: str = Field(min_length=1)
    grade: int = Field(ge=1, le=4)
    elapsed_ms: int = Field(default=0, ge=0)
    client_review_id: str = Field(default="", max_length=120)
    reviewed_at: str = Field(default="", max_length=64)


class RecommendationsRequest(BaseModel):
    scope_type: str = Field(pattern="^(lesson|domain|trail|recent)$")
    scope_key: str = Field(default="", max_length=120)


class ShelfCreateRequest(BaseModel):
    kind: str = Field(default="book", pattern="^(book|video)$")
    title: str = Field(min_length=1, max_length=220)
    creator: str = Field(default="", max_length=160)
    why: str = Field(default="", max_length=500)
    url: str = Field(default="", max_length=500)
    thumbnail_url: str = Field(default="", max_length=500)
    meta: dict[str, Any] = Field(default_factory=dict)
    domain_key: str = "general"
    domain_name: str = "General"
    lesson_id: str | None = None
    lesson_title: str = ""
    note: str = Field(default="", max_length=500)


class ShelfPatchRequest(BaseModel):
    status: str | None = Field(default=None, pattern="^(saved|done)$")
    note: str | None = Field(default=None, max_length=500)


class AdvisorThreadCreateRequest(BaseModel):
    lesson_id: str | None = None
    title: str = "Guide"


class AdvisorChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    lesson_id: str | None = None
    artifact_context: str = Field(default="", max_length=600)
    build_artifact: bool = False
    model: str = "auto"
    active_tab: str = Field(default="", max_length=40)


class ProposalApplyRequest(BaseModel):
    proposal_id: str = ""
    id: str = ""
    title: str = ""
    action: str = ""
    summary: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    lesson_id: str | None = None


class BatchApplyProposalsRequest(BaseModel):
    proposal_ids: list[str] = Field(default_factory=list)
    proposals: list[dict[str, Any]] = Field(default_factory=list)
    lesson_id: str | None = None


class DismissProposalsRequest(BaseModel):
    proposal_id: str = ""
    proposal_ids: list[str] = Field(default_factory=list)
    reason: str = ""


class LessonShareCreateRequest(BaseModel):
    recipient_emails: list[str] = Field(default_factory=list, max_length=20)
    note: str = Field(default="", max_length=300)
    include_trail: bool = True
    target_artifact_slug: str = Field(default="", max_length=120)
    target_section_id: str = Field(default="", max_length=80)


LEARN_SW_EXTRA_ROUTES_JS = """
const MEDIA_CACHE = "learn-media-v1";
self.__TOOLBOX_SW__.cacheableApiPaths = [
  "/api/domains",
  "/api/review/queue",
  "/api/cards",
  "/api/atlas",
  "/api/shelf",
  "/api/lessons",
];
self.__TOOLBOX_SW__.extraKeepCaches = [MEDIA_CACHE];
self.__TOOLBOX_SW__.offlineHeader = "X-Learn-Offline-Cache";
self.__TOOLBOX_SW__.offlineMessage = "Learn server is currently asleep or offline.";
self.__TOOLBOX_SW__.extraFetchHandler = (event, ctx) => {
  const url = new URL(event.request.url);
  if (/^\\/api\\/lessons\\/[^/]+\\/media\\/[^/]+$/.test(url.pathname)) {
    event.respondWith(
      caches.open(MEDIA_CACHE).then(async (cache) => {
        const hit = await cache.match(event.request);
        if (hit) return hit;
        const resp = await fetch(event.request);
        if (resp.ok) cache.put(event.request, resp.clone());
        return resp;
      }),
    );
    return true;
  }
  if (/^\\/api\\/lessons\\/[^/]+$/.test(url.pathname)) {
    event.respondWith(
      (async () => {
        const cache = await caches.open(DATA_CACHE);
        try {
          const resp = await ctx.fetchWithTimeout(event.request);
          if (resp.ok) {
            cache.put(event.request, resp.clone());
            return resp;
          }
          if (!ctx.isOriginUnavailable(resp)) return resp;
        } catch {
          // fall through to offline cache
        }
        const cached = await cache.match(event.request);
        if (cached) {
          const headers = new Headers(cached.headers);
          headers.set("X-Learn-Offline-Cache", "1");
          return new Response(cached.body, {
            status: cached.status,
            statusText: cached.statusText,
            headers,
          });
        }
        return new Response(
          JSON.stringify({ detail: "Learn server is currently asleep or offline." }),
          { status: 503, headers: { "Content-Type": "application/json" } },
        );
      })(),
    );
    return true;
  }
  return false;
};
self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "CLEAR_USER_CACHES") {
    event.waitUntil(caches.delete(MEDIA_CACHE));
  }
});
""".strip()


async def _parse_card_draft_form(
    request: Request,
    content_type: str,
) -> tuple[str, str, bytes | None, str, str]:
    """Parse multipart or urlencoded card autofill payloads with stdlib fallback."""
    raw_text = ""
    raw_lesson_id = ""
    media_bytes: bytes | None = None
    mime_type = ""
    filename = ""

    if "multipart/form-data" in content_type:
        try:
            form = await request.form()
            cand = form.get("text")
            if not isinstance(cand, str) or not cand.strip():
                alt = form.get("source_text")
                cand = alt if isinstance(alt, str) else ""
            raw_text = cand
            lid = form.get("lesson_id")
            raw_lesson_id = lid if isinstance(lid, str) else ""
            upload = form.get("file")
            if upload is not None and not isinstance(upload, str):
                filename = str(getattr(upload, "filename", "") or "").strip()
                mime_type = str(getattr(upload, "content_type", "") or "").strip()
                raw_bytes = await upload.read()
                if raw_bytes:
                    media_bytes = raw_bytes
                elif filename:
                    raise HTTPException(status_code=400, detail="Uploaded file is empty.")
        except (RuntimeError, AssertionError):
            body_bytes = await request.body()
            header_ct = request.headers.get("content-type") or "multipart/form-data"
            msg = BytesParser(policy=email_default_policy).parsebytes(
                f"Content-Type: {header_ct}\r\nMIME-Version: 1.0\r\n\r\n".encode() + body_bytes
            )
            if msg.is_multipart():
                for part in msg.iter_parts():
                    name = (part.get_param("name", header="content-disposition") or "").strip()
                    part_filename = part.get_filename()
                    payload = part.get_payload(decode=True) or b""
                    if name == "file" or part_filename:
                        filename = str(part_filename or "").strip()
                        mime_type = str(part.get_content_type() or "").strip()
                        if payload:
                            media_bytes = payload
                        elif filename:
                            raise HTTPException(status_code=400, detail="Uploaded file is empty.") from None
                    elif name in {"text", "source_text"}:
                        val = payload.decode("utf-8", errors="replace")
                        if val.strip() and not raw_text.strip():
                            raw_text = val
                    elif name == "lesson_id":
                        raw_lesson_id = payload.decode("utf-8", errors="replace")
    else:
        try:
            form = await request.form()
            cand = form.get("text")
            if not isinstance(cand, str) or not cand.strip():
                alt = form.get("source_text")
                cand = alt if isinstance(alt, str) else ""
            raw_text = cand
            lid = form.get("lesson_id")
            raw_lesson_id = lid if isinstance(lid, str) else ""
        except (RuntimeError, AssertionError):
            body_str = (await request.body()).decode("utf-8", errors="replace")
            parsed = parse_qs(body_str, keep_blank_values=True)
            raw_text = (parsed.get("text") or parsed.get("source_text") or [""])[0]
            raw_lesson_id = (parsed.get("lesson_id") or [""])[0]

    return raw_text.strip(), raw_lesson_id.strip(), media_bytes, mime_type, filename


# ── App Factory ─────────────────────────────────────────────────────────────


def create_learn_app(
    settings: Settings | None = None,
    *,
    proposal_undo_window_seconds: float = 10.0,
    agent_runner: LearnAgentRunner | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    signer = TokenSigner(cfg.app_secret_key)
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    runner = agent_runner or LearnAgentRunner(cfg, proposal_registry=proposal_registry)
    applied_proposals_cache: dict[tuple[str, str], dict[str, Any]] = {}

    app = FastAPI(title="Learn", docs_url=None, redoc_url=None)
    mount_toolbox_ui(app)
    static_url = mount_app_static(app, STATIC_DIR)
    install_origin_csrf_middleware(
        app,
        get_allowed_origins=lambda: (cfg.app_origin, "http://127.0.0.1:8190", "http://localhost:8190"),
    )

    # ── Helpers ─────────────────────────────────────────────────────────────

    def _current_user_optional(request: Request) -> dict[str, Any] | None:
        raw_cookie = request.cookies.get(signer.cookie_name)
        if not raw_cookie:
            return None
        payload = signer.verify(raw_cookie)
        if not isinstance(payload, dict):
            return None
        uid = str(payload.get("uid") or "")
        email = str(payload.get("email") or "").strip().lower()
        if not uid or not email:
            return None
        role = cfg.role_for_email(email)
        if not role:
            return None
        user = db.get_user(uid)
        if not user:
            return None
        user["role"] = role
        touch_activity(cfg.activity_touch_path)
        check_queue_owner(request, user["id"])
        return user

    def require_user(request: Request) -> dict[str, Any]:
        user = _current_user_optional(request)
        if not user:
            raise HTTPException(status_code=401, detail="Sign in required.")
        return user

    def _check_usage_caps(user: dict[str, Any]) -> None:
        limits = cfg.effective_limits()
        app_tok_lim = int(limits.get("app_monthly_token_limit") or 0)
        app_usd_lim = float(limits.get("app_monthly_usd_limit") or 0.0)
        if app_tok_lim > 0 or app_usd_lim > 0:
            app_u = db.get_monthly_usage(None)
            if app_tok_lim > 0 and app_u["total_tokens"] >= app_tok_lim:
                raise HTTPException(status_code=429, detail="Monthly app AI token limit reached.")
            if app_usd_lim > 0 and app_u["est_usd"] >= app_usd_lim:
                raise HTTPException(status_code=429, detail="Monthly app AI budget reached.")
        if user.get("role") != "admin":
            mem_tok_lim = int(limits.get("member_monthly_token_limit") or 0)
            mem_usd_lim = float(limits.get("member_monthly_usd_limit") or 0.0)
            if mem_tok_lim > 0 or mem_usd_lim > 0:
                mu = db.get_monthly_usage(user["id"])
                if mem_tok_lim > 0 and mu["total_tokens"] >= mem_tok_lim:
                    raise HTTPException(status_code=429, detail="Monthly member AI token limit reached.")
                if mem_usd_lim > 0 and mu["est_usd"] >= mem_usd_lim:
                    raise HTTPException(status_code=429, detail="Monthly member AI budget reached.")

    def _user_domains(user_id: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        prefs = db.get_preferences(user_id)
        base = load_domains_catalog(cfg.data_dir)
        merged = merge_user_domains(
            base,
            pinned=prefs["pinned_domains"],
            hidden=prefs["hidden_domains"],
            custom_domains=prefs["custom_domains"],
        )
        return merged, prefs

    def _enrich_lesson_response(user_id: str, bundle: dict[str, Any]) -> dict[str, Any]:
        lesson_dir = cfg.lesson_dir(user_id, bundle["id"])
        bundle["artifacts"] = list_lesson_artifacts(lesson_dir)
        bundle["artifact_token"] = signer.sign_artifact_scope(user_id, bundle["id"])
        bundle["artifact_origin"] = cfg.artifact_origin
        return bundle

    def _safe_copy_tree_no_symlinks(src_root: Path, dst_root: Path) -> None:
        if not src_root.is_dir() or src_root.is_symlink():
            return
        resolved_src_root = src_root.resolve()
        for dirpath, dirnames, filenames in os.walk(src_root, followlinks=False):
            cur_dir = Path(dirpath)
            safe_dirs: list[str] = []
            for dname in dirnames:
                dpath = cur_dir / dname
                if dpath.is_symlink():
                    continue
                try:
                    if not dpath.resolve().is_relative_to(resolved_src_root):
                        continue
                except OSError:
                    continue
                safe_dirs.append(dname)
            dirnames[:] = safe_dirs

            rel_dir = cur_dir.relative_to(src_root)
            out_dir = dst_root / rel_dir
            out_dir.mkdir(parents=True, exist_ok=True)
            for fname in filenames:
                fpath = cur_dir / fname
                if fpath.is_symlink() or not fpath.is_file():
                    continue
                try:
                    resolved_file = fpath.resolve()
                    if not resolved_file.is_relative_to(resolved_src_root):
                        continue
                except OSError:
                    continue
                shutil.copy2(resolved_file, out_dir / fname)

    def _copy_lesson_assets(
        owner_uid: str,
        src_lesson_id: str,
        dst_uid: str,
        dst_lesson_id: str,
    ) -> None:
        src_dir = (cfg.users_dir / owner_uid / "lessons" / src_lesson_id).resolve()
        if not src_dir.is_dir():
            return
        dst_dir = cfg.lesson_dir(dst_uid, dst_lesson_id)
        src_media = src_dir / "media"
        if src_media.is_dir() and not src_media.is_symlink() and src_media.resolve().is_relative_to(src_dir):
            _safe_copy_tree_no_symlinks(src_media, dst_dir / "media")
        src_artifacts = src_dir / "artifacts"
        if (
            src_artifacts.is_dir()
            and not src_artifacts.is_symlink()
            and src_artifacts.resolve().is_relative_to(src_dir)
        ):
            _safe_copy_tree_no_symlinks(src_artifacts, dst_dir / "artifacts")

    def _set_session_cookie(response: Response, user: dict[str, Any]) -> None:
        token = signer.sign({"uid": user["id"], "email": user["email"]})
        response.set_cookie(
            key=signer.cookie_name,
            value=token,
            max_age=signer.max_age_seconds,
            httponly=True,
            secure=cfg.secure_cookies,
            samesite="lax",
            path="/",
        )

    def _maybe_fetch_wikimedia(user_id: str, lesson_id: str, queries: list[str]) -> None:
        if not queries:
            return
        lesson_dir = cfg.lesson_dir(user_id, lesson_id)
        media_dir = lesson_dir / "media"
        added = 0
        for q in queries[:2]:
            hit = fetch_and_cache_wikimedia_media(q, media_dir, timeout=8)
            if hit:
                db.add_lesson_media(
                    user_id,
                    lesson_id,
                    source="wikimedia",
                    title=hit["title"],
                    caption=hit["caption"],
                    attribution=hit["attribution"],
                    source_url=hit["source_url"],
                    filename=hit["filename"],
                    mime_type=hit["mime_type"],
                )
                added += 1
                if added >= 2:
                    break

    # ── Static & Health Routes ──────────────────────────────────────────────

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return healthz_response()

    @app.get("/")
    def index() -> HTMLResponse:
        raw_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        head_tags = toolbox_ui_head_tags("learn", include_advisor=True, include_importmap=True)
        rendered = (
            raw_html.replace("<!-- TOOLBOX_UI_HEAD -->", head_tags, 1)
            .replace('href="/static/styles.css"', f'href="{static_url("styles.css")}"')
            .replace('src="/static/app.js"', f'src="{static_url("app.js")}"')
            .replace('href="/static/icon.svg"', f'href="{static_url("icon.svg")}"')
        )
        return HTMLResponse(content=rendered, headers={"Cache-Control": "no-store"})

    @app.get("/manifest.json")
    def manifest() -> Response:
        resp = FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.get("/sw.js")
    def service_worker() -> Response:
        return sw_response(
            "learn",
            app_static_dir=STATIC_DIR,
            extra_precache=[
                "/",
                "/manifest.json",
                static_url("styles.css"),
                static_url("app.js"),
                static_url("icon.svg"),
            ],
            extra_routes_js=LEARN_SW_EXTRA_ROUTES_JS,
        )

    # ── Auth, Public Config & Shared Bootstrap ──────────────────────────────

    def _public_config_payload() -> dict[str, Any]:
        return {
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "dev_bypass_enabled": is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies),
            "artifact_origin": cfg.artifact_origin,
            "youtube_enabled": bool(cfg.youtube_api_key),
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
        }

    def _capabilities_for_user(user: dict[str, Any]) -> dict[str, Any]:
        role = str(user.get("role") or "member")
        return {
            "gemini_configured": bool(cfg.gemini_api_key),
            "youtube_enabled": bool(cfg.youtube_api_key),
            "admin_subscription_active": role == "admin" and cfg.admin_auth_mode != "api_key",
            "interactive_artifacts": True,
        }

    def _suite_for_user(user: dict[str, Any]) -> dict[str, Any]:
        return get_suite_apps_for_user(
            user["email"],
            cfg.allowlist_file,
            cfg.wake_origin,
            "learn",
            base_domain=cfg.base_domain,
            user_role=user["role"],
        )

    def _bootstrap_extra_for_user(user: dict[str, Any]) -> dict[str, Any]:
        prefs = db.get_preferences(user["id"])
        due = db.get_due_queue(user["id"], limit=1)
        models = ADMIN_MODELS if user["role"] == "admin" else MEMBER_MODELS
        return {
            **_public_config_payload(),
            "preferences": prefs,
            "continue_lesson": db.get_continue_lesson(user["id"]),
            "due_count": due["due_count"],
            "total_cards": due["total_cards"],
            "models": [{"id": m[0], "label": m[1]} for m in models],
        }

    @app.get("/api/public-config")
    def api_public_config() -> dict[str, Any]:
        return _public_config_payload()

    register_bootstrap_routes(
        app,
        app_key="learn",
        get_current_user=require_user,
        capabilities=_capabilities_for_user,
        extra_builder=_bootstrap_extra_for_user,
        suite_builder=_suite_for_user,
        also_auth_me=True,
        allowlist_file=cfg.allowlist_file,
        wake_origin=cfg.wake_origin,
        base_domain=cfg.base_domain,
    )

    @app.post("/api/auth/google")
    def auth_google(body: GoogleAuthRequest, response: Response) -> dict[str, Any]:
        try:
            info = verify_google_credential(body.credential, cfg)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        user = db.upsert_user(
            email=info["email"],
            name=info["name"],
            picture=info["picture"],
            role=info["role"],
        )
        _set_session_cookie(response, user)
        return {"ok": True, "user": user}

    @app.post("/api/auth/dev")
    @app.post("/api/auth/dev-login")
    def auth_dev(response: Response) -> dict[str, Any]:
        if not is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies):
            raise HTTPException(status_code=403, detail="Local dev sign-in is disabled.")
        role = cfg.role_for_email(cfg.dev_bypass_email) or "admin"
        user = db.upsert_user(
            email=cfg.dev_bypass_email,
            name=cfg.dev_bypass_email.split("@")[0].title(),
            role=role,
        )
        _set_session_cookie(response, user)
        return {"ok": True, "user": user}

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, bool]:
        response.delete_cookie(key=signer.cookie_name, path="/")
        return {"ok": True}

    # ── Domains, Preferences & Discovery ────────────────────────────────────

    @app.get("/api/domains")
    def get_domains(
        count: int = Query(default=8, ge=4, le=20),
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        all_domains, prefs = _user_domains(user["id"])
        featured = pick_featured_domains(all_domains, count=count)
        return {
            "featured": [
                {k: v for k, v in d.items() if k != "seeds"}
                for d in featured
            ],
            "all": [
                {k: v for k, v in d.items() if k != "seeds"}
                for d in all_domains
            ],
            "preferences": prefs,
        }

    @app.patch("/api/preferences")
    def patch_preferences(
        body: PreferencesPatchRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        prefs = db.update_preferences(
            user["id"],
            fast_mode=body.fast_mode,
            pinned_domains=body.pinned_domains,
            hidden_domains=body.hidden_domains,
            custom_domains=body.custom_domains,
        )
        return {"preferences": prefs}

    @app.post("/api/domains/{domain_key}/deal")
    async def api_deal_topics(
        domain_key: str,
        body: DealTopicsRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        _check_usage_caps(user)
        all_domains, _ = _user_domains(user["id"])
        norm_key = domain_key.strip().lower()
        domain = next((d for d in all_domains if d["key"] == norm_key), None)
        if not domain:
            domain = {
                "key": norm_key or "general",
                "name": norm_key.replace("_", " ").title() or "General",
                "blurb": "",
                "seeds": [],
            }
        explored = db.list_explored_titles(user["id"], domain_key=domain["key"], limit=50)
        picks, usage, model_used = await asyncio.to_thread(
            deal_topics,
            cfg,
            domain=domain,
            explored_titles=explored,
            count=body.count,
        )
        if usage.get("total_tokens"):
            db.record_usage(user["id"], workflow="deal_topics", model=model_used, usage=usage)
        return {
            "domain": {k: v for k, v in domain.items() if k != "seeds"},
            "topics": picks,
            "model_used": model_used,
        }

    @app.post("/api/surprise")
    async def api_surprise_lesson(
        body: SurpriseRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        _check_usage_caps(user)
        all_domains, prefs = _user_domains(user["id"])
        visible = [d for d in all_domains if not d.get("hidden")] or all_domains
        if body.domain_key:
            domain = next(
                (d for d in visible if d["key"] == body.domain_key.strip().lower()),
                random.SystemRandom().choice(visible),
            )
        else:
            domain = random.SystemRandom().choice(visible)

        explored = db.list_explored_titles(user["id"], domain_key=domain["key"], limit=50)
        picks, deal_usage, deal_model = await asyncio.to_thread(
            deal_topics,
            cfg,
            domain=domain,
            explored_titles=explored,
            count=3,
        )
        if deal_usage.get("total_tokens"):
            db.record_usage(user["id"], workflow="surprise_deal", model=deal_model, usage=deal_usage)

        chosen = random.SystemRandom().choice(picks)
        use_fast = prefs["fast_mode"] if body.fast_mode is None else bool(body.fast_mode)
        use_admin_sub = user.get("role") == "admin" and cfg.admin_auth_mode != "api_key"
        generated, usage, model_used, auth_mode = await asyncio.to_thread(
            generate_lesson,
            cfg,
            topic=chosen["title"],
            domain_key=domain["key"],
            domain_name=domain["name"],
            deep=body.deep,
            fast_mode=use_fast,
            use_admin_subscription=use_admin_sub,
            user_id=user["id"],
        )
        if usage.get("total_tokens"):
            db.record_usage(
                user["id"],
                workflow="lesson_generate",
                model=model_used,
                usage=usage,
                auth_mode=auth_mode,
            )

        bundle = db.create_lesson(
            user["id"],
            domain_key=generated["domain_key"],
            domain_name=generated["domain_name"],
            title=generated["title"],
            subtitle=generated["subtitle"],
            hook=generated["hook"],
            connections=generated["connections"],
            key_takeaways=generated["key_takeaways"],
            threads=generated["threads"],
            sections=generated["sections"],
            depth_mode="deep" if body.deep else "standard",
            model_used=model_used,
        )
        if generated.get("wikimedia_queries"):
            await asyncio.to_thread(
                _maybe_fetch_wikimedia,
                user["id"],
                bundle["id"],
                generated["wikimedia_queries"],
            )
            bundle = db.get_lesson_bundle(user["id"], bundle["id"]) or bundle
        return {"lesson": _enrich_lesson_response(user["id"], bundle)}

    # ── Lessons, Deep-Dives, Visuals & Artifacts ────────────────────────────

    @app.get("/api/lessons")
    def api_list_lessons(
        domain_key: str = "",
        q: str = "",
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        return {"lessons": db.list_lessons(user["id"], domain_key=domain_key, query=q)}

    def _create_lesson_sync(
        user: dict[str, Any],
        *,
        topic: str,
        domain_key: str = "general",
        domain_name: str = "",
        parent_lesson_id: str | None = None,
        parent_section_id: str = "",
        deep: bool = False,
        fast_mode: bool | None = None,
        force_new: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        if not force_new:
            existing_id = db.find_existing_lesson_by_title(
                user["id"],
                topic,
                parent_lesson_id=parent_lesson_id,
            )
            if existing_id:
                existing_bundle = db.get_lesson_bundle(user["id"], existing_id)
                if existing_bundle:
                    db.touch_lesson_opened(user["id"], existing_id)
                    return _enrich_lesson_response(user["id"], existing_bundle), True

        _check_usage_caps(user)
        all_domains, prefs = _user_domains(user["id"])
        d_key = (domain_key or "general").strip().lower()
        d_match = next((d for d in all_domains if d["key"] == d_key), None)
        d_name = domain_name.strip() or (d_match["name"] if d_match else d_key.replace("_", " ").title())

        parent_ctx = ""
        if parent_lesson_id:
            parent_row = db.get_lesson_row(user["id"], parent_lesson_id)
            if parent_row:
                parent_ctx = str(parent_row["title"])

        use_fast = prefs["fast_mode"] if fast_mode is None else bool(fast_mode)
        use_admin_sub = user.get("role") == "admin" and cfg.admin_auth_mode != "api_key"
        generated, usage, model_used, auth_mode = generate_lesson(
            cfg,
            topic=topic.strip(),
            domain_key=d_key,
            domain_name=d_name,
            parent_context=parent_ctx,
            deep=deep,
            fast_mode=use_fast,
            use_admin_subscription=use_admin_sub,
            user_id=user["id"],
        )
        if usage.get("total_tokens"):
            db.record_usage(
                user["id"],
                workflow="lesson_generate",
                model=model_used,
                usage=usage,
                auth_mode=auth_mode,
            )

        bundle = db.create_lesson(
            user["id"],
            domain_key=generated["domain_key"],
            domain_name=generated["domain_name"],
            title=generated["title"],
            subtitle=generated["subtitle"],
            hook=generated["hook"],
            connections=generated["connections"],
            key_takeaways=generated["key_takeaways"],
            threads=generated["threads"],
            sections=generated["sections"],
            parent_lesson_id=parent_lesson_id,
            parent_section_id=parent_section_id,
            depth_mode="deep" if deep else "standard",
            model_used=model_used,
        )
        if generated.get("wikimedia_queries"):
            _maybe_fetch_wikimedia(user["id"], bundle["id"], generated["wikimedia_queries"])
            bundle = db.get_lesson_bundle(user["id"], bundle["id"]) or bundle
        return _enrich_lesson_response(user["id"], bundle), False

    def _delete_lesson_workspace(user_id: str, lesson_id: str) -> None:
        lesson_path = cfg.users_dir / user_id / "lessons" / lesson_id
        if lesson_path.is_dir():
            shutil.rmtree(lesson_path, ignore_errors=True)

    @app.post("/api/lessons")
    async def api_create_lesson(
        body: LessonCreateRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        lesson, reused = await asyncio.to_thread(
            _create_lesson_sync,
            user,
            topic=body.topic,
            domain_key=body.domain_key,
            domain_name=body.domain_name,
            parent_lesson_id=body.parent_lesson_id,
            parent_section_id=body.parent_section_id,
            deep=body.deep,
            fast_mode=body.fast_mode,
            force_new=body.force_new,
        )
        return {"lesson": lesson, "reused": reused}

    @app.get("/api/lessons/{lesson_id}")
    def api_get_lesson(
        lesson_id: str,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        bundle = db.get_lesson_bundle(user["id"], lesson_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Lesson not found.")
        db.touch_lesson_opened(user["id"], lesson_id)
        return {"lesson": _enrich_lesson_response(user["id"], bundle)}

    @app.patch("/api/lessons/{lesson_id}")
    def api_patch_lesson(
        lesson_id: str,
        body: LessonPatchRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        bundle = db.mark_lesson_status(user["id"], lesson_id, body.status)
        if not bundle:
            raise HTTPException(status_code=404, detail="Lesson not found.")
        return {"lesson": _enrich_lesson_response(user["id"], bundle)}

    @app.delete("/api/lessons/{lesson_id}")
    def api_delete_lesson(
        lesson_id: str,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, bool]:
        ok = db.delete_lesson(user["id"], lesson_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Lesson not found.")
        lesson_path = cfg.users_dir / user["id"] / "lessons" / lesson_id
        if lesson_path.is_dir():
            shutil.rmtree(lesson_path, ignore_errors=True)
        return {"ok": True}

    # ── Cross-User Sharing (Copy-on-Open + Trail Cloning) ───────────────────

    @app.get("/api/share/recipients")
    def api_share_recipients(
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        my_email = str(user.get("email") or "").strip().lower()
        by_email: dict[str, dict[str, Any]] = {}
        for u in db.list_users():
            em = str(u.get("email") or "").strip().lower()
            if not em or em == my_email:
                continue
            if not cfg.role_for_email(em):
                continue
            by_email[em] = {
                "email": em,
                "name": str(u.get("name") or "").strip() or em.split("@")[0],
                "signed_in": True,
            }
        admins, members = cfg.effective_allowlists()
        for em in sorted(admins | members):
            norm = em.strip().lower()
            if not norm or norm == my_email or norm in by_email:
                continue
            by_email[norm] = {
                "email": norm,
                "name": norm.split("@")[0],
                "signed_in": False,
            }
        recipients = sorted(by_email.values(), key=lambda r: (r["name"].lower(), r["email"]))
        return {"recipients": recipients}

    @app.post("/api/lessons/{lesson_id}/share")
    def api_create_lesson_share(
        lesson_id: str,
        body: LessonShareCreateRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        bundle = db.get_lesson_bundle(user["id"], lesson_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Lesson not found.")

        target_slug = (body.target_artifact_slug or "").strip()
        target_art_title = ""
        if target_slug:
            artifacts = list_lesson_artifacts(cfg.lesson_dir(user["id"], lesson_id))
            matched = next((a for a in artifacts if a.get("slug") == target_slug), None)
            if matched:
                target_art_title = str(matched.get("title") or target_slug)
            else:
                target_slug = ""

        target_sec = (body.target_section_id or "").strip()
        if target_sec and not any(s["id"] == target_sec for s in bundle.get("sections", [])):
            target_sec = ""

        # Filter recipients to allowlisted family accounts (link itself still works for any allowlisted user)
        valid_recips = [
            em.strip().lower()
            for em in body.recipient_emails
            if em and em.strip() and cfg.role_for_email(em.strip().lower())
        ]

        share = db.create_lesson_share(
            owner_user=user,
            lesson_id=lesson_id,
            recipient_emails=valid_recips,
            note=body.note,
            include_trail=body.include_trail,
            target_artifact_slug=target_slug,
            target_artifact_title=target_art_title,
            target_section_id=target_sec,
        )
        if not share:
            raise HTTPException(status_code=404, detail="Lesson not found.")
        share_hash = f"#share={share['id']}"
        share["share_url"] = f"{cfg.app_origin.rstrip('/')}/{share_hash}"
        return {"share": share}

    @app.get("/api/shares/inbox")
    def api_shares_inbox(
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        items = db.list_shared_inbox(str(user.get("email") or ""))
        return {"shares": items}

    @app.post("/api/shares/{share_id}/open")
    def api_open_share(
        share_id: str,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        result, copy_jobs = db.clone_shared_lesson_for_user(share_id, user)
        if not result:
            raise HTTPException(status_code=404, detail="Shared topic not found or no longer available.")
        for owner_uid, src_lid, dst_uid, dst_lid in copy_jobs:
            _copy_lesson_assets(owner_uid, src_lid, dst_uid, dst_lid)
        bundle = db.get_lesson_bundle(user["id"], result["lesson_id"])
        if not bundle:
            raise HTTPException(status_code=404, detail="Could not load shared topic.")
        return {
            "lesson": _enrich_lesson_response(user["id"], bundle),
            "reused": result["reused"],
            "is_owner": result["is_owner"],
            "target_artifact_slug": result["target_artifact_slug"],
            "target_section_id": result["target_section_id"],
            "shared_by_name": result["shared_by_name"],
            "shared_note": result["shared_note"],
        }

    @app.post("/api/shares/{share_id}/dismiss")
    def api_dismiss_share(
        share_id: str,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, bool]:
        db.dismiss_shared_inbox_item(share_id, str(user.get("email") or ""))
        return {"ok": True}

    @app.delete("/api/lessons/{lesson_id}/shares/{share_id}")
    def api_revoke_lesson_share(
        lesson_id: str,
        share_id: str,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, bool]:
        if not db.revoke_lesson_share(user["id"], lesson_id, share_id):
            raise HTTPException(status_code=404, detail="Share not found.")
        return {"ok": True}

    @app.post("/api/lessons/{lesson_id}/deepen")
    async def api_deepen_lesson(
        lesson_id: str,
        body: LessonDeepenRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        _check_usage_caps(user)
        bundle = db.get_lesson_bundle(user["id"], lesson_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Lesson not found.")
        prefs = db.get_preferences(user["id"])
        use_fast = prefs["fast_mode"] if body.fast_mode is None else bool(body.fast_mode)
        use_admin_sub = user.get("role") == "admin" and cfg.admin_auth_mode != "api_key"
        extra, usage, model_used, auth_mode = await asyncio.to_thread(
            deepen_lesson,
            cfg,
            lesson_bundle=bundle,
            fast_mode=use_fast,
            use_admin_subscription=use_admin_sub,
            user_id=user["id"],
        )
        if usage.get("total_tokens"):
            db.record_usage(
                user["id"],
                workflow="lesson_deepen",
                model=model_used,
                usage=usage,
                auth_mode=auth_mode,
            )
        updated = db.append_deep_sections(
            user["id"],
            lesson_id,
            new_sections=extra["sections"],
            extra_takeaways=extra.get("extra_takeaways"),
            extra_threads=extra.get("extra_threads"),
            model_used=model_used,
        )
        assert updated is not None
        return {"lesson": _enrich_lesson_response(user["id"], updated)}

    @app.post("/api/lessons/{lesson_id}/sections/{section_id}/expand")
    async def api_expand_section(
        lesson_id: str,
        section_id: str,
        body: SectionExpandRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        _check_usage_caps(user)
        bundle = db.get_lesson_bundle(user["id"], lesson_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Lesson not found.")
        section = next((s for s in bundle["sections"] if s["id"] == section_id), None)
        if not section:
            raise HTTPException(status_code=404, detail="Section not found.")
        if section.get("expansions"):
            return {"expansion": section["expansions"][0], "reused": True}
        prefs = db.get_preferences(user["id"])
        use_fast = prefs["fast_mode"] if body.fast_mode is None else bool(body.fast_mode)
        expanded, usage, model_used = await asyncio.to_thread(
            expand_section,
            cfg,
            lesson_bundle=bundle,
            section=section,
            focus=body.focus,
            fast_mode=use_fast,
        )
        if usage.get("total_tokens"):
            db.record_usage(user["id"], workflow="section_expand", model=model_used, usage=usage)
        record = db.add_section_expansion(
            user["id"],
            lesson_id,
            section_id,
            prompt_focus=body.focus,
            title=expanded["title"],
            body_md=expanded["body_md"],
            threads=expanded["threads"],
            model_used=model_used,
        )
        return {"expansion": record, "reused": False}

    def _unlink_media_file(user_id: str, lesson_id: str, filename: str) -> None:
        if not filename:
            return
        media_dir = (cfg.users_dir / user_id / "lessons" / lesson_id / "media").resolve()
        target = (media_dir / filename).resolve()
        try:
            target.relative_to(media_dir)
        except ValueError:
            return
        if target.is_file():
            try:
                target.unlink()
            except OSError:
                pass

    def _generate_lesson_media_sync(
        user: dict[str, Any],
        lesson_id: str,
        *,
        section_id: str = "",
        prompt_hint: str = "",
        style: str = "diagram",
        replace_media_id: str = "",
    ) -> tuple[dict[str, Any], str, list[dict[str, Any]]]:
        _check_usage_caps(user)
        bundle = db.get_lesson_bundle(user["id"], lesson_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Lesson not found.")

        clean_replace_id = (replace_media_id or "").strip()
        old_media: dict[str, Any] | None = None
        if clean_replace_id:
            old_media = db.get_lesson_media_item(user["id"], lesson_id, clean_replace_id)
            if not old_media:
                raise HTTPException(status_code=404, detail="Illustration to replace not found.")

        clean_section_id = (section_id or "").strip()
        section = (
            next((s for s in bundle["sections"] if s["id"] == clean_section_id), None)
            if clean_section_id
            else None
        )
        if clean_section_id and not section:
            clean_section_id = ""

        clean_style = (style or "diagram").strip().lower()
        if clean_style not in {"diagram", "drawing", "painting", "photorealistic"}:
            clean_style = "diagram"

        img_bytes, mime_type, caption, usage, model_used = generate_static_illustration(
            cfg,
            lesson_bundle=bundle,
            section=section,
            prompt_hint=prompt_hint,
            style=clean_style,
        )
        if usage.get("total_tokens"):
            db.record_usage(user["id"], workflow="image_generate", model=model_used, usage=usage)
        if not img_bytes:
            raise HTTPException(
                status_code=503,
                detail="Image generation is currently unavailable (check GEMINI_API_KEY / LEARN_IMAGE_MODEL).",
            )
        ext = ".jpg" if "jpeg" in mime_type else (".webp" if "webp" in mime_type else ".png")
        filename = f"gen_{uuid.uuid4().hex[:10]}{ext}"
        media_dir = cfg.lesson_dir(user["id"], lesson_id) / "media"
        (media_dir / filename).write_bytes(img_bytes)
        media = db.add_lesson_media(
            user["id"],
            lesson_id,
            section_id=clean_section_id,
            source="gemini_image",
            title=(section["heading"] if section else bundle["title"]),
            caption=caption,
            attribution="Generated illustration",
            source_url="",
            filename=filename,
            mime_type=mime_type,
            created_at=old_media["created_at"] if old_media else None,
        )
        replaced_id = ""
        if old_media:
            deleted = db.delete_lesson_media(user["id"], lesson_id, old_media["id"])
            if deleted:
                replaced_id = deleted["id"]
                _unlink_media_file(user["id"], lesson_id, deleted.get("filename", ""))
        all_media = db.list_lesson_media(user["id"], lesson_id)
        return media, replaced_id, all_media

    async def _generate_lesson_media(
        user: dict[str, Any],
        lesson_id: str,
        *,
        section_id: str = "",
        prompt_hint: str = "",
        style: str = "diagram",
        replace_media_id: str = "",
    ) -> tuple[dict[str, Any], str, list[dict[str, Any]]]:
        return await asyncio.to_thread(
            _generate_lesson_media_sync,
            user,
            lesson_id,
            section_id=section_id,
            prompt_hint=prompt_hint,
            style=style,
            replace_media_id=replace_media_id,
        )

    @app.post("/api/lessons/{lesson_id}/media/generate")
    async def api_generate_media(
        lesson_id: str,
        body: MediaGenerateRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        media, replaced_id, all_media = await _generate_lesson_media(
            user,
            lesson_id,
            section_id=body.section_id,
            prompt_hint=body.prompt_hint,
            style=body.style,
            replace_media_id=body.replace_media_id,
        )
        return {
            "media": media,
            "replaced_media_id": replaced_id,
            "all_media": all_media,
        }

    @app.delete("/api/lessons/{lesson_id}/media/{media_id}")
    def api_delete_media(
        lesson_id: str,
        media_id: str,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        deleted = db.delete_lesson_media(user["id"], lesson_id, media_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Media not found.")
        _unlink_media_file(user["id"], lesson_id, deleted.get("filename", ""))
        all_media = db.list_lesson_media(user["id"], lesson_id)
        return {
            "ok": True,
            "removed_media_id": media_id,
            "all_media": all_media,
        }

    @app.get("/api/lessons/{lesson_id}/media/{media_id}")
    def api_serve_media(
        lesson_id: str,
        media_id: str,
        user: dict[str, Any] = Depends(require_user),
    ) -> Response:
        item = db.get_lesson_media_item(user["id"], lesson_id, media_id)
        if not item:
            raise HTTPException(status_code=404, detail="Media not found.")
        media_dir = (cfg.users_dir / user["id"] / "lessons" / lesson_id / "media").resolve()
        target = (media_dir / item["filename"]).resolve()
        try:
            target.relative_to(media_dir)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Invalid media path.") from exc
        if not target.is_file():
            raise HTTPException(status_code=404, detail="Media file missing.")
        resp = FileResponse(target, media_type=item["mime_type"])
        resp.headers["Cache-Control"] = "private, max-age=86400"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    @app.get("/api/lessons/{lesson_id}/artifacts")
    def api_list_artifacts(
        lesson_id: str,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        if not db.get_lesson_row(user["id"], lesson_id):
            raise HTTPException(status_code=404, detail="Lesson not found.")
        lesson_dir = cfg.lesson_dir(user["id"], lesson_id)
        return {
            "artifacts": list_lesson_artifacts(lesson_dir),
            "artifact_token": signer.sign_artifact_scope(user["id"], lesson_id),
            "artifact_origin": cfg.artifact_origin,
        }

    @app.delete("/api/lessons/{lesson_id}/artifacts/{slug}")
    def api_delete_artifact(
        lesson_id: str,
        slug: str,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        if not SLUG_RE.match(slug):
            raise HTTPException(status_code=400, detail="Invalid artifact slug.")
        if not db.get_lesson_row(user["id"], lesson_id):
            raise HTTPException(status_code=404, detail="Lesson not found.")
        lesson_dir = cfg.lesson_dir(user["id"], lesson_id)
        target = (lesson_dir / "artifacts" / slug).resolve()
        root = (lesson_dir / "artifacts").resolve()
        try:
            target.relative_to(root)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Invalid artifact path.") from exc
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
        return {"ok": True, "artifacts": list_lesson_artifacts(lesson_dir)}

    # ── End-of-Lesson Quick Quiz ────────────────────────────────────────────

    @app.post("/api/lessons/{lesson_id}/quiz")
    async def api_create_quiz(
        lesson_id: str,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        _check_usage_caps(user)
        bundle = db.get_lesson_bundle(user["id"], lesson_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Lesson not found.")
        questions, usage, model_used = await asyncio.to_thread(
            generate_quiz,
            cfg,
            lesson_bundle=bundle,
        )
        if usage.get("total_tokens"):
            db.record_usage(user["id"], workflow="quiz_generate", model=model_used, usage=usage)
        quiz = db.create_quiz(user["id"], lesson_id, questions=questions, model_used=model_used)
        return {"quiz": quiz}

    @app.post("/api/quizzes/{quiz_id}/submit")
    async def api_submit_quiz(
        quiz_id: str,
        body: QuizSubmitRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        quiz = db.get_quiz(user["id"], quiz_id)
        if not quiz:
            raise HTTPException(status_code=404, detail="Quiz not found.")
        lesson = db.get_lesson_row(user["id"], quiz["lesson_id"])
        lesson_title = str(lesson["title"]) if lesson else "Lesson"

        graded: dict[str, Any] = {}
        score = 0
        total = 0

        for q in quiz["questions"]:
            qid = str(q["id"])
            raw_ans = body.answers.get(qid)
            if q["type"] == "mc":
                total += 1
                chosen = int(raw_ans) if isinstance(raw_ans, (int, float)) or (isinstance(raw_ans, str) and raw_ans.isdigit()) else -1
                is_right = chosen == int(q["correct_index"])
                if is_right:
                    score += 1
                graded[qid] = {
                    "type": "mc",
                    "chosen_index": chosen,
                    "correct_index": int(q["correct_index"]),
                    "correct": is_right,
                    "explanation": q["explanation"],
                }
            else:
                text_ans = str(raw_ans or "").strip()
                if not text_ans:
                    graded[qid] = {
                        "type": "short",
                        "answer": "",
                        "skipped": True,
                        "verdict": "skipped",
                        "feedback": "Skipped — here is the key takeaway if you want to save it as a card.",
                        "ideal_takeaway": q["explanation"],
                    }
                else:
                    total += 1
                    res, usage, model_used = await asyncio.to_thread(
                        grade_short_answer,
                        cfg,
                        lesson_title=lesson_title,
                        question=q["prompt"],
                        reference_answer=q["explanation"],
                        user_answer=text_ans,
                    )
                    if usage.get("total_tokens"):
                        db.record_usage(user["id"], workflow="quiz_grade", model=model_used, usage=usage)
                    if res["verdict"] == "strong":
                        score += 1
                    graded[qid] = {
                        "type": "short",
                        "answer": text_ans,
                        "skipped": False,
                        "verdict": res["verdict"],
                        "feedback": res["feedback"],
                        "ideal_takeaway": res["ideal_takeaway"],
                    }

        updated = db.save_quiz_result(
            user["id"],
            quiz_id,
            answers=graded,
            score=score,
            total=max(1, total),
            complete=True,
        )
        return {"quiz": updated}

    # ── Flashcards & FSRS Review ────────────────────────────────────────────

    @app.post("/api/lessons/{lesson_id}/cards/generate")
    async def api_generate_lesson_cards(
        lesson_id: str,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        _check_usage_caps(user)
        bundle = db.get_lesson_bundle(user["id"], lesson_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Lesson not found.")
        drafts, usage, model_used = await asyncio.to_thread(
            generate_lesson_cards,
            cfg,
            lesson_bundle=bundle,
        )
        if usage.get("total_tokens"):
            db.record_usage(user["id"], workflow="cards_generate", model=model_used, usage=usage)
        return {"cards": drafts}

    @app.post("/api/cards/draft")
    async def api_draft_card(
        request: Request,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        _check_usage_caps(user)
        content_type = (request.headers.get("content-type") or "").lower()

        if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
            text, lesson_id, media_bytes, mime_type, filename = await _parse_card_draft_form(
                request, content_type
            )
            lesson_title = ""
            domain_name = ""
            if lesson_id:
                row = db.get_lesson_row(user["id"], lesson_id)
                if row:
                    lesson_title = str(row["title"])
                    domain_name = str(row["domain_name"])

            if not text and not media_bytes:
                raise HTTPException(
                    status_code=400,
                    detail="Provide text, a URL, or an image/PDF to extract a flashcard.",
                )

            try:
                draft, model_used = await asyncio.to_thread(
                    extract_flashcard_draft,
                    cfg,
                    text=text,
                    media_bytes=media_bytes,
                    mime_type=mime_type,
                    filename=filename,
                    lesson_title=lesson_title,
                    domain_name=domain_name,
                )
            except ExtractionError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            return {"draft": draft, "model_used": model_used}

        try:
            raw_json = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid JSON request body.") from exc
        try:
            body = CardDraftRequest.model_validate(raw_json)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc

        lesson_title = "Topic"
        domain_name = "General"
        if body.lesson_id:
            row = db.get_lesson_row(user["id"], body.lesson_id)
            if row:
                lesson_title = str(row["title"])
                domain_name = str(row["domain_name"])
        draft, usage, model_used = await asyncio.to_thread(
            draft_flashcard,
            cfg,
            lesson_title=lesson_title,
            domain_name=domain_name,
            source_heading=body.source_heading,
            source_text=body.source_text,
        )
        if usage.get("total_tokens"):
            db.record_usage(user["id"], workflow="card_draft", model=model_used, usage=usage)
        return {"draft": draft, "model_used": model_used}

    @app.get("/api/cards")
    def api_list_cards(
        domain_key: str = "",
        lesson_id: str = "",
        q: str = "",
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        return {
            "cards": db.list_cards(
                user["id"],
                domain_key=domain_key,
                lesson_id=lesson_id,
                query=q,
                include_suspended=True,
            )
        }

    @app.post("/api/cards")
    def api_create_card(
        body: CardCreateRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        clean_svg = sanitize_svg(body.svg_markup) if body.svg_markup else ""
        card = db.create_card(
            user["id"],
            front=body.front,
            back=body.back,
            hint=body.hint,
            lesson_id=body.lesson_id,
            section_id=body.section_id,
            domain_key=body.domain_key,
            domain_name=body.domain_name,
            lesson_title=body.lesson_title,
            media_id=body.media_id,
            svg_markup=clean_svg,
        )
        return {"card": card}

    @app.patch("/api/cards/{card_id}")
    def api_patch_card(
        card_id: str,
        body: CardPatchRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        card = db.update_card(
            user["id"],
            card_id,
            front=body.front,
            back=body.back,
            hint=body.hint,
            suspended=body.suspended,
        )
        if not card:
            raise HTTPException(status_code=404, detail="Card not found.")
        return {"card": card}

    @app.delete("/api/cards/{card_id}")
    def api_delete_card(
        card_id: str,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, bool]:
        if not db.delete_card(user["id"], card_id):
            raise HTTPException(status_code=404, detail="Card not found.")
        return {"ok": True}

    @app.get("/api/review/queue")
    def api_review_queue(
        domain_key: str = "",
        limit: int = Query(default=30, ge=1, le=100),
        include_upcoming: bool = False,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        return db.get_due_queue(
            user["id"],
            domain_key=domain_key,
            limit=limit,
            include_upcoming=include_upcoming,
        )

    @app.post("/api/review/grade")
    def api_review_grade(
        body: ReviewGradeRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        res = db.record_card_review(
            user["id"],
            body.card_id,
            grade=body.grade,
            elapsed_ms=body.elapsed_ms,
            client_review_id=body.client_review_id,
            reviewed_at=body.reviewed_at,
        )
        if not res:
            raise HTTPException(status_code=404, detail="Card not found.")
        return res

    # ── Atlas, Book & YouTube Recommendations, and Shelf ────────────────────

    @app.get("/api/atlas")
    def api_atlas(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        return db.get_atlas_payload(user["id"])

    @app.post("/api/recommendations")
    async def api_generate_recommendations(
        body: RecommendationsRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        _check_usage_caps(user)
        scope_type = body.scope_type
        scope_key = body.scope_key.strip()
        scope_label = "Recent Explorations"
        domain_key = "general"
        domain_name = "General"
        ctx_lines: list[str] = []

        if scope_type == "lesson":
            bundle = db.get_lesson_bundle(user["id"], scope_key)
            if not bundle:
                raise HTTPException(status_code=404, detail="Lesson not found.")
            scope_label = bundle["title"]
            domain_key = bundle["domain_key"]
            domain_name = bundle["domain_name"]
            ctx_lines.append(f"Lesson: {bundle['title']} — {bundle['subtitle']}")
            ctx_lines.append(f"Hook: {bundle['hook']}")
            for sec in bundle["sections"]:
                ctx_lines.append(f"- {sec['heading']}: {sec['body_md'][:240]}")
                for exp in sec["expansions"]:
                    ctx_lines.append(f"  * Deep-dive ({exp['title']}): {exp['body_md'][:180]}")
        elif scope_type == "domain":
            lessons = db.list_lessons(user["id"], domain_key=scope_key, limit=20)
            domain_key = scope_key or "general"
            domain_name = lessons[0]["domain_name"] if lessons else domain_key.replace("_", " ").title()
            scope_label = domain_name
            ctx_lines.append(f"Topics explored in {domain_name}:")
            for lsn in lessons:
                ctx_lines.append(f"- {lsn['title']}: {lsn['subtitle'] or lsn['hook'][:140]}")
        elif scope_type == "trail":
            all_lsns = db.list_lessons(user["id"], limit=300)
            trail = [item for item in all_lsns if item["root_lesson_id"] == scope_key or item["id"] == scope_key]
            if not trail:
                raise HTTPException(status_code=404, detail="Trail not found.")
            trail.sort(key=lambda item: (item["depth_level"], item["created_at"]))
            root_item = trail[0]
            scope_label = f"{root_item['title']} trail ({len(trail)} topics)"
            domain_key = root_item["domain_key"]
            domain_name = root_item["domain_name"]
            ctx_lines.append("Rabbit-hole trail explored:")
            for item in trail:
                ctx_lines.append(f"- {'  ' * item['depth_level']}{item['title']} ({item['domain_name']}): {item['subtitle']}")
        else:
            scope_key = "recent"
            recent = db.list_lessons(user["id"], limit=12)
            scope_label = "Recent Explorations"
            domain_key = "multi"
            domain_name = "Cross-Domain"
            ctx_lines.append("Most recent curiosity explorations across domains:")
            for item in recent:
                ctx_lines.append(f"- {item['title']} ({item['domain_name']}): {item['subtitle'] or item['hook'][:120]}")

        recs, usage, model_used = await asyncio.to_thread(
            generate_recommendations,
            cfg,
            scope_label=scope_label,
            context_summary="\n".join(ctx_lines) or scope_label,
            domain_key=domain_key,
            domain_name=domain_name,
        )
        if usage.get("total_tokens"):
            db.record_usage(user["id"], workflow="recommendations", model=model_used, usage=usage)

        batch = db.save_recommendation_batch(
            user["id"],
            scope_type=scope_type,
            scope_key=scope_key,
            scope_label=scope_label,
            books=recs["books"],
            videos=recs["videos"],
            model_used=model_used,
        )
        return {"recommendations": batch}

    @app.get("/api/shelf")
    def api_list_shelf(
        kind: str = "",
        status: str = "",
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        return {"items": db.list_shelf_items(user["id"], kind=kind, status=status)}

    @app.post("/api/shelf")
    def api_add_shelf(
        body: ShelfCreateRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        item = db.add_shelf_item(
            user["id"],
            kind=body.kind,
            title=body.title,
            creator=body.creator,
            why=body.why,
            url=body.url,
            thumbnail_url=body.thumbnail_url,
            meta=body.meta,
            domain_key=body.domain_key,
            domain_name=body.domain_name,
            lesson_id=body.lesson_id,
            lesson_title=body.lesson_title,
            note=body.note,
        )
        return {"item": item}

    @app.patch("/api/shelf/{item_id}")
    def api_patch_shelf(
        item_id: str,
        body: ShelfPatchRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        item = db.update_shelf_item(user["id"], item_id, status=body.status, note=body.note)
        if not item:
            raise HTTPException(status_code=404, detail="Shelf item not found.")
        return {"item": item}

    @app.delete("/api/shelf/{item_id}")
    def api_delete_shelf(
        item_id: str,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, bool]:
        if not db.delete_shelf_item(user["id"], item_id):
            raise HTTPException(status_code=404, detail="Shelf item not found.")
        return {"ok": True}

    # ── AI Guide Drawer & Proposals ─────────────────────────────────────────

    @app.get("/api/advisor/threads")
    def api_list_threads(
        lesson_id: str | None = None,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        return {"threads": db.list_advisor_threads(user["id"], lesson_id=lesson_id)}

    @app.post("/api/advisor/threads")
    def api_create_thread(
        body: AdvisorThreadCreateRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        thread = db.create_advisor_thread(
            user["id"],
            lesson_id=body.lesson_id,
            title=body.title,
        )
        return {"thread": thread}

    @app.get("/api/advisor/threads/{thread_id}")
    def api_get_thread(
        thread_id: str,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        thread = db.get_advisor_thread(user["id"], thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {"thread": thread}

    @app.delete("/api/advisor/threads/{thread_id}")
    def api_delete_thread(
        thread_id: str,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, bool]:
        if not db.delete_advisor_thread(user["id"], thread_id):
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {"ok": True}

    @app.post("/api/advisor/threads/{thread_id}/cancel")
    async def api_cancel_thread(
        thread_id: str,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, bool]:
        if not db.get_advisor_thread(user["id"], thread_id):
            raise HTTPException(status_code=404, detail="Thread not found.")
        cancelled = await runner.cancel(thread_id)
        return {"cancelled": cancelled}

    @app.post("/api/advisor/threads/{thread_id}/chat")
    async def api_advisor_chat(
        thread_id: str,
        body: AdvisorChatRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> StreamingResponse:
        _check_usage_caps(user)
        thread = db.get_advisor_thread(user["id"], thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail="Thread not found.")
        if runner.is_running(thread_id):
            raise HTTPException(status_code=409, detail="A guide turn is already running on this thread.")

        active_lesson_id = body.lesson_id or thread.get("lesson_id")
        lesson_bundle = (
            db.get_lesson_bundle(user["id"], active_lesson_id)
            if active_lesson_id
            else None
        )
        workspace_dir = (
            cfg.lesson_dir(user["id"], active_lesson_id)
            if active_lesson_id and lesson_bundle
            else cfg.user_workspace_dir(user["id"])
        )
        atlas_snap = None if lesson_bundle else db.get_atlas_payload(user["id"])["stats"]
        write_workspace_context(
            workspace_dir,
            data_dir=cfg.data_dir,
            lesson_bundle=lesson_bundle,
            atlas_summary=atlas_snap,
        )

        db.add_advisor_message(user["id"], thread_id, role="user", content=body.message.strip())

        role = user["role"]
        req_model = (body.model or "auto").strip()
        if req_model == "auto":
            resolved_model = "gemini-helium-medium"
        else:
            resolved_model = req_model
        effort = "medium"

        prompt_parts = [body.message.strip()]
        if body.artifact_context:
            prompt_parts.append(f"\n[Current interactive artifact state: {body.artifact_context.strip()}]")
        if body.build_artifact and lesson_bundle:
            prompt_parts.append(
                "\nPlease create a clean, phone-and-desktop-responsive interactive HTML artifact at "
                "`artifacts/<slug>/index.html` and `artifacts/<slug>/meta.json` that makes this topic click visually."
            )
        full_prompt = "\n".join(prompt_parts)
        prior_msgs = list(thread.get("messages") or [])

        def _build_recovery_prompt() -> str:
            transcript = format_recovery_transcript(prior_msgs)
            return f"{transcript}\n\n{full_prompt}" if transcript else full_prompt

        async def _sse() -> AsyncIterator[str]:
            try:
                stream_kwargs: dict[str, Any] = {
                    "user_id": user["id"],
                    "user_role": role,
                    "scope_id": thread_id,
                    "workspace_dir": workspace_dir,
                    "prompt": full_prompt,
                    "conversation_id": str(thread.get("conversation_id") or ""),
                    "model": resolved_model,
                    "effort": effort,
                    "active_tab": body.active_tab or ("explore" if lesson_bundle else ""),
                }
                if isinstance(runner, ToolboxAgentRunner):
                    stream_kwargs["fallback_prompt"] = _build_recovery_prompt
                async for ev in runner.stream_turn(**stream_kwargs):
                    if ev.get("type") == "done":
                        clean_text = str(ev.get("clean_text") or ev.get("content") or "")
                        proposals_list = list(ev.get("proposals") or [])
                        final_model = str(ev.get("model") or resolved_model)
                        saved_msg = db.add_advisor_message(
                            user["id"],
                            thread_id,
                            role="assistant",
                            content=clean_text,
                            proposals=proposals_list,
                            steps=list(ev.get("steps") or []),
                            model=final_model,
                        )
                        db.update_advisor_thread(
                            user["id"],
                            thread_id,
                            conversation_id=str(ev.get("conversation_id") or ""),
                            model=final_model,
                        )
                        if ev.get("usage"):
                            db.record_usage(
                                user["id"],
                                workflow="advisor_artifact" if body.build_artifact else "advisor_chat",
                                model=final_model,
                                usage=ev["usage"],
                                auth_mode=str(
                                    ev.get("auth_mode")
                                    or (
                                        "subscription"
                                        if (role == "admin" and cfg.admin_auth_mode != "api_key")
                                        else "api_key"
                                    )
                                ),
                            )
                        done_ev = {**ev, "message": saved_msg}
                        if active_lesson_id and lesson_bundle:
                            arts = list_lesson_artifacts(workspace_dir)
                            done_ev["artifacts"] = arts
                            done_ev["artifact_token"] = signer.sign_artifact_scope(user["id"], active_lesson_id)
                            done_ev["artifact_origin"] = cfg.artifact_origin
                        yield format_sse_event(done_ev)
                    else:
                        yield format_sse_event(ev)
            except Exception as exc:
                logger.exception("Advisor stream failed")
                yield format_sse_event({"type": "error", "error": str(exc), "message": str(exc)})

        return StreamingResponse(
            _sse(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def _remember_proposal(user_id: str, proposal: dict[str, Any]) -> None:
        pid = str(proposal.get("id") or "")
        if not pid:
            return
        db.replace_advisor_proposal(user_id, pid, proposal)
        applied_proposals_cache[(user_id, pid)] = dict(proposal)
        if len(applied_proposals_cache) > 400:
            oldest_key = next(iter(applied_proposals_cache))
            applied_proposals_cache.pop(oldest_key, None)

    def _load_proposal_for_user(user_id: str, proposal_id: str) -> dict[str, Any] | None:
        pid = (proposal_id or "").strip()
        if not pid:
            return None
        found = db.find_advisor_proposal(user_id, pid)
        if found is not None:
            return found[1]
        cached = applied_proposals_cache.get((user_id, pid))
        return dict(cached) if cached is not None else None

    def _make_proposal_ctx(user: dict[str, Any], lesson_id: str | None = None) -> LearnProposalContext:
        return LearnProposalContext(
            user=user,
            db=db,
            cfg=cfg,
            lesson_id=lesson_id,
            generate_media_sync=_generate_lesson_media_sync,
            create_lesson_sync=_create_lesson_sync,
            unlink_media_file=_unlink_media_file,
            delete_lesson_workspace=_delete_lesson_workspace,
        )

    @app.post("/api/proposals/apply")
    @app.post("/api/advisor/proposals/apply")
    async def api_apply_proposal(
        body: ProposalApplyRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        lookup_id = (body.proposal_id or body.id or "").strip()
        stored = _load_proposal_for_user(user["id"], lookup_id) if lookup_id else None
        if stored is not None:
            envelope = stored
        else:
            raw: dict[str, Any] = {
                "action": body.action.strip(),
                "payload": body.payload or {},
            }
            if lookup_id:
                raw["id"] = lookup_id
            if body.title.strip():
                raw["title"] = body.title.strip()
            if body.summary.strip():
                raw["summary"] = body.summary.strip()
            try:
                envelope = normalize_proposal(raw)
            except ProposalError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        ctx = _make_proposal_ctx(user, lesson_id=body.lesson_id)
        try:
            res = await asyncio.to_thread(
                proposal_registry.apply_one,
                envelope,
                context=ctx,
                raise_on_error=True,
            )
        except ProposalError as exc:
            status = ctx.last_http_status or exc.status_code
            raise HTTPException(status_code=status, detail=str(exc)) from exc

        applied_prop = res["proposal"]
        _remember_proposal(user["id"], applied_prop)
        extra_data = dict(res.get("data") or {})
        return {
            "ok": True,
            "action": applied_prop["action"],
            "proposal": applied_prop,
            "summary": res.get("summary", ""),
            "undoable": bool(res.get("undoable")),
            "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
            "refresh_hints": list(res.get("refresh_hints") or []),
            **extra_data,
        }

    @app.post("/api/advisor/proposals/batch-apply")
    async def api_batch_apply_proposals(
        body: BatchApplyProposalsRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        targets: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for pid in body.proposal_ids:
            clean_pid = str(pid or "").strip()
            if not clean_pid or clean_pid in seen_ids:
                continue
            found = _load_proposal_for_user(user["id"], clean_pid)
            if found is not None:
                targets.append(found)
                seen_ids.add(clean_pid)
        for raw_prop in body.proposals:
            if not isinstance(raw_prop, dict):
                continue
            pid = str(raw_prop.get("id") or "").strip()
            if pid and pid in seen_ids:
                continue
            stored = _load_proposal_for_user(user["id"], pid) if pid else None
            targets.append(stored if stored is not None else raw_prop)
            if pid:
                seen_ids.add(pid)

        if not targets:
            raise HTTPException(status_code=400, detail="No proposals provided to apply.")

        ctx = _make_proposal_ctx(user, lesson_id=body.lesson_id)
        batch_res = await asyncio.to_thread(proposal_registry.apply_batch, targets, context=ctx)
        for prop in batch_res.get("applied") or []:
            _remember_proposal(user["id"], prop)
        for prop in batch_res.get("failed") or []:
            if isinstance(prop, dict) and prop.get("id"):
                _remember_proposal(user["id"], prop)
        return batch_res

    @app.post("/api/advisor/proposals/dismiss")
    def api_dismiss_proposals(
        body: DismissProposalsRequest,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        ids = [str(pid).strip() for pid in body.proposal_ids if str(pid).strip()]
        if body.proposal_id.strip():
            ids.insert(0, body.proposal_id.strip())
        ids = list(dict.fromkeys(ids))
        if not ids:
            raise HTTPException(status_code=400, detail="No proposal_id provided to dismiss.")

        dismissed: list[dict[str, Any]] = []
        for pid in ids:
            stored = _load_proposal_for_user(user["id"], pid)
            if stored is None or stored.get("status") != "pending":
                continue
            res = proposal_registry.dismiss_one(stored, reason=body.reason)
            updated = res["proposal"]
            _remember_proposal(user["id"], updated)
            dismissed.append(updated)
        return {"ok": True, "dismissed": dismissed, "count": len(dismissed)}

    @app.post("/api/advisor/proposals/{proposal_id}/undo")
    async def api_undo_proposal(
        proposal_id: str,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        stored = _load_proposal_for_user(user["id"], proposal_id)
        if stored is None:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        ctx = _make_proposal_ctx(user)
        try:
            res = await asyncio.to_thread(proposal_registry.undo_applied, stored, context=ctx)
        except ProposalUndoExpiredError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        updated = res["proposal"]
        _remember_proposal(user["id"], updated)
        return {
            "ok": True,
            "proposal": updated,
            "summary": res.get("summary", ""),
            "refresh_hints": list(res.get("refresh_hints") or []),
            "data": dict(res.get("data") or {}),
        }

    # ── Usage & Export ──────────────────────────────────────────────────────

    @app.get("/api/usage")
    def api_usage(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        out: dict[str, Any] = {"me": db.get_monthly_usage(user["id"])}
        if user["role"] == "admin":
            out["app"] = db.get_monthly_usage(None)
        return out

    @app.get("/api/export")
    def api_export(user: dict[str, Any] = Depends(require_user)) -> JSONResponse:
        data = db.export_user_data(user["id"])
        return JSONResponse(
            content=data,
            headers={"Content-Disposition": 'attachment; filename="learn-export.json"'},
        )

    return app
