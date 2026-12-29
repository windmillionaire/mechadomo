"""FastAPI entrypoint for Radar (backed by toolbox_core shared UI chassis & agent kernel)."""

from __future__ import annotations

import asyncio
import json
import re
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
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
from toolbox_core.bridges import build_context_envelope, verify_internal_bridge_request
from toolbox_core.config import touch_activity
from toolbox_core.gemini_extract import (
    ExtractionError,
    extract_structured_json_with_usage,
    register_extract_endpoint,
)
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

from app.agent_runner import RadarAgentRunner
from app.config import Settings, load_settings
from app.db import (
    EVENT_CATEGORIES,
    PLACE_CATEGORIES,
    VALID_RATINGS,
    RadarDB,
    today_iso_utc,
)
from app.ics_export import generate_event_ics
from app.places_verify import (
    autocomplete_places,
    expand_google_maps_short_links,
    get_place_details,
    reverse_geocode_area,
    search_nearby_visitable_places,
    verify_place_candidate,
)
from app.prompts import write_workspace_context
from app.proposals import (
    RadarProposalContext,
    build_proposal_registry,
    enrich_chat_proposals,
)
from app.radar_ai import (
    CAPTURE_EXTRACT_SCHEMA,
    build_capture_extract_prompt,
    discover_events,
    discover_places,
    postprocess_capture_extract,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
_MAX_PROPOSAL_CACHE = 256
_FILENAME_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")

_RADAR_SW_EXTRA_JS = r"""
// ── Android Web Share Target (Image/PDF + Text/URL -> Add to Radar Modal) ───
const SHARE_CACHE = "radar-pending-shares-v1";
const MAX_SHARE_BYTES = 12 * 1024 * 1024;
const ALLOWED_SHARE_EXT_RE = /\.(png|jpe?g|webp|gif|heic|heif|pdf)$/i;

self.__TOOLBOX_SW__.extraKeepCaches = [SHARE_CACHE];

self.addEventListener("message", (event) => {
  const msg = (event && event.data) || {};
  if (msg.type === "CLEAR_USER_CACHES") {
    event.waitUntil(caches.delete(SHARE_CACHE));
  }
});

function inferShareMime(name, rawType) {
  const t = String(rawType || "").toLowerCase().trim();
  if (t.startsWith("image/") || t === "application/pdf") return t;
  const n = String(name || "").toLowerCase();
  if (n.endsWith(".pdf")) return "application/pdf";
  if (n.endsWith(".jpg") || n.endsWith(".jpeg")) return "image/jpeg";
  if (n.endsWith(".webp")) return "image/webp";
  if (n.endsWith(".gif")) return "image/gif";
  if (n.endsWith(".heic")) return "image/heic";
  if (n.endsWith(".heif")) return "image/heif";
  return "image/png";
}

function isAllowedShareFile(file) {
  if (!file || typeof file !== "object" || typeof file.size !== "number" || file.size <= 0) {
    return false;
  }
  const type = String(file.type || "").toLowerCase();
  const name = String(file.name || "");
  return type.startsWith("image/") || type === "application/pdf" || ALLOWED_SHARE_EXT_RE.test(name);
}

function isCrossSiteShareAttempt(request) {
  if (request.mode !== "navigate") return true;
  const secFetchSite = String(request.headers.get("sec-fetch-site") || "").toLowerCase();
  if (secFetchSite === "cross-site") return true;
  const ref = String(request.referrer || "").trim();
  if (ref) {
    try {
      if (new URL(ref).origin !== self.location.origin) return true;
    } catch {
      return true;
    }
  }
  return false;
}

function shareRedirect(path) {
  return Response.redirect(new URL(path, self.location.origin).href, 303);
}

async function handleShareTargetPost(request) {
  if (isCrossSiteShareAttempt(request)) {
    return shareRedirect("/");
  }
  const sharedAtMs = Date.now();
  try {
    const formData = await request.formData();
    const title = String(formData.get("title") || "").trim();
    const text = String(formData.get("text") || "").trim();
    const sharedUrl = String(formData.get("url") || "").trim();

    let candidates = formData.getAll("media");
    if (!candidates.length) {
      candidates = [];
      for (const val of formData.values()) {
        if (val && typeof val === "object" && typeof val.arrayBuffer === "function") {
          candidates.push(val);
        }
      }
    }

    let chosenFile = null;
    let skippedTooLarge = false;
    for (const item of candidates) {
      if (!isAllowedShareFile(item)) continue;
      if (item.size > MAX_SHARE_BYTES) {
        skippedTooLarge = true;
        continue;
      }
      chosenFile = item;
      break;
    }

    if (!title && !text && !sharedUrl && !chosenFile) {
      const reason = skippedTooLarge ? "too_large" : "empty";
      return shareRedirect(`/?share_error=${reason}`);
    }

    const shareId = `rshr_${sharedAtMs}_${Math.random().toString(36).slice(2, 8)}`;
    const cache = await caches.open(SHARE_CACHE);
    let fileMeta = null;
    if (chosenFile) {
      const mime = inferShareMime(chosenFile.name, chosenFile.type);
      const ext = mime === "application/pdf" ? "pdf" : mime === "image/jpeg" ? "jpg" : mime === "image/webp" ? "webp" : "png";
      const safeName = String(chosenFile.name || "").trim() || `shared_media.${ext}`;
      const fileKey = `/_share-cache/${shareId}/file`;
      await cache.put(
        fileKey,
        new Response(chosenFile, {
          headers: { "Content-Type": mime, "Cache-Control": "no-store" },
        }),
      );
      fileMeta = {
        key: fileKey,
        name: safeName,
        type: mime,
        size: chosenFile.size,
      };
    }

    await cache.put(
      `/_share-cache/${shareId}/meta`,
      new Response(
        JSON.stringify({
          share_id: shareId,
          shared_at_ms: sharedAtMs,
          title,
          text,
          url: sharedUrl,
          file: fileMeta,
          skipped_too_large: skippedTooLarge,
        }),
        { headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } },
      ),
    );
    return shareRedirect(`/?share_id=${encodeURIComponent(shareId)}`);
  } catch {
    return shareRedirect("/?share_error=read_failed");
  }
}

self.__TOOLBOX_SW__.extraFetchHandler = (event) => {
  const req = event.request;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return false;
  if (req.method === "POST" && url.pathname === "/share-target") {
    event.respondWith(handleShareTargetPost(req));
    return true;
  }
  return false;
};
"""


async def _parse_quick_add_request(request: Request) -> dict[str, Any]:
    """Parse JSON, form-urlencoded, or multipart quick-add payloads (stdlib fallback if python-multipart absent)."""
    content_type = (request.headers.get("content-type") or "").lower()
    entity_hint = "auto"
    query = ""
    text = ""
    status = "want"
    rating = ""
    media_bytes: bytes | None = None
    mime_type = ""
    filename = ""

    if "application/json" in content_type or not content_type:
        raw_body = await request.body()
        body = json.loads(raw_body.decode("utf-8")) if raw_body.strip() else {}
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Request body must be a JSON object.")
        entity_hint = str(body.get("entity_hint") or body.get("kind") or "auto")
        query = str(body.get("query") or "")
        text = str(body.get("text") or "")
        status = str(body.get("status") or "want")
        rating = str(body.get("rating") or "")
    elif "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        try:
            form = await request.form()
            entity_hint = str(form.get("entity_hint") or form.get("kind") or "auto")
            query = str(form.get("query") or "")
            text = str(form.get("text") or "")
            status = str(form.get("status") or "want")
            rating = str(form.get("rating") or "")
            upload = form.get("file") or form.get("image") or form.get("media")
            if upload is not None and hasattr(upload, "read"):
                raw_bytes = await upload.read()
                if raw_bytes:
                    media_bytes = raw_bytes
                    mime_type = str(getattr(upload, "content_type", "") or "")
                    filename = str(getattr(upload, "filename", "") or "")
        except RuntimeError:
            raw_body = await request.body()
            if "multipart/form-data" in content_type:
                from email.parser import BytesParser
                from email.policy import default as email_policy

                header_block = f"Content-Type: {request.headers.get('content-type', '')}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1")
                msg = BytesParser(policy=email_policy).parsebytes(header_block + raw_body)
                for part in msg.iter_parts():
                    disp_name = part.get_param("name", header="content-disposition") or ""
                    part_filename = part.get_filename() or ""
                    payload = part.get_payload(decode=True) or b""
                    if disp_name in {"file", "image", "media"} or part_filename:
                        if payload:
                            media_bytes = payload
                            mime_type = part.get_content_type() or ""
                            filename = part_filename
                    elif disp_name in {"entity_hint", "kind"}:
                        entity_hint = payload.decode("utf-8", errors="replace")
                    elif disp_name == "query":
                        query = payload.decode("utf-8", errors="replace")
                    elif disp_name == "text":
                        text = payload.decode("utf-8", errors="replace")
                    elif disp_name == "status":
                        status = payload.decode("utf-8", errors="replace")
                    elif disp_name == "rating":
                        rating = payload.decode("utf-8", errors="replace")
            else:
                parsed = parse_qs(raw_body.decode("utf-8", errors="replace"), keep_blank_values=True)
                entity_hint = (parsed.get("entity_hint") or parsed.get("kind") or ["auto"])[0]
                query = (parsed.get("query") or [""])[0]
                text = (parsed.get("text") or [""])[0]
                status = (parsed.get("status") or ["want"])[0]
                rating = (parsed.get("rating") or [""])[0]
    else:
        raise HTTPException(
            status_code=415,
            detail="Unsupported Content-Type. Send application/json or multipart/form-data.",
        )

    combined = (query or text or "").strip()[:4000]
    return {
        "entity_hint": entity_hint.strip().lower() or "auto",
        "text": combined,
        "status": status.strip().lower() or "want",
        "rating": rating.strip(),
        "media_bytes": media_bytes,
        "mime_type": mime_type,
        "filename": filename,
    }


def get_app_static_hash() -> str:
    return _get_dir_version_hash(STATIC_DIR)


# ── Pydantic Request Schemas ─────────────────────────────────────────────────


class GoogleAuthRequest(BaseModel):
    credential: str = Field(min_length=1)


class DevLoginRequest(BaseModel):
    email: str = ""


class PlaceCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=180)
    category: str = "Restaurant"
    tags: list[str] | str = Field(default_factory=list)
    city: str = ""
    area: str = ""
    neighborhood: str = ""
    address: str = ""
    lat: float | None = None
    lng: float | None = None
    google_place_id: str = ""
    google_maps_url: str = ""
    website_url: str = ""
    price_level: str = ""
    business_status: str = "unknown"
    status: str = "want"
    rating: str = ""
    pass_reason: str = ""
    recommended_by: str = ""
    source: str = "manual"
    description: str = ""
    notes: str = ""
    verify: bool = False
    log_visit_date: str = ""
    log_visit_note: str = ""


class PlaceUpdateRequest(BaseModel):
    name: str | None = None
    category: str | None = None
    tags: list[str] | str | None = None
    city: str | None = None
    area: str | None = None
    neighborhood: str | None = None
    address: str | None = None
    lat: float | None = None
    lng: float | None = None
    google_place_id: str | None = None
    google_maps_url: str | None = None
    website_url: str | None = None
    price_level: str | None = None
    business_status: str | None = None
    status: str | None = None
    rating: str | None = None
    pass_reason: str | None = None
    visit_count: int | None = None
    last_visited_at: str | None = None
    recommended_by: str | None = None
    description: str | None = None
    notes: str | None = None


class PlaceVisitCreateRequest(BaseModel):
    visited_on: str = ""
    notes: str = ""
    rating: str | None = None


class EventCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    category: str = "Exhibit & Art"
    tags: list[str] | str = Field(default_factory=list)
    place_id: str = ""
    venue_name: str = ""
    city: str = ""
    area: str = ""
    neighborhood: str = ""
    address: str = ""
    lat: float | None = None
    lng: float | None = None
    start_date: str = ""
    end_date: str = ""
    start_time: str = ""
    end_time: str = ""
    recurrence_note: str = ""
    ticket_deadline: str = ""
    ticket_url: str = ""
    info_url: str = ""
    cost_note: str = ""
    status: str = "want"
    rating: str = ""
    recommended_by: str = ""
    source: str = "manual"
    description: str = ""
    notes: str = ""
    also_save_venue: bool = False


class EventUpdateRequest(BaseModel):
    title: str | None = None
    category: str | None = None
    tags: list[str] | str | None = None
    place_id: str | None = None
    venue_name: str | None = None
    city: str | None = None
    area: str | None = None
    neighborhood: str | None = None
    address: str | None = None
    lat: float | None = None
    lng: float | None = None
    start_date: str | None = None
    end_date: str | None = None
    start_time: str | None = None
    end_time: str | None = None
    recurrence_note: str | None = None
    ticket_deadline: str | None = None
    ticket_url: str | None = None
    info_url: str | None = None
    cost_note: str | None = None
    status: str | None = None
    rating: str | None = None
    wrapup_dismissed: bool | None = None
    recommended_by: str | None = None
    description: str | None = None
    notes: str | None = None


class PreferencesUpdateRequest(BaseModel):
    home_city: str | None = None
    home_area: str | None = None
    favorite_areas: list[str] | str | None = None
    taste_notes: str | None = None


class DiscoverRequest(BaseModel):
    kind: str = "place"
    query: str = ""
    location: str = ""
    city: str = ""
    area: str = ""
    neighborhood: str = ""
    category: str = ""
    window: str = "active"
    month: str = ""
    surprise: bool = False
    include_saved: bool = False
    live_web: bool = True
    exclude_names: list[str] = Field(default_factory=list)
    today: str = ""


class ThreadCreateRequest(BaseModel):
    title: str = "AI Scout"


class AdvisorStreamRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    thread_id: str = ""
    active_tab: str = "now"
    today: str = ""
    model: str = ""
    effort: str = ""


class AdvisorCancelRequest(BaseModel):
    thread_id: str = ""


class ApplyProposalPayload(BaseModel):
    proposal: dict[str, Any] | None = None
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


# ── App Factory ──────────────────────────────────────────────────────────────


def create_app(
    *,
    settings: Settings | None = None,
    google_verifier: Callable[[str, str], dict[str, str]] | None = None,
    proposal_undo_window_seconds: float = 10.0,
    agent_runner: ToolboxAgentRunner | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    cfg.validate_runtime()
    if cfg.sentry_backend_dsn:
        init_sentry(
            cfg.sentry_backend_dsn,
            environment=cfg.sentry_environment,
            release=detect_git_release(cfg.app_key, Path(__file__).resolve().parents[1]),
        )

    db = RadarDB(cfg.db_path)
    signer = TokenSigner(
        cfg.app_secret_key,
        cookie_name=f"{cfg.app_key}_session",
        salt=f"{cfg.app_key}-session-v1",
    )
    verifier = google_verifier or verify_google_id_token
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    runner: ToolboxAgentRunner = agent_runner or RadarAgentRunner(
        cfg,
        proposal_registry=proposal_registry,
    )
    proposal_cache: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()

    app = FastAPI(title=cfg.app_name, docs_url=None, redoc_url=None)
    app.state.settings = cfg
    app.state.db = db
    app.state.runner = runner
    app.state.proposal_registry = proposal_registry

    mount_toolbox_ui(app)
    static_url = mount_app_static(app, STATIC_DIR, "/static")

    # strict-origin-when-cross-origin ensures OpenStreetMap Leaflet tiles get a compliant Referer
    install_origin_csrf_middleware(
        app,
        get_allowed_origins=[cfg.origin],
        exempt_prefixes=("/internal/", "/healthz", "/share-target"),
        referrer_policy="strict-origin-when-cross-origin",
    )

    def _remember_proposal(user_email: str, proposal: dict[str, Any]) -> None:
        pid = str(proposal.get("id") or "").strip()
        if not pid:
            return
        db.replace_advisor_proposal(user_email, pid, proposal)
        key = (user_email, pid)
        proposal_cache[key] = dict(proposal)
        proposal_cache.move_to_end(key)
        while len(proposal_cache) > _MAX_PROPOSAL_CACHE:
            proposal_cache.popitem(last=False)

    def _load_proposal_for_user(user_email: str, proposal_id: str) -> dict[str, Any] | None:
        pid = (proposal_id or "").strip()
        if not pid:
            return None
        found = db.find_advisor_proposal(user_email, pid)
        if found is not None:
            return found[1]
        key = (user_email, pid)
        cached = proposal_cache.get(key)
        if cached is not None:
            proposal_cache.move_to_end(key)
            return dict(cached)
        return None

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

        if is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request):
            email = cfg.dev_bypass_email
            role = cfg.role_for_email(email) or "admin"
            touch_activity(cfg.activity_file, data_dir=cfg.data_dir)
            return {"email": email, "name": email.split("@")[0], "role": role}

        raise HTTPException(status_code=401, detail="Sign in required.")

    def _capabilities_for_user(user: dict[str, Any]) -> dict[str, Any]:
        role = str(user.get("role") or "member")
        return {
            "google_places_configured": cfg.google_places_configured,
            "gemini_configured": bool(cfg.gemini_api_key),
            "admin_subscription_active": role == "admin" and cfg.admin_auth_mode != "api_key",
            "place_categories": list(PLACE_CATEGORIES),
            "event_categories": list(EVENT_CATEGORIES),
            "ratings": list(VALID_RATINGS),
        }

    def _check_usage_budget(user: dict[str, str]) -> None:
        limits = cfg.effective_limits()
        app_tok_lim = int(limits.get("app_monthly_token_limit") or 0)
        app_usd_lim = float(limits.get("app_monthly_usd_limit") or 0.0)
        if app_tok_lim > 0 or app_usd_lim > 0.0:
            app_u = db.get_monthly_usage(None)
            if app_tok_lim > 0 and app_u["total_tokens"] >= app_tok_lim:
                raise HTTPException(status_code=429, detail="Monthly app AI token limit reached.")
            if app_usd_lim > 0.0 and app_u["cost_usd"] >= app_usd_lim:
                raise HTTPException(status_code=429, detail="Monthly app AI spend limit reached.")
        if user.get("role") != "admin":
            mem_tok_lim = int(limits.get("member_monthly_token_limit") or 0)
            mem_usd_lim = float(limits.get("member_monthly_usd_limit") or 0.0)
            if mem_tok_lim > 0 or mem_usd_lim > 0.0:
                mem_u = db.get_monthly_usage(user["email"])
                if mem_tok_lim > 0 and mem_u["total_tokens"] >= mem_tok_lim:
                    raise HTTPException(status_code=429, detail="Monthly member AI token limit reached.")
                if mem_usd_lim > 0.0 and mem_u["cost_usd"] >= mem_usd_lim:
                    raise HTTPException(status_code=429, detail="Monthly member AI spend limit reached.")

    # ── Shared Bootstrap & Auth Boundaries (/api/bootstrap, /api/me, /api/auth/me) ──

    register_bootstrap_routes(
        app,
        app_key=cfg.app_key,
        get_current_user=current_user,
        capabilities=_capabilities_for_user,
        extra_builder=lambda user: {
            "preferences": db.get_preferences(user["email"]),
            "facets": db.get_facets(user["email"]),
        },
        suite_builder=lambda user: cfg.suite_payload(user["email"], user["role"]),
        also_auth_me=True,
        allowlist_file=cfg.allowlist_file,
        wake_origin=cfg.wake_origin,
        base_domain=cfg.base_domain,
    )

    # ── Core Shell, PWA, Health & Internal Bridge ────────────────────────────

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
        return HTMLResponse(content=rendered, headers={"Cache-Control": "no-store"})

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
                "/static/icon-maskable.svg",
                "/static/icon-192.png",
                "/static/icon-512.png",
                static_url("styles.css"),
                static_url("app.js"),
            ],
            extra_routes_js=_RADAR_SW_EXTRA_JS,
        )

    @app.post("/share-target")
    def share_target_post_fallback() -> Response:
        return Response(status_code=303, headers={"Location": "/?share_error=sw_not_ready"})

    @app.get("/share-target")
    def share_target_get_fallback() -> Response:
        return Response(status_code=303, headers={"Location": "/"})

    @app.get("/api/public-config")
    def public_config(request: Request) -> dict[str, Any]:
        return {
            "app_key": cfg.app_key,
            "app_name": cfg.app_name,
            "tagline": cfg.tagline,
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "dev_bypass_active": is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request),
        }

    @app.post("/api/auth/google")
    def auth_google(body: GoogleAuthRequest, response: Response) -> dict[str, Any]:
        try:
            profile = verifier(body.credential, cfg.google_oauth_client_id)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        role = cfg.role_for_email(profile["email"])
        if not role:
            raise HTTPException(status_code=403, detail="This Google account is not on the allowlist.")
        name = profile.get("name") or profile["email"].split("@")[0]
        token = signer.sign_session(profile["email"], profile["email"], role, name=name)
        signer.set_session_cookie(response, token, secure=cfg.secure_cookies)
        touch_activity(cfg.activity_file, data_dir=cfg.data_dir)
        return build_bootstrap_payload(
            cfg.app_key,
            profile["email"],
            is_admin=(role == "admin"),
            user_name=name,
            user_role=role,
            suite=cfg.suite_payload(profile["email"], role),
            capabilities=_capabilities_for_user({"email": profile["email"], "role": role}),
            extra={
                "preferences": db.get_preferences(profile["email"]),
                "facets": db.get_facets(profile["email"]),
            },
        )

    @app.post("/api/auth/dev")
    def auth_dev(body: DevLoginRequest, request: Request, response: Response) -> dict[str, Any]:
        if not is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request):
            raise HTTPException(status_code=403, detail="Local dev bypass is disabled.")
        email = (body.email or cfg.dev_bypass_email).strip().lower()
        role = cfg.role_for_email(email) or "admin"
        name = email.split("@")[0]
        token = signer.sign_session(email, email, role, name=name)
        signer.set_session_cookie(response, token, secure=cfg.secure_cookies)
        return build_bootstrap_payload(
            cfg.app_key,
            email,
            is_admin=(role == "admin"),
            user_name=name,
            user_role=role,
            suite=cfg.suite_payload(email, role),
            capabilities=_capabilities_for_user({"email": email, "role": role}),
            extra={
                "preferences": db.get_preferences(email),
                "facets": db.get_facets(email),
            },
        )

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, bool]:
        signer.clear_session_cookie(response, secure=cfg.secure_cookies)
        return {"ok": True}

    @app.get("/internal/context")
    def internal_context(
        request: Request,
        email: str = Query(..., min_length=3),
        today: str = Query(default=""),
    ) -> dict[str, Any]:
        verify_internal_bridge_request(request, cfg.internal_context_token)
        clean_email = email.strip().lower()
        if cfg.role_for_email(clean_email) is None:
            return build_context_envelope(cfg.app_key, found=False)
        ctx = db.build_bridge_context(clean_email, today_iso=today)
        return build_context_envelope(
            cfg.app_key,
            found=ctx["found"],
            data=ctx["data"],
            highlights=ctx["highlights"],
            scope=ctx["scope"],
        )

    # ── Now Dashboard, Facets, Preferences & Taste ───────────────────────────

    @app.get("/api/now")
    def api_now(
        user: dict[str, str] = Depends(current_user),
        today: str = Query(default=""),
        lat: float | None = Query(default=None),
        lng: float | None = Query(default=None),
        radius_miles: float = Query(default=5.0, ge=0.05, le=50.0),
    ) -> dict[str, Any]:
        return db.get_now_dashboard(
            user["email"],
            today_iso=today,
            lat=lat,
            lng=lng,
            radius_miles=radius_miles,
        )

    @app.get("/api/facets")
    def api_facets(user: dict[str, str] = Depends(current_user)) -> dict[str, Any]:
        return db.get_facets(user["email"])

    @app.get("/api/taste")
    def api_taste(user: dict[str, str] = Depends(current_user)) -> dict[str, Any]:
        summary = db.build_taste_summary(user["email"])
        return {
            **summary,
            "passed_places": db.list_places(user["email"], status="passed"),
            "passed_events": db.list_events(user["email"], status="passed"),
        }

    @app.patch("/api/preferences")
    def api_update_preferences(
        body: PreferencesUpdateRequest,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        prefs = db.update_preferences(
            user["email"],
            home_city=body.home_city,
            home_area=body.home_area,
            favorite_areas=body.favorite_areas,
            taste_notes=body.taste_notes,
        )
        return {"ok": True, "preferences": prefs, "facets": db.get_facets(user["email"])}

    # ── Places Endpoints & Google Places Autocomplete/Verify ─────────────────

    @app.get("/api/places/autocomplete")
    async def api_places_autocomplete(
        q: str = Query(..., min_length=2, max_length=140),
        city: str = Query(default=""),
        lat: float | None = Query(default=None),
        lng: float | None = Query(default=None),
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        prefs = db.get_preferences(user["email"])
        city_hint = city.strip() or prefs.get("home_city", "")
        suggestions = await asyncio.to_thread(
            autocomplete_places,
            q,
            api_key=cfg.google_places_api_key,
            city_hint=city_hint,
            lat=lat,
            lng=lng,
        )
        return {
            "ok": True,
            "suggestions": suggestions,
            "google_places_configured": cfg.google_places_configured,
        }

    @app.get("/api/places/google-details")
    async def api_places_google_details(
        place_id: str = Query(..., min_length=2, max_length=200),
        _user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        if not cfg.google_places_configured:
            raise HTTPException(status_code=503, detail="GOOGLE_PLACES_API_KEY is not configured.")
        details = await asyncio.to_thread(
            get_place_details,
            place_id,
            api_key=cfg.google_places_api_key,
        )
        if details is None:
            raise HTTPException(status_code=404, detail="Could not resolve Google Place details.")
        return {"ok": True, "details": details}

    @app.get("/api/places/reverse-geocode")
    async def api_places_reverse_geocode(
        lat: float = Query(..., ge=-90.0, le=90.0),
        lng: float = Query(..., ge=-180.0, le=180.0),
        _user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        resolved = await asyncio.to_thread(reverse_geocode_area, lat, lng)
        return {"ok": True, **resolved}

    @app.get("/api/places/nearby")
    async def api_places_nearby(
        lat: float = Query(..., ge=-90.0, le=90.0),
        lng: float = Query(..., ge=-180.0, le=180.0),
        radius_m: float = Query(default=75.0, ge=30.0, le=1500.0),
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        spots, source = await asyncio.to_thread(
            search_nearby_visitable_places,
            lat,
            lng,
            radius_m=radius_m,
            api_key=cfg.google_places_api_key,
        )
        annotated: list[dict[str, Any]] = []
        for s in spots:
            existing = db.find_matching_place(
                user["email"],
                name=str(s.get("name") or ""),
                city=str(s.get("city") or ""),
                area=str(s.get("area") or ""),
                neighborhood=str(s.get("neighborhood") or ""),
                google_place_id=str(s.get("google_place_id") or ""),
            )
            annotated.append(
                {
                    **s,
                    "already_saved": existing is not None,
                    "saved_place_id": existing["id"] if existing else "",
                    "saved_status": existing["status"] if existing else "",
                    "saved_rating": existing["rating"] if existing else "",
                }
            )
        return {
            "ok": True,
            "places": annotated,
            "source": source,
            "radius_m": radius_m,
            "google_places_configured": cfg.google_places_configured,
        }

    @app.get("/api/places")
    def api_list_places(
        user: dict[str, str] = Depends(current_user),
        status: str = Query(default="all"),
        city: str = Query(default=""),
        area: str = Query(default=""),
        neighborhood: str = Query(default=""),
        category: str = Query(default=""),
        tag: str = Query(default=""),
        rating: str = Query(default=""),
        q: str = Query(default=""),
        lat: float | None = Query(default=None),
        lng: float | None = Query(default=None),
        radius_miles: float | None = Query(default=None),
    ) -> dict[str, Any]:
        items = db.list_places(
            user["email"],
            status=status,
            city=city,
            area=area,
            neighborhood=neighborhood,
            category=category,
            tag=tag,
            rating=rating,
            q=q,
            lat=lat,
            lng=lng,
            radius_miles=radius_miles,
        )
        return {"ok": True, "places": items}

    @app.post("/api/places")
    async def api_create_place(
        body: PlaceCreateRequest,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        data = body.model_dump()
        prefs = db.get_preferences(user["email"])
        if not data["city"] and prefs.get("home_city"):
            data["city"] = prefs["home_city"]

        verification_warning = ""
        if body.verify:
            verified = await asyncio.to_thread(
                verify_place_candidate,
                data,
                api_key=cfg.google_places_api_key,
            )
            if verified.get("verified"):
                for fld in (
                    "google_place_id",
                    "address",
                    "city",
                    "area",
                    "neighborhood",
                    "lat",
                    "lng",
                    "google_maps_url",
                    "website_url",
                    "price_level",
                    "business_status",
                ):
                    if verified.get(fld) not in (None, "", "unknown") and not data.get(fld):
                        data[fld] = verified[fld]
                if verified.get("business_status") not in (None, "", "unknown"):
                    data["business_status"] = verified["business_status"]
            verification_warning = str(verified.get("verification_warning") or "")

        try:
            place, created = db.upsert_place(
                user["email"],
                name=data["name"],
                category=data["category"],
                tags=data["tags"],
                city=data["city"],
                area=data["area"],
                neighborhood=data["neighborhood"],
                address=data["address"],
                lat=data["lat"],
                lng=data["lng"],
                google_place_id=data["google_place_id"],
                google_maps_url=data["google_maps_url"],
                website_url=data["website_url"],
                price_level=data["price_level"],
                business_status=data["business_status"],
                status=data["status"],
                rating=data["rating"],
                pass_reason=data["pass_reason"],
                recommended_by=data["recommended_by"],
                source=data["source"],
                description=data["description"],
                notes=data["notes"],
                log_visit_date=data["log_visit_date"],
                log_visit_note=data["log_visit_note"],
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "ok": True,
            "place": place,
            "created": created,
            "warning": verification_warning,
            "facets": db.get_facets(user["email"]),
        }

    @app.get("/api/places/{place_id}")
    def api_get_place(
        place_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        place = db.get_place(user["email"], place_id, include_visits=True)
        if place is None:
            raise HTTPException(status_code=404, detail="Place not found.")
        linked_events = db.list_events(user["email"], place_id=place_id, window="all")
        return {"ok": True, "place": place, "events": linked_events}

    @app.patch("/api/places/{place_id}")
    def api_update_place(
        place_id: str,
        body: PlaceUpdateRequest,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        patch = body.model_dump(exclude_unset=True)
        try:
            updated = db.update_place(user["email"], place_id, patch)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Place not found.")
        return {"ok": True, "place": updated, "facets": db.get_facets(user["email"])}

    @app.delete("/api/places/{place_id}")
    def api_delete_place(
        place_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        deleted = db.delete_place(user["email"], place_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Place not found.")
        return {"ok": True, "deleted": True, "facets": db.get_facets(user["email"])}

    @app.post("/api/places/{place_id}/verify")
    async def api_verify_place(
        place_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        existing = db.get_place(user["email"], place_id, include_visits=True)
        if existing is None:
            raise HTTPException(status_code=404, detail="Place not found.")
        verified = await asyncio.to_thread(
            verify_place_candidate,
            existing,
            api_key=cfg.google_places_api_key,
        )
        patch: dict[str, Any] = {}
        for fld in (
            "google_place_id",
            "address",
            "city",
            "area",
            "neighborhood",
            "lat",
            "lng",
            "google_maps_url",
            "website_url",
            "price_level",
            "business_status",
        ):
            val = verified.get(fld)
            if val not in (None, "", "unknown"):
                patch[fld] = val
        updated = db.update_place(user["email"], place_id, patch) if patch else existing
        return {
            "ok": True,
            "place": updated,
            "verified": bool(verified.get("verified")),
            "source": str(verified.get("verification_source") or "unverified"),
            "warning": str(verified.get("verification_warning") or ""),
        }

    @app.post("/api/places/{place_id}/visits")
    def api_add_place_visit(
        place_id: str,
        body: PlaceVisitCreateRequest,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        res = db.add_place_visit(
            user["email"],
            place_id,
            visited_on=body.visited_on,
            notes=body.notes,
            rating=body.rating,
        )
        if res is None:
            raise HTTPException(status_code=404, detail="Place not found.")
        place, visit = res
        return {"ok": True, "place": place, "visit": visit}

    @app.delete("/api/places/{place_id}/visits/{visit_id}")
    def api_delete_place_visit(
        place_id: str,
        visit_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        place = db.delete_place_visit(user["email"], place_id, visit_id)
        if place is None:
            raise HTTPException(status_code=404, detail="Place not found.")
        return {"ok": True, "place": place}

    # ── Events Endpoints & .ics Export ───────────────────────────────────────

    @app.get("/api/events")
    def api_list_events(
        user: dict[str, str] = Depends(current_user),
        status: str = Query(default="all"),
        window: str = Query(default="active"),
        month: str = Query(default=""),
        city: str = Query(default=""),
        area: str = Query(default=""),
        neighborhood: str = Query(default=""),
        category: str = Query(default=""),
        tag: str = Query(default=""),
        rating: str = Query(default=""),
        place_id: str = Query(default=""),
        q: str = Query(default=""),
        lat: float | None = Query(default=None),
        lng: float | None = Query(default=None),
        radius_miles: float | None = Query(default=None),
        today: str = Query(default=""),
    ) -> dict[str, Any]:
        items = db.list_events(
            user["email"],
            status=status,
            window=window,
            month=month,
            city=city,
            area=area,
            neighborhood=neighborhood,
            category=category,
            tag=tag,
            rating=rating,
            place_id=place_id,
            q=q,
            lat=lat,
            lng=lng,
            radius_miles=radius_miles,
            today_iso=today,
        )
        return {"ok": True, "events": items}

    @app.post("/api/events")
    def api_create_event(
        body: EventCreateRequest,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        prefs = db.get_preferences(user["email"])
        city = body.city or prefs.get("home_city", "")
        linked_place_id = body.place_id or ""
        saved_venue = None
        if body.also_save_venue and body.venue_name and not linked_place_id:
            saved_venue, _ = db.upsert_place(
                user["email"],
                name=body.venue_name,
                category="Venue & Theater",
                city=city,
                area=body.area,
                neighborhood=body.neighborhood,
                address=body.address,
                lat=body.lat,
                lng=body.lng,
                status="want",
                source="manual",
            )
            linked_place_id = saved_venue["id"]

        try:
            event, created = db.upsert_event(
                user["email"],
                title=body.title,
                category=body.category,
                tags=body.tags,
                place_id=linked_place_id or None,
                venue_name=body.venue_name,
                city=city,
                area=body.area,
                neighborhood=body.neighborhood,
                address=body.address,
                lat=body.lat,
                lng=body.lng,
                start_date=body.start_date,
                end_date=body.end_date,
                start_time=body.start_time,
                end_time=body.end_time,
                recurrence_note=body.recurrence_note,
                ticket_deadline=body.ticket_deadline,
                ticket_url=body.ticket_url,
                info_url=body.info_url,
                cost_note=body.cost_note,
                status=body.status,
                rating=body.rating,
                recommended_by=body.recommended_by,
                source=body.source,
                description=body.description,
                notes=body.notes,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "ok": True,
            "event": event,
            "created": created,
            "saved_venue": saved_venue,
            "facets": db.get_facets(user["email"]),
        }

    @app.get("/api/events/{event_id}")
    def api_get_event(
        event_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        ev = db.get_event(user["email"], event_id)
        if ev is None:
            raise HTTPException(status_code=404, detail="Event not found.")
        return {"ok": True, "event": ev}

    @app.patch("/api/events/{event_id}")
    def api_update_event(
        event_id: str,
        body: EventUpdateRequest,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        patch = body.model_dump(exclude_unset=True)
        try:
            updated = db.update_event(user["email"], event_id, patch)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Event not found.")
        return {"ok": True, "event": updated, "facets": db.get_facets(user["email"])}

    @app.delete("/api/events/{event_id}")
    def api_delete_event(
        event_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        deleted = db.delete_event(user["email"], event_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Event not found.")
        return {"ok": True, "deleted": True, "facets": db.get_facets(user["email"])}

    @app.post("/api/events/{event_id}/save-venue")
    async def api_event_save_venue(
        event_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        ev = db.get_event(user["email"], event_id)
        if ev is None:
            raise HTTPException(status_code=404, detail="Event not found.")
        if not ev["venue_name"]:
            raise HTTPException(status_code=400, detail="Event has no venue name to save.")
        cand = await asyncio.to_thread(
            verify_place_candidate,
            {
                "name": ev["venue_name"],
                "city": ev["city"],
                "area": ev["area"],
                "neighborhood": ev["neighborhood"],
                "address": ev["address"],
            },
            api_key=cfg.google_places_api_key,
        )
        place, created = db.upsert_place(
            user["email"],
            name=cand.get("name") or ev["venue_name"],
            category=cand.get("suggested_category") or "Venue & Theater",
            city=cand.get("city") or ev["city"],
            area=cand.get("area") or ev["area"],
            neighborhood=cand.get("neighborhood") or ev["neighborhood"],
            address=cand.get("address") or ev["address"],
            lat=cand.get("lat") if cand.get("lat") is not None else ev["lat"],
            lng=cand.get("lng") if cand.get("lng") is not None else ev["lng"],
            google_place_id=cand.get("google_place_id") or "",
            google_maps_url=cand.get("google_maps_url") or "",
            website_url=cand.get("website_url") or "",
            business_status=cand.get("business_status") or "unknown",
            status="want",
            source="event_venue",
        )
        updated_event = db.update_event(user["email"], event_id, {"place_id": place["id"]})
        return {
            "ok": True,
            "place": place,
            "created": created,
            "event": updated_event,
            "facets": db.get_facets(user["email"]),
        }

    @app.get("/api/events/{event_id}/ics")
    def api_event_ics(
        event_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> PlainTextResponse:
        ev = db.get_event(user["email"], event_id)
        if ev is None:
            raise HTTPException(status_code=404, detail="Event not found.")
        ics_body = generate_event_ics(ev)
        slug = _FILENAME_SAFE_RE.sub("-", ev["title"].lower()).strip("-")[:48] or "radar-event"
        return PlainTextResponse(
            content=ics_body,
            media_type="text/calendar; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{slug}.ics"'},
        )

    # ── Multimodal Capture Autofill & Discover ───────────────────────────────

    def _extract_prompt_for_user(user: dict[str, str]) -> str:
        prefs = db.get_preferences(user["email"])
        return build_capture_extract_prompt(
            home_city=prefs.get("home_city", ""),
            home_area=prefs.get("home_area", ""),
        )

    def _extract_postprocess(raw: dict[str, Any], user: dict[str, str]) -> dict[str, Any]:
        prefs = db.get_preferences(user["email"])
        return postprocess_capture_extract(
            raw,
            settings=cfg,
            home_city=prefs.get("home_city", ""),
        )

    register_extract_endpoint(
        app,
        "/api/extract",
        schema=CAPTURE_EXTRACT_SCHEMA,
        system_prompt=_extract_prompt_for_user,
        get_current_user=current_user,
        model=lambda: cfg.fast_model,
        postprocess=_extract_postprocess,
        api_key_getter=lambda: cfg.gemini_api_key,
    )

    @app.post("/api/quick-add")
    async def api_quick_add(
        request: Request,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        """One-step multimodal AI research + Google Places verify + save (matches Picks quick-add)."""
        req_data = await _parse_quick_add_request(request)
        raw_text = req_data["text"]
        media_bytes = req_data["media_bytes"]
        if not raw_text and not media_bytes:
            raise HTTPException(
                status_code=400,
                detail="Enter a place/event name, link, details, or attach a photo/PDF first.",
            )
        _check_usage_budget(user)
        prefs = db.get_preferences(user["email"])
        hint = req_data["entity_hint"]
        if hint not in {"auto", "place", "event"}:
            hint = "auto"

        prompt = build_capture_extract_prompt(
            home_city=prefs.get("home_city", ""),
            home_area=prefs.get("home_area", ""),
            entity_hint=hint,
        )
        enriched_text = (
            await asyncio.to_thread(expand_google_maps_short_links, raw_text)
            if raw_text
            else ""
        )
        try:
            raw_extracted, usage = await asyncio.to_thread(
                extract_structured_json_with_usage,
                api_key=cfg.gemini_api_key,
                system_prompt=prompt,
                response_schema=CAPTURE_EXTRACT_SCHEMA,
                text=enriched_text,
                media_bytes=media_bytes,
                mime_type=req_data["mime_type"],
                filename=req_data["filename"],
                model=cfg.fast_model,
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        if usage:
            db.record_usage(
                user["email"],
                workflow="quick_add",
                model=cfg.fast_model,
                input_tokens=usage.get("input_tokens", 0),
                output_tokens=usage.get("output_tokens", 0),
                cached_tokens=usage.get("cached_tokens", 0),
            )

        processed = await asyncio.to_thread(
            postprocess_capture_extract,
            raw_extracted,
            settings=cfg,
            home_city=prefs.get("home_city", ""),
            entity_hint=hint,
        )
        fields = processed["fields"]
        warnings = list(processed.get("warnings") or [])
        entity_type = fields["entity_type"]
        item_name = (fields.get("name") or raw_text.splitlines()[0][:120]).strip()
        if not item_name:
            raise HTTPException(status_code=422, detail="Could not identify a place or event name.")

        req_status = req_data["status"]
        req_rating = req_data["rating"]

        if entity_type == "event":
            ev_status = req_status if req_status in {"want", "ticketed", "attended", "missed", "passed"} else "want"
            if req_status == "visited":
                ev_status = "attended"
            ev_rating = req_rating if ev_status == "attended" else ""
            saved_event, created = db.upsert_event(
                user["email"],
                title=item_name,
                category=fields.get("category") or "Exhibit & Art",
                tags=fields.get("tags_list") or [],
                venue_name=fields.get("venue_name") or "",
                city=fields.get("city") or prefs.get("home_city", ""),
                area=fields.get("area") or "",
                neighborhood=fields.get("neighborhood") or "",
                address=fields.get("address") or "",
                lat=fields.get("lat"),
                lng=fields.get("lng"),
                start_date=fields.get("start_date") or "",
                end_date=fields.get("end_date") or "",
                start_time=fields.get("start_time") or "",
                end_time=fields.get("end_time") or "",
                recurrence_note=fields.get("recurrence_note") or "",
                ticket_deadline=fields.get("ticket_deadline") or "",
                ticket_url=fields.get("ticket_url") or "",
                info_url=fields.get("info_url") or "",
                cost_note=fields.get("cost_note") or "",
                status=ev_status,
                rating=ev_rating,
                recommended_by=fields.get("recommended_by") or "",
                source="quick_add",
                description=fields.get("description") or "",
                notes=fields.get("notes") or "",
            )
            return {
                "ok": True,
                "entity_type": "event",
                "event": saved_event,
                "created": created,
                "warnings": warnings,
                "facets": db.get_facets(user["email"]),
            }

        pl_status = req_status if req_status in {"want", "visited", "passed"} else "want"
        if req_status == "attended":
            pl_status = "visited"
        pl_rating = req_rating if pl_status == "visited" else ""
        saved_place, created = db.upsert_place(
            user["email"],
            name=item_name,
            category=fields.get("category") or "Restaurant",
            tags=fields.get("tags_list") or [],
            city=fields.get("city") or prefs.get("home_city", ""),
            area=fields.get("area") or "",
            neighborhood=fields.get("neighborhood") or "",
            address=fields.get("address") or "",
            lat=fields.get("lat"),
            lng=fields.get("lng"),
            google_place_id=fields.get("google_place_id") or "",
            google_maps_url=fields.get("google_maps_url") or "",
            website_url=fields.get("website_url") or "",
            price_level=fields.get("price_level") or "",
            business_status=fields.get("business_status") or "unknown",
            status=pl_status,
            rating=pl_rating,
            recommended_by=fields.get("recommended_by") or "",
            source="quick_add",
            description=fields.get("description") or "",
            notes=fields.get("notes") or "",
        )
        return {
            "ok": True,
            "entity_type": "place",
            "place": saved_place,
            "created": created,
            "warnings": warnings,
            "facets": db.get_facets(user["email"]),
        }

    @app.post("/api/discover")
    async def api_discover(
        body: DiscoverRequest,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        kind = "event" if body.kind.strip().lower() == "event" else "place"
        if kind == "place" or body.live_web:
            _check_usage_budget(user)
        try:
            if kind == "event":
                return await asyncio.to_thread(
                    discover_events,
                    settings=cfg,
                    db=db,
                    user_email=user["email"],
                    query=body.query,
                    location=body.location,
                    city=body.city,
                    area=body.area,
                    neighborhood=body.neighborhood,
                    category=body.category,
                    window=body.window,
                    month=body.month,
                    surprise=body.surprise,
                    exclude_names=body.exclude_names,
                    live_web=body.live_web,
                    today_iso=body.today,
                )
            return await asyncio.to_thread(
                discover_places,
                settings=cfg,
                db=db,
                user_email=user["email"],
                query=body.query,
                location=body.location,
                city=body.city,
                area=body.area,
                neighborhood=body.neighborhood,
                category=body.category,
                surprise=body.surprise,
                include_saved=body.include_saved,
                exclude_names=body.exclude_names,
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.get("/api/discover/history")
    def api_discover_history(
        kind: str = Query(default=""),
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        return {"ok": True, "history": db.list_discover_history(user["email"], kind=kind)}

    # ── AI Scout Advisor Threads, SSE Stream & Proposals ─────────────────────

    @app.get("/api/advisor/threads")
    def api_list_threads(user: dict[str, str] = Depends(current_user)) -> dict[str, Any]:
        return {"ok": True, "threads": db.list_threads(user["email"])}

    @app.post("/api/advisor/threads")
    def api_create_thread(
        body: ThreadCreateRequest,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        return {"ok": True, "thread": db.create_thread(user["email"], title=body.title)}

    @app.delete("/api/advisor/threads/{thread_id}")
    def api_delete_thread(
        thread_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        deleted = db.delete_thread(user["email"], thread_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {"ok": True, "deleted": True}

    @app.get("/api/advisor/threads/{thread_id}/messages")
    def api_list_messages(
        thread_id: str,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        thread = db.get_or_create_thread(user["email"], thread_id)
        if thread["id"] != thread_id:
            raise HTTPException(status_code=404, detail="Thread not found.")
        msgs = db.list_messages(user["email"], thread_id)
        for m in msgs:
            for p in m.get("proposals") or []:
                _remember_proposal(user["email"], p)
        return {"ok": True, "thread": thread, "messages": msgs}

    @app.post("/api/advisor/cancel")
    async def api_advisor_cancel(
        body: AdvisorCancelRequest,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        scope_id = body.thread_id or "default"
        cancelled = await runner.cancel(scope_id) if hasattr(runner, "cancel") else False
        return {"ok": True, "cancelled": bool(cancelled)}

    @app.post("/api/advisor/stream")
    async def api_advisor_stream(
        body: AdvisorStreamRequest,
        user: dict[str, str] = Depends(current_user),
    ) -> StreamingResponse:
        _check_usage_budget(user)
        thread = db.get_or_create_thread(user["email"], body.thread_id or None)
        thread_id = thread["id"]
        prior_msgs = db.list_messages(user["email"], thread_id)
        msg_text = body.message.strip()
        user_msg = db.append_message(user["email"], thread_id, role="user", content=msg_text)

        workspace_dir = cfg.user_workspace_dir(user["email"])
        eff_today = body.today or today_iso_utc()
        taste_summary = db.build_taste_summary(user["email"])
        places = db.list_places(user["email"])
        events = db.list_events(user["email"], window="all", today_iso=eff_today)
        write_workspace_context(
            workspace_dir,
            data_dir=cfg.data_dir,
            taste_summary=taste_summary,
            places=places,
            events=events,
            active_tab=body.active_tab or "now",
            today_iso=eff_today,
        )

        role = user["role"]
        model = body.model.strip() or cfg.resolve_auto_model(role, "chat")
        effort = body.effort.strip() or (
            cfg.admin_default_effort if role == "admin" else cfg.member_default_effort
        )

        def _build_recovery_prompt() -> str:
            transcript = format_recovery_transcript(prior_msgs[-12:])
            return f"{transcript}\n\n{msg_text}" if transcript else msg_text

        async def _event_stream() -> AsyncIterator[str]:
            yield format_sse_event({"type": "meta", "thread": thread, "user_message": user_msg})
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
                    "active_tab": body.active_tab or "now",
                }
                if isinstance(runner, ToolboxAgentRunner):
                    stream_kwargs["fallback_prompt"] = _build_recovery_prompt

                async for ev in runner.stream_turn(**stream_kwargs):
                    if ev.get("type") == "done":
                        if ev.get("conversation_id"):
                            db.update_thread_conversation_id(
                                user["email"],
                                thread_id,
                                str(ev["conversation_id"]),
                            )
                        raw_props = list(ev.get("proposals") or [])
                        if raw_props:
                            yield format_sse_event(
                                {
                                    "type": "status",
                                    "message": "Verifying proposed places with Google Places…",
                                }
                            )
                            enriched_props = await asyncio.to_thread(
                                enrich_chat_proposals,
                                raw_props,
                                api_key=cfg.google_places_api_key,
                                db=db,
                                user_email=user["email"],
                            )
                        else:
                            enriched_props = []

                        clean_text = str(ev.get("clean_text") or ev.get("text") or "")
                        steps = list(ev.get("steps") or [])
                        used_model = str(ev.get("model") or model)
                        usage = ev.get("usage") if isinstance(ev.get("usage"), dict) else {}

                        saved_msg = db.append_message(
                            user["email"],
                            thread_id,
                            role="assistant",
                            content=clean_text,
                            proposals=enriched_props,
                            tool_trace=steps,
                            model=used_model,
                            usage=usage,
                        )
                        for p in enriched_props:
                            _remember_proposal(user["email"], p)

                        if usage:
                            db.record_usage(
                                user["email"],
                                workflow="advisor_chat",
                                model=used_model,
                                input_tokens=int(usage.get("input_tokens") or 0),
                                output_tokens=int(usage.get("output_tokens") or 0),
                                cached_tokens=int(usage.get("cached_tokens") or 0),
                            )

                        yield format_sse_event(
                            {
                                **ev,
                                "clean_text": clean_text,
                                "proposals": enriched_props,
                                "thread": db.get_or_create_thread(user["email"], thread_id),
                                "message": saved_msg,
                            }
                        )
                    else:
                        yield format_sse_event(ev)
            except Exception as exc:  # noqa: BLE001
                yield format_sse_event({"type": "error", "error": str(exc), "message": str(exc)})

        return StreamingResponse(
            _event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/advisor/apply-proposal")
    @app.post("/api/advisor/proposals/apply")
    def apply_proposal(
        body: ApplyProposalPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        lookup_id = (
            body.proposal_id
            or body.id
            or (str(body.proposal.get("id") or "") if isinstance(body.proposal, dict) else "")
        ).strip()
        stored = _load_proposal_for_user(user["email"], lookup_id) if lookup_id else None
        if stored is not None:
            envelope = stored
        elif isinstance(body.proposal, dict):
            try:
                envelope = normalize_proposal(body.proposal)
            except ProposalError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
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

        ctx = RadarProposalContext(
            user_email=user["email"],
            db=db,
            google_places_api_key=cfg.google_places_api_key,
        )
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

        ctx = RadarProposalContext(
            user_email=user["email"],
            db=db,
            google_places_api_key=cfg.google_places_api_key,
        )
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
        ctx = RadarProposalContext(
            user_email=user["email"],
            db=db,
            google_places_api_key=cfg.google_places_api_key,
        )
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

    return app


app = create_app()
