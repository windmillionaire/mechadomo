"""FastAPI entrypoint for Picks (backed by toolbox_core shared UI chassis & agent kernel)."""

from __future__ import annotations

import asyncio
import json
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from email.parser import BytesParser
from email.policy import default as email_default_policy
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field
from toolbox_core.agent_runner import (
    ToolboxAgentRunner,
    format_recovery_transcript,
    format_sse_event,
)
from toolbox_core.auth import (
    AuthError,
    TokenSigner,
    healthz_response,
    install_origin_csrf_middleware,
    is_dev_bypass_allowed,
    verify_google_id_token,
)
from toolbox_core.bootstrap import build_bootstrap_payload, register_bootstrap_routes
from toolbox_core.config import touch_activity
from toolbox_core.gemini_extract import ExtractionError
from toolbox_core.proposals import (
    ProposalError,
    ProposalUndoExpiredError,
    normalize_proposal,
)
from toolbox_core.runtime import detect_git_release, init_sentry
from toolbox_core.ui import (
    _get_dir_version_hash,
    get_ui_version_hash,
    mount_app_static,
    mount_toolbox_ui,
    sw_response,
    toolbox_ui_head_tags,
)

from app.agent_runner import PicksAgentRunner
from app.config import Settings, load_settings
from app.csv_io import export_csv_text, import_csv_text
from app.db import VALID_MEDIA, VALID_RATINGS, VALID_STATUSES, PicksDB, sanitize_http_url
from app.picks_ai import (
    deal_recommendations,
    explain_pick_deep_look,
    research_library_item_preview,
)
from app.prompts import write_workspace_context
from app.proposals import PicksProposalContext, build_proposal_registry
from app.sync_hooks import ExternalSyncManager

STATIC_DIR = Path(__file__).resolve().parent / "static"
_MAX_PROPOSAL_CACHE = 256


def get_app_static_hash() -> str:
    """Deterministic 12-char SHA-256 content hash over ``apps/picks/app/static/`` (zero manual ?v=N)."""
    return _get_dir_version_hash(STATIC_DIR)


def _parse_bool_flag(raw: Any, default: bool = True) -> bool:
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return default
    val = str(raw).strip().lower()
    if val in {"0", "false", "no", "off"}:
        return False
    if val in {"1", "true", "yes", "on"}:
        return True
    return default


async def _parse_media_research_request(
    request: Request,
) -> dict[str, Any]:
    """Parse JSON, form-urlencoded, or multipart research/quick-add payloads (stdlib fallback if no multipart)."""
    content_type = (request.headers.get("content-type") or "").lower()
    medium = ""
    title = ""
    query = ""
    text = ""
    status = "want"
    rating = ""
    verify_external = True
    media_bytes: bytes | None = None
    mime_type = ""
    filename = ""

    if "application/json" in content_type or not content_type:
        try:
            body = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON request body.") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Request body must be a JSON object.")
        medium = str(body.get("medium") or "")
        title = str(body.get("title") or "")
        query = str(body.get("query") or "")
        text = str(body.get("text") or "")
        status = str(body.get("status") or "want")
        rating = str(body.get("rating") or "")
        verify_external = _parse_bool_flag(body.get("verify_external"), default=True)
    elif "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        try:
            form = await request.form()
            medium = str(form.get("medium") or "")
            title = str(form.get("title") or "")
            query = str(form.get("query") or "")
            text = str(form.get("text") or "")
            status = str(form.get("status") or "want")
            rating = str(form.get("rating") or "")
            verify_external = _parse_bool_flag(form.get("verify_external"), default=True)
            upload = form.get("file") or form.get("image") or form.get("media")
            if upload is not None and hasattr(upload, "read"):
                raw_filename = str(getattr(upload, "filename", "") or "")
                raw_mime = str(getattr(upload, "content_type", "") or "")
                if raw_filename or raw_mime:
                    media_bytes = await upload.read()
                    mime_type = raw_mime
                    filename = raw_filename
        except (RuntimeError, AssertionError) as exc:
            if "python-multipart" not in str(exc):
                raise HTTPException(status_code=400, detail="Could not parse form payload.") from exc
            raw_body = await request.body()
            if "multipart/form-data" in content_type:
                raw_ct = request.headers.get("content-type") or ""
                header_bytes = f"Content-Type: {raw_ct}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1")
                msg = BytesParser(policy=email_default_policy).parsebytes(header_bytes + raw_body)
                if msg.is_multipart():
                    for part in msg.iter_parts():
                        disp_name = (part.get_param("name", header="content-disposition") or "").strip().lower()
                        part_filename = part.get_filename() or ""
                        payload = part.get_payload(decode=True) or b""
                        if part_filename or disp_name in {"file", "image", "media"}:
                            if media_bytes is None:
                                media_bytes = payload
                                mime_type = part.get_content_type() or ""
                                filename = part_filename
                        elif disp_name == "medium":
                            medium = payload.decode("utf-8", errors="replace")
                        elif disp_name == "title":
                            title = payload.decode("utf-8", errors="replace")
                        elif disp_name == "query":
                            query = payload.decode("utf-8", errors="replace")
                        elif disp_name == "text":
                            text = payload.decode("utf-8", errors="replace")
                        elif disp_name == "status":
                            status = payload.decode("utf-8", errors="replace")
                        elif disp_name == "rating":
                            rating = payload.decode("utf-8", errors="replace")
                        elif disp_name == "verify_external":
                            verify_external = _parse_bool_flag(
                                payload.decode("utf-8", errors="replace"), default=True
                            )
            else:
                parsed = parse_qs(raw_body.decode("utf-8", errors="replace"), keep_blank_values=True)
                medium = (parsed.get("medium") or [""])[0]
                title = (parsed.get("title") or [""])[0]
                query = (parsed.get("query") or [""])[0]
                text = (parsed.get("text") or [""])[0]
                status = (parsed.get("status") or ["want"])[0]
                rating = (parsed.get("rating") or [""])[0]
                if "verify_external" in parsed:
                    verify_external = _parse_bool_flag(parsed["verify_external"][0], default=True)
    else:
        raise HTTPException(
            status_code=415,
            detail="Unsupported Content-Type. Send application/json or multipart/form-data.",
        )

    combined_query = " ".join((query or title or text or "").split())[:2000]
    return {
        "medium": medium.strip().lower(),
        "query": combined_query,
        "status": status.strip().lower(),
        "rating": rating.strip(),
        "verify_external": verify_external,
        "media_bytes": media_bytes,
        "mime_type": mime_type,
        "filename": filename,
    }


class GoogleAuthPayload(BaseModel):
    credential: str


class UpsertLibraryPayload(BaseModel):
    medium: str
    title: str
    creator: str = ""
    translator: str = ""
    release_year: int | str | None = None
    genres: list[str] | str = Field(default_factory=list)
    subgenre: str = ""
    description: str = ""
    cover_url: str = ""
    trailer_url: str = ""
    runtime_or_pages: str = ""
    status: str = "want"
    rating: str = ""
    pass_reason: str = ""
    notes: str = ""
    source: str = "manual"
    item_id: str | None = None


class PatchLibraryPayload(BaseModel):
    title: str | None = None
    creator: str | None = None
    translator: str | None = None
    release_year: int | str | None = None
    genres: list[str] | str | None = None
    subgenre: str | None = None
    description: str | None = None
    cover_url: str | None = None
    trailer_url: str | None = None
    runtime_or_pages: str | None = None
    status: str | None = None
    rating: str | None = None
    pass_reason: str | None = None
    notes: str | None = None


class CsvImportPayload(BaseModel):
    medium: str
    csv_text: str


class ExploreStartPayload(BaseModel):
    medium: str = "book"
    genre: str = ""
    query: str = ""
    surprise: bool = False
    refiners: dict[str, Any] = Field(default_factory=dict)
    verify_external: bool = True


class ExploreRefinePayload(BaseModel):
    trail_id: str
    parent_step_id: str = ""
    label: str = ""
    steer_prompt: str = ""
    anchor_title: str = ""
    anchor_creator: str = ""
    reroll: bool = False
    refiners: dict[str, Any] = Field(default_factory=dict)
    verify_external: bool = True


class DeepLookPayload(BaseModel):
    medium: str
    title: str
    creator: str = ""
    release_year: int | None = None
    description: str = ""


class TasteNotesPayload(BaseModel):
    medium: str
    notes: str = ""


class PullSyncPayload(BaseModel):
    full: bool = False


class CreateThreadPayload(BaseModel):
    medium: str = "book"
    title: str = "Curator Chat"


class AdvisorChatPayload(BaseModel):
    message: str
    medium: str = "book"
    trail_id: str = ""
    active_tab: str = ""


class ApplyProposalPayload(BaseModel):
    proposal_id: str = ""
    id: str = ""
    title: str = ""
    action: str = ""
    summary: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


class BatchApplyProposalsPayload(BaseModel):
    proposal_ids: list[str] = Field(default_factory=list)
    proposals: list[dict[str, Any]] = Field(default_factory=list)


class DismissProposalsPayload(BaseModel):
    proposal_id: str = ""
    proposal_ids: list[str] = Field(default_factory=list)
    reason: str = ""


def create_app(
    *,
    settings: Settings | None = None,
    google_verifier: Callable[[str, str], dict[str, str]] | None = None,
    sync_debounce_seconds: float = 5.0,
    proposal_undo_window_seconds: float = 10.0,
    agent_runner: PicksAgentRunner | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    cfg.validate_runtime()
    db = PicksDB(cfg.db_path)
    sync_mgr = ExternalSyncManager(cfg.data_dir, db, debounce_seconds=sync_debounce_seconds)
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    runner = agent_runner or PicksAgentRunner(cfg, proposal_registry=proposal_registry)
    applied_proposals_cache: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()

    if cfg.sentry_backend_dsn:
        init_sentry(
            cfg.sentry_backend_dsn,
            environment=cfg.sentry_environment,
            release=detect_git_release(cfg.app_key, Path(__file__).resolve().parents[1]),
        )

    signer = TokenSigner(
        cfg.app_secret_key,
        cookie_name=f"{cfg.app_key}_session",
        salt=f"{cfg.app_key}-session-v1",
    )
    verifier = google_verifier or verify_google_id_token

    app = FastAPI(title=cfg.app_name, docs_url=None, redoc_url=None)
    mount_toolbox_ui(app)
    static_url = mount_app_static(app, STATIC_DIR, "/static")

    install_origin_csrf_middleware(
        app,
        get_allowed_origins=[cfg.origin],
        exempt_prefixes=("/healthz",),
    )

    def _capabilities_for_user(user: dict[str, Any]) -> dict[str, Any]:
        role = str(user.get("role") or "member")
        return {
            "tmdb_configured": cfg.tmdb_configured,
            "gemini_configured": bool(cfg.gemini_api_key),
            "admin_subscription_active": role == "admin" and cfg.admin_auth_mode != "api_key",
        }

    def current_user(request: Request, response: Response) -> dict[str, str]:
        claims = signer.read_session_from_request(request)
        if claims:
            role = cfg.role_for_email(claims["email"])
            if role:
                touch_activity(cfg.activity_file, data_dir=cfg.data_dir)
                return {
                    "email": claims["email"],
                    "name": str(claims.get("name") or claims["email"].split("@")[0]),
                    "role": role,
                }
            signer.clear_session_cookie(response, secure=cfg.secure_cookies)

        if is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies):
            email = cfg.dev_bypass_email
            role = cfg.role_for_email(email) or "admin"
            touch_activity(cfg.activity_file, data_dir=cfg.data_dir)
            return {"email": email, "name": email.split("@")[0], "role": role}

        raise HTTPException(status_code=401, detail="Sign in required.")

    def _check_usage_limits(user: dict[str, str]) -> None:
        limits = cfg.effective_limits()
        app_tok_lim = int(limits.get("app_monthly_token_limit") or 0)
        app_usd_lim = float(limits.get("app_monthly_usd_limit") or 0.0)
        if app_tok_lim > 0 or app_usd_lim > 0:
            app_u = db.monthly_usage(None)
            if app_tok_lim > 0 and app_u["total_tokens"] >= app_tok_lim:
                raise HTTPException(status_code=429, detail="Monthly app AI token limit reached.")
            if app_usd_lim > 0 and app_u["est_usd"] >= app_usd_lim:
                raise HTTPException(status_code=429, detail="Monthly app AI budget reached.")
        if user.get("role") != "admin":
            mem_tok_lim = int(limits.get("member_monthly_token_limit") or 0)
            mem_usd_lim = float(limits.get("member_monthly_usd_limit") or 0.0)
            if mem_tok_lim > 0 or mem_usd_lim > 0:
                mu = db.monthly_usage(user["email"])
                if mem_tok_lim > 0 and mu["total_tokens"] >= mem_tok_lim:
                    raise HTTPException(status_code=429, detail="Monthly member AI token limit reached.")
                if mem_usd_lim > 0 and mu["est_usd"] >= mem_usd_lim:
                    raise HTTPException(status_code=429, detail="Monthly member AI budget reached.")

    def _record_ai_usage(
        user_email: str,
        *,
        workflow: str,
        model: str,
        usage: dict[str, Any] | None,
        auth_mode: str,
    ) -> None:
        clean_mode = (auth_mode or "api_key").strip().lower()
        if clean_mode == "fallback" and not (usage and any(usage.values())):
            return
        db.record_usage(
            user_email,
            workflow=workflow,
            model=model,
            usage=usage,
            auth_mode=clean_mode,
        )

    # ── Shared Bootstrap & Auth Boundaries (/api/bootstrap, /api/me, /api/auth/me) ──

    register_bootstrap_routes(
        app,
        app_key=cfg.app_key,
        get_current_user=current_user,
        capabilities=_capabilities_for_user,
        extra_builder=lambda user: {"sync": sync_mgr.get_status(user["email"])},
        suite_builder=lambda user: cfg.suite_payload(user["email"], user["role"]),
        also_auth_me=True,
        allowlist_file=cfg.allowlist_file,
        wake_origin=cfg.wake_origin,
        base_domain=cfg.base_domain,
    )

    # ── Static, Content-Hashed Assets, PWA & Health ───────────────────────────

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        return healthz_response(cfg.app_key, cfg.wake_origin)

    @app.get("/")
    def index_page() -> HTMLResponse:
        ui_hash = get_ui_version_hash()
        ui_base = f"/_toolbox/ui/v/{ui_hash}"
        head_tags = toolbox_ui_head_tags(cfg.app_key, include_advisor=True)
        import_map = json.dumps(
            {
                "imports": {
                    "toolbox-ui": f"{ui_base}/ui.js",
                    "toolbox-ui/": f"{ui_base}/",
                }
            },
            separators=(",", ":"),
        )
        head_block = f'{head_tags}\n  <script type="importmap">{import_map}</script>'
        raw_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        rendered = raw_html.replace("<!-- TOOLBOX_UI_HEAD -->", head_block)
        rendered = rendered.replace('href="/static/styles.css"', f'href="{static_url("styles.css")}"')
        rendered = rendered.replace('src="/static/app.js"', f'src="{static_url("app.js")}"')
        return HTMLResponse(
            content=rendered,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/manifest.json")
    def manifest_file() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "manifest.json",
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/sw.js")
    def service_worker_file() -> Response:
        return sw_response(
            cfg.app_key,
            app_static_dir=STATIC_DIR,
            extra_precache=[
                "/",
                "/manifest.json",
                "/static/icon.svg",
                static_url("styles.css"),
                static_url("app.js"),
            ],
            extra_routes_js='self.__TOOLBOX_SW__.cacheableApiPaths = ["/api/taste", "/api/library", "/api/trails"];',
        )

    # ── Auth ──────────────────────────────────────────────────────────────────

    @app.get("/api/public-config")
    def public_config() -> dict[str, Any]:
        return {
            "app_key": cfg.app_key,
            "app_name": cfg.app_name,
            "tagline": cfg.tagline,
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "dev_bypass_active": is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies),
        }

    @app.post("/api/auth/google")
    def auth_google(body: GoogleAuthPayload, response: Response) -> dict[str, Any]:
        try:
            profile = verifier(body.credential, cfg.google_oauth_client_id)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        role = cfg.role_for_email(profile["email"])
        if not role:
            raise HTTPException(status_code=403, detail="This Google account is not on the allowlist.")

        name = profile.get("name") or profile["email"].split("@")[0]
        token = signer.sign_session(
            profile["email"],
            profile["email"],
            role,
            name=name,
        )
        signer.set_session_cookie(response, token, secure=cfg.secure_cookies)
        return build_bootstrap_payload(
            cfg.app_key,
            profile["email"],
            is_admin=(role == "admin"),
            user_name=name,
            user_role=role,
            suite=cfg.suite_payload(profile["email"], role),
            capabilities=_capabilities_for_user({"email": profile["email"], "role": role}),
            extra={"sync": sync_mgr.get_status(profile["email"])},
        )

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, bool]:
        signer.clear_session_cookie(response, secure=cfg.secure_cookies)
        return {"ok": True}

    # ── Library & Shelf ───────────────────────────────────────────────────────

    @app.get("/api/library")
    def list_library(
        medium: str | None = Query(default=None),
        status: str | None = Query(default=None),
        rating: str | None = Query(default=None),
        genre: str | None = Query(default=None),
        search: str = Query(default=""),
        limit: int = Query(default=200, ge=1, le=2000),
        offset: int = Query(default=0, ge=0),
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        items, total = db.list_items(
            user["email"],
            medium=medium,
            status=status,
            rating=rating,
            genre=genre,
            search=search,
            limit=limit,
            offset=offset,
        )
        genres = db.count_genres(
            user["email"],
            medium=medium,
            status=status,
            rating=rating,
            search=search,
        )
        return {"items": items, "total": total, "genres": genres}

    @app.post("/api/library")
    def upsert_library(
        body: UpsertLibraryPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        if body.medium not in VALID_MEDIA:
            raise HTTPException(status_code=400, detail="Medium must be 'book' or 'movie'.")
        if body.status not in VALID_STATUSES:
            raise HTTPException(status_code=400, detail="Invalid status.")
        if body.rating and body.rating not in VALID_RATINGS:
            raise HTTPException(status_code=400, detail="Rating must be Great, Good, Meh, or Bad.")
        try:
            clean_cover = sanitize_http_url(body.cover_url, strict=True, field_name="cover_url")
            clean_trailer = sanitize_http_url(body.trailer_url, strict=True, field_name="trailer_url")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        hook_active = sync_mgr.hook_path.is_file()
        queue_writeback = hook_active and body.status == "consumed"
        try:
            item, created = db.upsert_item(
                user["email"],
                medium=body.medium,
                title=body.title,
                creator=body.creator,
                translator=body.translator,
                release_year=body.release_year,
                genres=body.genres,
                subgenre=body.subgenre,
                description=body.description,
                cover_url=clean_cover,
                trailer_url=clean_trailer,
                runtime_or_pages=body.runtime_or_pages,
                status=body.status,
                rating=body.rating,
                pass_reason=body.pass_reason,
                notes=body.notes,
                source=body.source,
                mark_consumed_sync_pending=queue_writeback,
                item_id=body.item_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if queue_writeback:
            sync_mgr.schedule_push(user["email"])
        return {"item": item, "created": created, "sync_queued": queue_writeback}

    @app.post("/api/library/quick-add")
    async def quick_add_library(
        request: Request,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        _check_usage_limits(user)
        parsed = await _parse_media_research_request(request)
        raw_medium = parsed["medium"]
        combined_query = parsed["query"]
        verify_external = parsed["verify_external"]
        media_bytes = parsed["media_bytes"]
        mime_type = parsed["mime_type"]
        filename = parsed["filename"]

        if raw_medium and raw_medium not in ("book", "movie", "auto"):
            raise HTTPException(status_code=400, detail="Medium must be 'book', 'movie', or 'auto'.")
        if media_bytes is not None and not media_bytes and not combined_query:
            raise HTTPException(status_code=400, detail="Uploaded file is empty.")
        if not combined_query and not media_bytes:
            raise HTTPException(
                status_code=400,
                detail="Provide a title, URL, text snippet, or cover/poster image.",
            )
        status = parsed["status"] if parsed["status"] in ("want", "consumed") else "want"
        rating = parsed["rating"] if status == "consumed" else ""
        if rating and rating not in VALID_RATINGS:
            raise HTTPException(status_code=400, detail="Rating must be Great, Good, Meh, or Bad.")

        use_admin_sub = user["role"] == "admin" and cfg.admin_auth_mode != "api_key"
        try:
            researched = await asyncio.to_thread(
                research_library_item_preview,
                cfg,
                medium="" if raw_medium == "auto" else raw_medium,
                query=combined_query,
                media_bytes=media_bytes if media_bytes else None,
                mime_type=mime_type,
                filename=filename,
                use_admin_subscription=use_admin_sub,
                user_id=user["email"],
                verify_external=verify_external,
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        _record_ai_usage(
            user["email"],
            workflow="quick_add",
            model=str(researched.get("model_used") or ""),
            usage=researched.get("usage"),
            auth_mode=str(researched.get("auth_mode") or "api_key"),
        )

        resolved_medium = researched.get("medium") or ("movie" if raw_medium == "movie" else "book")
        resolved_title = str(researched.get("title") or "").strip()
        if not resolved_title:
            raise HTTPException(
                status_code=422,
                detail="Could not identify a book or movie from that input.",
            )

        hook_active = sync_mgr.hook_path.is_file()
        try:
            item, created = db.upsert_item(
                user["email"],
                medium=resolved_medium,
                title=resolved_title,
                creator=researched.get("creator", ""),
                translator=researched.get("translator", "") if resolved_medium == "book" else "",
                release_year=researched.get("release_year"),
                genres=researched.get("genres") or [],
                subgenre=researched.get("subgenre", ""),
                description=researched.get("description", ""),
                cover_url=researched.get("cover_url", ""),
                trailer_url=researched.get("trailer_url", "") if resolved_medium == "movie" else "",
                runtime_or_pages=researched.get("runtime_or_pages", ""),
                status=status,
                rating=rating,
                source="manual",
                mark_sync_pending=hook_active,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if hook_active:
            sync_mgr.schedule_push(user["email"])
        return {
            "item": item,
            "created": created,
            "sync_queued": hook_active,
            "researched": {
                "model_used": researched.get("model_used", ""),
                "auth_mode": researched.get("auth_mode", ""),
            },
        }

    @app.post("/api/library/research-preview")
    async def research_preview_library(
        request: Request,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        _check_usage_limits(user)
        parsed = await _parse_media_research_request(request)
        raw_medium = parsed["medium"]
        combined_query = parsed["query"]
        verify_external = parsed["verify_external"]
        media_bytes = parsed["media_bytes"]
        mime_type = parsed["mime_type"]
        filename = parsed["filename"]
        if raw_medium and raw_medium not in ("book", "movie", "auto"):
            raise HTTPException(status_code=400, detail="Medium must be 'book', 'movie', or 'auto'.")
        if media_bytes is not None and not media_bytes and not combined_query:
            raise HTTPException(status_code=400, detail="Uploaded file is empty.")
        if not combined_query and not media_bytes:
            raise HTTPException(
                status_code=400,
                detail="Provide a title, URL, text snippet, or cover/poster image to autofill.",
            )

        use_admin_sub = user["role"] == "admin" and cfg.admin_auth_mode != "api_key"
        try:
            researched = await asyncio.to_thread(
                research_library_item_preview,
                cfg,
                medium="" if raw_medium == "auto" else raw_medium,
                query=combined_query,
                media_bytes=media_bytes if media_bytes else None,
                mime_type=mime_type,
                filename=filename,
                use_admin_subscription=use_admin_sub,
                user_id=user["email"],
                verify_external=verify_external,
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        _record_ai_usage(
            user["email"],
            workflow="research_preview",
            model=str(researched.get("model_used") or ""),
            usage=researched.get("usage"),
            auth_mode=str(researched.get("auth_mode") or "api_key"),
        )

        resolved_medium = researched.get("medium") or ("movie" if raw_medium == "movie" else "book")
        return {
            "ok": True,
            "item": {
                "medium": resolved_medium,
                "title": researched.get("title", ""),
                "creator": researched.get("creator", ""),
                "translator": researched.get("translator", "") if resolved_medium == "book" else "",
                "release_year": researched.get("release_year"),
                "genres": researched.get("genres") or [],
                "subgenre": researched.get("subgenre", ""),
                "description": researched.get("description", ""),
                "cover_url": researched.get("cover_url", ""),
                "trailer_url": researched.get("trailer_url", "") if resolved_medium == "movie" else "",
                "runtime_or_pages": researched.get("runtime_or_pages", ""),
                "verified": bool(researched.get("verified", False)),
            },
            "researched": {
                "model_used": researched.get("model_used", ""),
                "auth_mode": researched.get("auth_mode", ""),
            },
        }

    @app.patch("/api/library/{item_id}")
    def patch_library(
        item_id: str,
        body: PatchLibraryPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        updates = body.model_dump(exclude_unset=True)
        for url_field in ("cover_url", "trailer_url"):
            if url_field in updates:
                try:
                    updates[url_field] = sanitize_http_url(
                        updates[url_field], strict=True, field_name=url_field
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
        existing = db.get_item(user["email"], item_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Item not found.")
        next_status = updates.get("status", existing["status"])
        hook_active = sync_mgr.hook_path.is_file()
        queue_writeback = hook_active and next_status == "consumed"
        item = db.patch_item(
            user["email"],
            item_id,
            updates,
            mark_consumed_sync_pending=queue_writeback,
        )
        assert item is not None
        if queue_writeback:
            sync_mgr.schedule_push(user["email"])
        return {"item": item, "sync_queued": queue_writeback}

    @app.delete("/api/library/{item_id}")
    def delete_library(
        item_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, bool]:
        if not db.delete_item(user["email"], item_id):
            raise HTTPException(status_code=404, detail="Item not found.")
        return {"ok": True}

    @app.post("/api/library/import-csv")
    def import_library_csv(
        body: CsvImportPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        if len(body.csv_text.encode("utf-8")) > 5 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="CSV exceeds 5 MB limit.")
        try:
            result = import_csv_text(db, user["email"], body.medium, body.csv_text)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return result

    @app.get("/api/export")
    def export_data(
        format: str = Query(default="json"),
        medium: str = Query(default="book"),
        user: dict[str, str] = Depends(current_user),
    ) -> Response:
        fmt = format.strip().lower()
        if fmt == "csv":
            if medium not in VALID_MEDIA:
                raise HTTPException(status_code=400, detail="Medium must be 'book' or 'movie'.")
            items = db.export_items(user["email"], medium)
            csv_str = export_csv_text(items, medium)
            return PlainTextResponse(
                csv_str,
                media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="picks-{medium}s.csv"'},
            )
        payload = db.export_user_data(user["email"])
        return JSONResponse(
            payload,
            headers={"Content-Disposition": 'attachment; filename="picks-export.json"'},
        )

    # ── Taste & Summary ───────────────────────────────────────────────────────

    @app.get("/api/taste")
    def get_taste(
        medium: str = Query(default="book"),
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        if medium not in VALID_MEDIA:
            raise HTTPException(status_code=400, detail="Medium must be 'book' or 'movie'.")
        return {
            "taste": db.compute_taste_summary(user["email"], medium),
            "trails": db.list_trails(user["email"], medium=medium, limit=10),
            "sync": sync_mgr.get_status(user["email"]),
        }

    @app.put("/api/taste/notes")
    def save_taste_notes(
        body: TasteNotesPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        if body.medium not in VALID_MEDIA:
            raise HTTPException(status_code=400, detail="Medium must be 'book' or 'movie'.")
        saved = db.set_taste_notes(user["email"], body.medium, body.notes)
        return {"medium": body.medium, "notes": saved}

    # ── Interactive Exploration Trails ────────────────────────────────────────

    @app.get("/api/trails")
    def list_trails(
        medium: str | None = Query(default=None),
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        return {"trails": db.list_trails(user["email"], medium=medium, limit=20)}

    @app.get("/api/trails/{trail_id}")
    def get_trail(
        trail_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        trail = db.get_trail(user["email"], trail_id)
        if not trail:
            raise HTTPException(status_code=404, detail="Trail not found.")
        for step in trail.get("steps") or []:
            for pick in step.get("picks") or []:
                match = db.find_matching_item(
                    user["email"],
                    trail["medium"],
                    title=str(pick.get("title") or ""),
                    creator=str(pick.get("creator") or ""),
                )
                if match:
                    pick["library_id"] = match["id"]
                    pick["library_status"] = match["status"]
                    pick["on_shelf"] = match["status"] == "want"
        return {"trail": trail}

    @app.delete("/api/trails/{trail_id}")
    def delete_trail(
        trail_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, bool]:
        if not db.delete_trail(user["email"], trail_id):
            raise HTTPException(status_code=404, detail="Trail not found.")
        return {"ok": True}

    @app.post("/api/explore/start")
    async def explore_start(
        body: ExploreStartPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        _check_usage_limits(user)
        if body.medium not in VALID_MEDIA:
            raise HTTPException(status_code=400, detail="Medium must be 'book' or 'movie'.")
        query = body.query.strip()
        genre = body.genre.strip()
        if body.surprise and not query:
            query = (
                "Surprise me with an unexpected, high-craft direction based on the edges of my Great favorites."
            )
        use_admin_sub = user["role"] == "admin" and cfg.admin_auth_mode != "api_key"
        deal = await asyncio.to_thread(
            deal_recommendations,
            cfg,
            db,
            user["email"],
            medium=body.medium,
            genre=genre,
            query=query,
            refiners=body.refiners,
            verify_external=body.verify_external,
            use_admin_subscription=use_admin_sub,
            user_id=user["email"],
        )
        _record_ai_usage(
            user["email"],
            workflow="explore_start",
            model=str(deal.get("model_used") or ""),
            usage=deal.get("usage"),
            auth_mode=str(deal.get("auth_mode") or "api_key"),
        )
        trail = db.create_trail(
            user["email"],
            medium=body.medium,
            title=deal["trail_title"],
            seed_query=query,
            seed_genre=genre,
            refiners=body.refiners,
        )
        label = genre or ("Surprise Me" if body.surprise else (query[:42] or deal["trail_title"]))
        step = db.add_trail_step(
            user["email"],
            trail["id"],
            parent_step_id="",
            depth=0,
            label=label,
            steer_prompt=query,
            picks=deal["picks"],
            pivot_chips=deal["pivot_chips"],
            excluded_titles=[p["title"] for p in deal["picks"]],
            model_used=deal["model_used"],
        )
        full_trail = db.get_trail(user["email"], trail["id"])
        return {"trail": full_trail, "active_step": step}

    @app.post("/api/explore/refine")
    async def explore_refine(
        body: ExploreRefinePayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        _check_usage_limits(user)
        trail = db.get_trail(user["email"], body.trail_id)
        if not trail:
            raise HTTPException(status_code=404, detail="Trail not found.")
        steps_by_id = {s["id"]: s for s in trail["steps"]}
        parent = steps_by_id.get(body.parent_step_id) or (trail["steps"][-1] if trail["steps"] else None)

        excluded: list[str] = []
        for s in trail["steps"]:
            for p in s.get("picks") or []:
                if p.get("title"):
                    excluded.append(str(p["title"]))
        if body.anchor_title:
            excluded.append(body.anchor_title)

        merged_refiners = dict(trail.get("refiners") or {})
        merged_refiners.update(body.refiners or {})
        steer_text = body.steer_prompt.strip()
        if body.reroll and parent and not steer_text:
            steer_text = parent.get("steer_prompt") or "Deal 4 fresh alternatives with the same vibe."

        lineage_labels: list[str] = []
        cur = parent
        while cur is not None:
            lineage_labels.append(cur["label"])
            cur = steps_by_id.get(cur.get("parent_step_id", ""))
        lineage_labels.reverse()
        lineage_context = " -> ".join(lineage_labels[-4:])
        combined_steer = (
            f"Previous trail: {lineage_context}. Next step: {steer_text}"
            if lineage_context and steer_text
            else (steer_text or lineage_context)
        )

        use_admin_sub = user["role"] == "admin" and cfg.admin_auth_mode != "api_key"
        deal = await asyncio.to_thread(
            deal_recommendations,
            cfg,
            db,
            user["email"],
            medium=trail["medium"],
            genre=trail.get("seed_genre", ""),
            query=trail.get("seed_query", ""),
            refiners=merged_refiners,
            anchor_title=body.anchor_title.strip(),
            anchor_creator=body.anchor_creator.strip(),
            steer_prompt=combined_steer,
            excluded_titles=excluded,
            verify_external=body.verify_external,
            use_admin_subscription=use_admin_sub,
            user_id=user["email"],
        )
        _record_ai_usage(
            user["email"],
            workflow="explore_refine",
            model=str(deal.get("model_used") or ""),
            usage=deal.get("usage"),
            auth_mode=str(deal.get("auth_mode") or "api_key"),
        )

        if body.reroll and parent:
            parent_id = parent.get("parent_step_id", "")
            depth = int(parent.get("depth") or 0)
            step_label = body.label.strip() or f"{parent['label']} (reroll)"
        else:
            parent_id = parent["id"] if parent else ""
            depth = (int(parent.get("depth") or 0) + 1) if parent else 0
            if body.label.strip():
                step_label = body.label.strip()
            elif body.anchor_title.strip():
                step_label = f"Like {body.anchor_title.strip()}"
            else:
                step_label = steer_text[:44] or "Refined"

        step = db.add_trail_step(
            user["email"],
            trail["id"],
            parent_step_id=parent_id,
            depth=depth,
            label=step_label,
            steer_prompt=steer_text,
            anchor_title=body.anchor_title.strip(),
            anchor_creator=body.anchor_creator.strip(),
            picks=deal["picks"],
            pivot_chips=deal["pivot_chips"],
            excluded_titles=list(dict.fromkeys([*excluded, *(p["title"] for p in deal["picks"])])),
            model_used=deal["model_used"],
        )
        full_trail = db.get_trail(user["email"], trail["id"])
        return {"trail": full_trail, "active_step": step}

    @app.post("/api/explore/deep-look")
    async def explore_deep_look(
        body: DeepLookPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        _check_usage_limits(user)
        if body.medium not in VALID_MEDIA:
            raise HTTPException(status_code=400, detail="Medium must be 'book' or 'movie'.")
        use_admin_sub = user["role"] == "admin" and cfg.admin_auth_mode != "api_key"
        info = await asyncio.to_thread(
            explain_pick_deep_look,
            cfg,
            db,
            user["email"],
            medium=body.medium,
            title=body.title,
            creator=body.creator,
            release_year=body.release_year,
            description=body.description,
            use_admin_subscription=use_admin_sub,
            user_id=user["email"],
        )
        _record_ai_usage(
            user["email"],
            workflow="deep_look",
            model=str(info.get("model_used") or ""),
            usage=info.get("usage"),
            auth_mode=str(info.get("auth_mode") or "api_key"),
        )
        return {"deep_look": info}

    # ── External Sync Connector Endpoints ─────────────────────────────────────

    @app.get("/api/sync/status")
    def sync_status(user: dict[str, str] = Depends(current_user)) -> dict[str, Any]:
        return {"sync": sync_mgr.get_status(user["email"])}

    @app.post("/api/sync/flush")
    async def sync_flush(user: dict[str, str] = Depends(current_user)) -> dict[str, Any]:
        result = await asyncio.to_thread(sync_mgr.flush_push, user["email"])
        return {"result": result, "sync": sync_mgr.get_status(user["email"])}

    @app.post("/api/sync/pull")
    async def sync_pull(
        body: PullSyncPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        if body.full:
            result = sync_mgr.pull_now(user["email"], full=True, background=True)
        else:
            result = await asyncio.to_thread(sync_mgr.pull_now, user["email"], full=False)
        return {"result": result, "sync": sync_mgr.get_status(user["email"])}

    # ── AI Curator Split-Pane Advisor (Shared ToolboxAgentRunner + Proposals v1) ──

    @app.get("/api/advisor/threads")
    def list_threads(user: dict[str, str] = Depends(current_user)) -> dict[str, Any]:
        return {"threads": db.list_advisor_threads(user["email"])}

    @app.post("/api/advisor/threads")
    def create_thread(
        body: CreateThreadPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        thread = db.create_advisor_thread(user["email"], medium=body.medium, title=body.title)
        return {"thread": thread}

    @app.get("/api/advisor/threads/{thread_id}")
    def get_thread(
        thread_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        thread = db.get_advisor_thread(user["email"], thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {"thread": thread}

    @app.delete("/api/advisor/threads/{thread_id}")
    def delete_thread(
        thread_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, bool]:
        if not db.delete_advisor_thread(user["email"], thread_id):
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {"ok": True}

    @app.post("/api/advisor/threads/{thread_id}/cancel")
    async def cancel_thread(
        thread_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, bool]:
        thread = db.get_advisor_thread(user["email"], thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail="Thread not found.")
        cancelled = await runner.cancel(thread_id)
        return {"ok": True, "cancelled": cancelled}

    @app.post("/api/advisor/threads/{thread_id}/chat")
    async def advisor_chat(
        thread_id: str,
        body: AdvisorChatPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> StreamingResponse:
        _check_usage_limits(user)
        thread = db.get_advisor_thread(user["email"], thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail="Thread not found.")
        msg_text = body.message.strip()
        if not msg_text:
            raise HTTPException(status_code=400, detail="Message is required.")

        medium = body.medium if body.medium in VALID_MEDIA else thread.get("medium", "book")
        if thread["title"] == "Curator Chat":
            db.update_advisor_thread(user["email"], thread_id, title=msg_text[:60])
        db.append_advisor_message(thread_id, role="user", content=msg_text)

        workspace_dir = cfg.user_workspace_dir(user["email"])
        taste_summary = db.compute_taste_summary(user["email"], medium)
        active_trail = db.get_trail(user["email"], body.trail_id) if body.trail_id else None
        write_workspace_context(
            workspace_dir,
            data_dir=cfg.data_dir,
            medium=medium,
            taste_summary=taste_summary,
            active_trail=active_trail,
        )

        role = user["role"]
        model = cfg.resolve_auto_model(role, "chat")
        effort = cfg.admin_default_effort if role == "admin" else cfg.member_default_effort

        prior_msgs = list(thread.get("messages") or [])

        def _build_recovery_prompt() -> str:
            transcript = format_recovery_transcript(prior_msgs)
            return f"{transcript}\n\n{msg_text}" if transcript else msg_text

        async def event_stream() -> AsyncIterator[str]:
            try:
                stream_kwargs: dict[str, Any] = {
                    "user_id": user["email"],
                    "user_role": role,
                    "scope_id": thread_id,
                    "workspace_dir": workspace_dir,
                    "prompt": msg_text,
                    "conversation_id": str(thread.get("conversation_id") or ""),
                    "model": model,
                    "effort": effort,
                    "active_tab": body.active_tab or "explore",
                }
                if isinstance(runner, ToolboxAgentRunner):
                    stream_kwargs["fallback_prompt"] = _build_recovery_prompt
                async for ev in runner.stream_turn(**stream_kwargs):
                    if ev.get("type") == "done":
                        if ev.get("conversation_id"):
                            db.update_advisor_thread(
                                user["email"],
                                thread_id,
                                conversation_id=str(ev["conversation_id"]),
                            )
                        saved_msg = db.append_advisor_message(
                            thread_id,
                            role="assistant",
                            content=str(ev.get("clean_text") or ""),
                            proposals=list(ev.get("proposals") or []),
                            steps=list(ev.get("steps") or []),
                            model_used=str(ev.get("model") or model),
                        )
                        _record_ai_usage(
                            user["email"],
                            workflow="advisor_chat",
                            model=str(ev.get("model") or model),
                            usage=ev.get("usage") if isinstance(ev.get("usage"), dict) else {},
                            auth_mode=str(
                                ev.get("auth_mode")
                                or (
                                    "subscription"
                                    if (role == "admin" and cfg.admin_auth_mode != "api_key")
                                    else "api_key"
                                )
                            ),
                        )
                        yield format_sse_event({**ev, "message": saved_msg})
                    else:
                        yield format_sse_event(ev)
            except Exception as exc:
                yield format_sse_event({"type": "error", "error": str(exc), "message": str(exc)})

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def _remember_proposal(user_email: str, proposal: dict[str, Any]) -> None:
        pid = str(proposal.get("id") or "")
        if not pid:
            return
        db.replace_advisor_proposal(user_email, pid, proposal)
        cache_key = (user_email, pid)
        applied_proposals_cache[cache_key] = dict(proposal)
        applied_proposals_cache.move_to_end(cache_key)
        while len(applied_proposals_cache) > _MAX_PROPOSAL_CACHE:
            applied_proposals_cache.popitem(last=False)

    def _load_proposal_for_user(user_email: str, proposal_id: str) -> dict[str, Any] | None:
        pid = (proposal_id or "").strip()
        if not pid:
            return None
        found = db.find_advisor_proposal(user_email, pid)
        if found is not None:
            return found[1]
        cache_key = (user_email, pid)
        cached = applied_proposals_cache.get(cache_key)
        if cached is not None:
            applied_proposals_cache.move_to_end(cache_key)
            return dict(cached)
        return None

    @app.post("/api/advisor/apply-proposal")
    def apply_proposal(
        body: ApplyProposalPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        lookup_id = (body.proposal_id or body.id or "").strip()
        stored = _load_proposal_for_user(user["email"], lookup_id) if lookup_id else None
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

        ctx = PicksProposalContext(user_email=user["email"], db=db, sync_mgr=sync_mgr)
        try:
            res = proposal_registry.apply_one(envelope, context=ctx, raise_on_error=True)
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        applied_prop = res["proposal"]
        _remember_proposal(user["email"], applied_prop)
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
    def batch_apply_proposals(
        body: BatchApplyProposalsPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        targets: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for pid in body.proposal_ids:
            clean_pid = str(pid or "").strip()
            if not clean_pid or clean_pid in seen_ids:
                continue
            found = _load_proposal_for_user(user["email"], clean_pid)
            if found is not None:
                targets.append(found)
                seen_ids.add(clean_pid)
        for raw_prop in body.proposals:
            if not isinstance(raw_prop, dict):
                continue
            pid = str(raw_prop.get("id") or "").strip()
            if pid and pid in seen_ids:
                continue
            stored = _load_proposal_for_user(user["email"], pid) if pid else None
            targets.append(stored if stored is not None else raw_prop)
            if pid:
                seen_ids.add(pid)

        if not targets:
            raise HTTPException(status_code=400, detail="No proposals provided to apply.")

        ctx = PicksProposalContext(user_email=user["email"], db=db, sync_mgr=sync_mgr)
        batch_res = proposal_registry.apply_batch(targets, context=ctx)
        for prop in batch_res.get("applied") or []:
            _remember_proposal(user["email"], prop)
        for prop in batch_res.get("failed") or []:
            if isinstance(prop, dict) and prop.get("id"):
                _remember_proposal(user["email"], prop)
        return batch_res

    @app.post("/api/advisor/proposals/dismiss")
    def dismiss_proposals(
        body: DismissProposalsPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        ids = [str(pid).strip() for pid in body.proposal_ids if str(pid).strip()]
        if body.proposal_id.strip():
            ids.insert(0, body.proposal_id.strip())
        ids = list(dict.fromkeys(ids))
        if not ids:
            raise HTTPException(status_code=400, detail="No proposal_id provided to dismiss.")

        dismissed: list[dict[str, Any]] = []
        for pid in ids:
            stored = _load_proposal_for_user(user["email"], pid)
            if stored is None or stored.get("status") != "pending":
                continue
            res = proposal_registry.dismiss_one(stored, reason=body.reason)
            updated = res["proposal"]
            _remember_proposal(user["email"], updated)
            dismissed.append(updated)
        return {"ok": True, "dismissed": dismissed, "count": len(dismissed)}

    @app.post("/api/advisor/proposals/{proposal_id}/undo")
    def undo_proposal(
        proposal_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        stored = _load_proposal_for_user(user["email"], proposal_id)
        if stored is None:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        ctx = PicksProposalContext(user_email=user["email"], db=db, sync_mgr=sync_mgr)
        try:
            res = proposal_registry.undo_applied(stored, context=ctx)
        except ProposalUndoExpiredError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        updated = res["proposal"]
        _remember_proposal(user["email"], updated)
        return {
            "ok": True,
            "proposal": updated,
            "summary": res.get("summary", ""),
            "refresh_hints": list(res.get("refresh_hints") or []),
            "data": dict(res.get("data") or {}),
        }

    # ── Admin Usage Summary ───────────────────────────────────────────────────

    @app.get("/api/usage")
    def get_usage(
        month: str = Query(default=""),
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        if user.get("role") != "admin":
            raise HTTPException(status_code=403, detail="Admin access required.")
        app_summary = db.monthly_usage(None, month=month)
        return {
            "month": app_summary["month"],
            "app": app_summary,
            "users": db.monthly_usage_by_user(month=month),
            "limits": cfg.effective_limits(),
        }

    return app
