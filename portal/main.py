from __future__ import annotations

import json
import logging
import math
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from portal.auth import (
    SESSION_COOKIE,
    AuthError,
    SessionSigner,
    verify_google_credential,
    verify_sync_token,
)
from portal.config import Settings, load_portal_catalog, load_settings
from portal.feedback_store import (
    INTERNAL_ADMIN_NOTES_MAX_LEN,
    FeedbackStore,
    FeedbackValidationError,
)
from portal.store import AppConfigStore, ConfigSnapshot, ConfigValidationError, ConflictError, _compute_etag
from portal.vm import GCEVMController, VMController, probe_health_urls
from toolbox_core.auth import (
    GOOGLE_REDIRECT_AUTH_PATH,
    parse_google_redirect_credential,
    render_auth_redirect_error_html,
)
from toolbox_core.auth import AuthError as CoreAuthError
from toolbox_core.csp import CSPPolicy, build_csp_header
from toolbox_core.ratelimit import SlidingWindowRateLimiter, extract_client_ip
from toolbox_core.runtime import install_gzip_middleware
from toolbox_core.sample_workspace import (
    DEFAULT_SAMPLE_LAUNCH_TTL_SEC,
    VALID_SAMPLE_ROLES,
    SampleLaunchError,
    derive_sample_launch_key,
    sign_sample_launch_ticket,
)
from toolbox_core.ui import (
    collect_modulepreload_urls,
    mount_app_static,
    mount_toolbox_ui,
    rewrite_static_asset_attrs,
    sw_response,
    toolbox_modulepreload_tags,
    toolbox_ui_head_tags,
)

logger = logging.getLogger("wake_hub.portal")

STATIC_DIR = Path(__file__).resolve().parent / "static"

PORTAL_CSP_POLICY = CSPPolicy()


def _build_portal_manifest_response(
    cfg: Settings,
    static_url: Callable[[str], str],
) -> Response:
    data = json.loads((STATIC_DIR / "manifest.json").read_text(encoding="utf-8"))
    hub_title = (cfg.hub_title or "Wake Hub").strip() or "Wake Hub"
    data["name"] = hub_title
    data["short_name"] = hub_title if len(hub_title) <= 16 else "Wake Hub"

    def _rewrite_icons(icon_list: Any) -> None:
        if not isinstance(icon_list, list):
            return
        for icon in icon_list:
            if not isinstance(icon, dict):
                continue
            src = str(icon.get("src") or "")
            if src.startswith("/static/") and not src.startswith("/static/v/"):
                icon["src"] = static_url(src.removeprefix("/static/"))

    _rewrite_icons(data.get("icons"))
    shortcuts = data.get("shortcuts")
    if isinstance(shortcuts, list):
        for shortcut in shortcuts:
            if isinstance(shortcut, dict):
                _rewrite_icons(shortcut.get("icons"))

    return Response(
        content=json.dumps(data, indent=2) + "\n",
        media_type="application/manifest+json",
        headers={
            "Cache-Control": "no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )


def _render_portal_html(
    filename: str,
    entry_script: str,
    static_url: Callable[[str], str],
) -> HTMLResponse:
    head_tags = toolbox_ui_head_tags(None, include_advisor=False, include_importmap=True)
    preload_urls = collect_modulepreload_urls(STATIC_DIR, entry_script, static_url)
    preload_tags = toolbox_modulepreload_tags(preload_urls)
    head_block = (
        f"{head_tags}\n" + "\n".join(f"  {line}" for line in preload_tags.splitlines())
        if preload_tags
        else head_tags
    )
    raw = (STATIC_DIR / filename).read_text(encoding="utf-8")
    rendered = raw.replace("<!-- TOOLBOX_UI_HEAD -->", head_block)
    rendered = rewrite_static_asset_attrs(
        rendered,
        static_dir=STATIC_DIR,
        static_url=static_url,
    )
    csp_name, csp_val = build_csp_header(PORTAL_CSP_POLICY, html_doc=rendered)
    return HTMLResponse(
        content=rendered,
        headers={
            "Cache-Control": "no-store",
            csp_name: csp_val,
        },
    )


PORTAL_EDGE_SECRET_HEADER = "X-Portal-Edge-Secret"

DEFAULT_RATE_LIMITS: dict[str, tuple[int, float]] = {
    "auth": (20, 60.0),
    "auth_global": (120, 60.0),
    "internal_auth_fail": (20, 60.0),
    "wake": (10, 60.0),
    "status": (120, 60.0),
}


class _PortalRateLimiter(SlidingWindowRateLimiter):
    """Wraps a per-subject SlidingWindowRateLimiter with isolated global-cap & lockout state.

    Keeping global safety caps in a dedicated limiter prevents high-cardinality per-IP traffic
    (e.g., distributed auth or ``/internal/*`` probes) from evicting global buckets, while
    ``reset()`` clears primary, global, and lockout state together.
    """

    def __init__(self, primary: SlidingWindowRateLimiter) -> None:
        raw_clock = getattr(primary, "_clock", None)
        resolved_clock: Callable[[], float] = raw_clock if callable(raw_clock) else time.monotonic
        super().__init__(clock=resolved_clock, max_keys=64)
        self._primary = primary
        self._global = SlidingWindowRateLimiter(clock=resolved_clock, max_keys=64)
        self._lockout_lock = threading.Lock()
        self._lockouts: dict[str, float] = {}
        self._max_lockouts = max(64, int(getattr(primary, "_max_keys", 2048)))

    def check_and_record(self, key: str, *, limit: int, window_sec: float) -> tuple[bool, int]:
        return self._primary.check_and_record(key, limit=limit, window_sec=window_sec)

    def check_and_record_global(self, key: str, *, limit: int, window_sec: float) -> tuple[bool, int]:
        return self._global.check_and_record(key, limit=limit, window_sec=window_sec)

    def blocked_retry_after(self, key: str) -> int:
        now = self._clock()
        with self._lockout_lock:
            until = self._lockouts.get(key)
            if until is None:
                return 0
            remaining = until - now
            if remaining <= 0:
                del self._lockouts[key]
                return 0
            return max(1, math.ceil(remaining))

    def mark_blocked(self, key: str, retry_after_sec: int) -> None:
        if retry_after_sec <= 0:
            return
        now = self._clock()
        with self._lockout_lock:
            if key not in self._lockouts and len(self._lockouts) >= self._max_lockouts:
                expired = [k for k, exp in self._lockouts.items() if exp <= now]
                for k in expired:
                    del self._lockouts[k]
                if len(self._lockouts) >= self._max_lockouts:
                    oldest = min(self._lockouts, key=self._lockouts.__getitem__)
                    del self._lockouts[oldest]
            self._lockouts[key] = now + retry_after_sec

    def reset(self) -> None:
        self._primary.reset()
        self._global.reset()
        with self._lockout_lock:
            self._lockouts.clear()


class GoogleAuthRequest(BaseModel):
    credential: str


class AdminConfigUpdateRequest(BaseModel):
    generation: str | None = None
    apps: dict[str, Any]


class InternalFeedbackIngestRequest(BaseModel):
    events: list[dict[str, Any]]


class FeedbackPatchRequest(BaseModel):
    app_key: str | None = None
    status: str | None = None
    severity: str | None = None
    category: str | None = None
    admin_notes: str | None = None


class FeedbackAttachmentUpload(BaseModel):
    filename: str = ""
    data_base64: str


class FeedbackCreateRequest(BaseModel):
    app_key: str = "suite"
    category: str = "ux_friction"
    severity: str = "low"
    title: str = ""
    detail: str = ""
    admin_notes: str = ""
    attachments: list[FeedbackAttachmentUpload] = Field(default_factory=list)


class FeedbackAddAttachmentsRequest(BaseModel):
    attachments: list[FeedbackAttachmentUpload] = Field(default_factory=list)


class InternalFeedbackPatchRequest(BaseModel):
    """Strictly scoped internal update payload (status + PII-scrubbed admin_notes only)."""

    model_config = ConfigDict(extra="forbid")

    status: str | None = None
    admin_notes: str | None = None


class FeedbackBulkRequest(BaseModel):
    ids: list[str]
    status: str


class SampleLaunchRequest(BaseModel):
    app_key: str
    role: str = "member"
    scenario: str = ""


def create_app(
    *,
    settings: Settings | None = None,
    store: AppConfigStore | None = None,
    feedback_store: FeedbackStore | None = None,
    vm: VMController | None = None,
    health_prober: Callable[[dict[str, str], float], dict[str, bool]] | None = None,
    google_verifier: Callable[[str, str], dict[str, str]] | None = None,
    catalog_root: Path | None = None,
    rate_limiter: SlidingWindowRateLimiter | None = None,
    rate_limits: dict[str, tuple[int, float]] | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    cfg.validate_runtime()
    resolved_catalog_root = catalog_root or cfg.catalog_root

    def _catalog_metadata() -> dict[str, dict[str, Any]]:
        return load_portal_catalog(resolved_catalog_root)

    config_store = store or AppConfigStore(
        gcs_bucket=cfg.gcs_bucket,
        gcs_object=cfg.gcs_object,
        local_path=cfg.local_config_file,
        cache_ttl_sec=cfg.config_cache_ttl_sec,
        allow_loopback_health_url=not cfg.secure_cookies,
    )
    fb_store = feedback_store or FeedbackStore(
        gcs_bucket=cfg.gcs_bucket,
        gcs_object=cfg.gcs_feedback_object,
        local_path=cfg.effective_local_feedback_file,
        cache_ttl_sec=min(cfg.config_cache_ttl_sec, 15.0),
    )
    vm_ctrl: VMController = vm or GCEVMController(cfg.vm_project, cfg.vm_zone, cfg.vm_instance)
    prober = health_prober or probe_health_urls
    verifier = google_verifier or verify_google_credential
    signer = SessionSigner(cfg.app_secret_key)
    primary_limiter = rate_limiter or SlidingWindowRateLimiter()
    limiter = _PortalRateLimiter(primary_limiter)
    effective_rate_limits = {**DEFAULT_RATE_LIMITS, **(rate_limits or {})}

    app = FastAPI(title=cfg.hub_title, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.rate_limiter = limiter
    mount_toolbox_ui(app)
    static_url = mount_app_static(app, STATIC_DIR)

    def _request_client_ip(request: Request) -> str:
        return extract_client_ip(
            request,
            proxy_mode=cfg.trusted_proxy_mode,
            shared_secret=cfg.edge_shared_secret,
            shared_secret_header=PORTAL_EDGE_SECRET_HEADER,
        )

    def _enforce_rate_limit(bucket_name: str, subject: str) -> None:
        limit, window_sec = effective_rate_limits.get(bucket_name, (0, 0.0))
        allowed, retry_after = limiter.check_and_record(
            f"{bucket_name}:{subject}",
            limit=limit,
            window_sec=window_sec,
        )
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail="Too many requests. Please try again shortly.",
                headers={"Retry-After": str(retry_after)},
            )

    def _enforce_auth_rate_limits(client_ip: str) -> None:
        global_limit, global_window = effective_rate_limits.get("auth_global", (0, 0.0))
        global_key = "auth_global:all"
        if global_limit > 0 and global_window > 0:
            blocked_for = limiter.blocked_retry_after(global_key)
            if blocked_for > 0:
                raise HTTPException(
                    status_code=429,
                    detail="Too many requests. Please try again shortly.",
                    headers={"Retry-After": str(blocked_for)},
                )
        _enforce_rate_limit("auth", client_ip)
        if global_limit > 0 and global_window > 0:
            allowed, retry_after = limiter.check_and_record_global(
                global_key,
                limit=global_limit,
                window_sec=global_window,
            )
            if not allowed:
                limiter.mark_blocked(global_key, retry_after)
                raise HTTPException(
                    status_code=429,
                    detail="Too many requests. Please try again shortly.",
                    headers={"Retry-After": str(retry_after)},
                )

    def _require_sync_token(request: Request) -> None:
        limit, window_sec = effective_rate_limits.get("internal_auth_fail", (0, 0.0))
        client_ip = _request_client_ip(request)
        key = f"internal_auth_fail:{client_ip}"
        if limit > 0 and window_sec > 0:
            blocked_for = limiter.blocked_retry_after(key)
            if blocked_for > 0:
                raise HTTPException(
                    status_code=429,
                    detail="Too many failed authentication attempts. Please try again shortly.",
                    headers={"Retry-After": str(blocked_for)},
                )
        if verify_sync_token(request.headers.get("Authorization"), cfg.sync_token):
            return
        if limit > 0 and window_sec > 0:
            allowed, retry_after = limiter.check_and_record(
                key,
                limit=limit,
                window_sec=window_sec,
            )
            if not allowed:
                limiter.mark_blocked(key, retry_after)
                raise HTTPException(
                    status_code=429,
                    detail="Too many failed authentication attempts. Please try again shortly.",
                    headers={"Retry-After": str(retry_after)},
                )
        raise HTTPException(status_code=401, detail="Invalid sync token.")

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        if (
            "content-security-policy" not in response.headers
            and "content-security-policy-report-only" not in response.headers
        ):
            csp_name, csp_val = build_csp_header(PORTAL_CSP_POLICY)
            response.headers.setdefault(csp_name, csp_val)
        return response

    install_gzip_middleware(app)

    def require_csrf(request: Request) -> None:
        if request.headers.get("X-Requested-With") == "WakeHub":
            return
        origin = (request.headers.get("Origin") or "").rstrip("/")
        allowed = {cfg.public_origin}
        if not cfg.secure_cookies:
            allowed.update({"http://127.0.0.1:8080", "http://localhost:8080"})
        if origin and origin in allowed:
            return
        raise HTTPException(status_code=403, detail="Missing required request origin header.")

    def _is_authorized(email: str, snap: ConfigSnapshot) -> bool:
        return cfg.is_super_admin(email) or snap.is_user_in_any_app(email)

    def _session_payload(user: dict[str, str], snap: ConfigSnapshot) -> dict[str, Any]:
        is_super = cfg.is_super_admin(user["email"])
        catalog_apps = _catalog_metadata()
        payload: dict[str, Any] = {
            "user": user,
            "is_super_admin": is_super,
            "apps": snap.apps_for_user(user["email"]),
            "catalog_apps": catalog_apps,
            "accents": catalog_apps,
        }
        if is_super:
            payload["all_apps"] = [
                {
                    "key": key,
                    "name": entry["name"],
                    "description": entry["description"],
                    "url": entry["url"],
                }
                for key, entry in snap.apps.items()
            ]
            try:
                payload["feedback_counts"] = fb_store.summary_counts()
            except Exception:
                logger.exception("Failed to read feedback summary counts")
                payload["feedback_counts"] = {
                    "new": 0,
                    "open": 0,
                    "user_requests_open": 0,
                    "total": 0,
                }
        return payload

    def current_session(
        request: Request, response: Response
    ) -> tuple[dict[str, str], ConfigSnapshot]:
        snap = config_store.load()
        raw = request.cookies.get(SESSION_COOKIE)
        if raw:
            claims = signer.verify_session(raw)
            if claims and _is_authorized(claims["email"], snap):
                return claims, snap
            signer.clear_session_cookie(response, secure=cfg.secure_cookies)
        if not cfg.secure_cookies and cfg.dev_bypass_email:
            email = cfg.dev_bypass_email
            if _is_authorized(email, snap):
                return {"email": email, "name": email.split("@")[0], "picture": ""}, snap
        raise HTTPException(status_code=401, detail="Sign in required.")

    def require_super_admin(
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(current_session),
    ) -> tuple[dict[str, str], ConfigSnapshot]:
        user, snap = session
        if not cfg.is_super_admin(user["email"]):
            raise HTTPException(status_code=403, detail="Super-admin access required.")
        return user, snap

    @app.get("/healthz")
    @app.get("/api/health")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> Response:
        return Response(
            content=(STATIC_DIR / "icon.svg").read_bytes(),
            media_type="image/svg+xml",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    @app.get("/manifest.json", include_in_schema=False)
    def manifest() -> Response:
        return _build_portal_manifest_response(cfg, static_url)

    @app.get("/sw.js", include_in_schema=False)
    def service_worker() -> Response:
        return sw_response(
            "wake-hub",
            app_static_dir=STATIC_DIR,
            extra_precache=[
                "/",
                "/feedback",
                "/admin",
                "/manifest.json",
            ],
            extra_sw_routes_file="sw-extra.js",
            static_url=static_url,
            auto_precache_static=True,
        )

    @app.post("/share-target", include_in_schema=False)
    def share_target_post_fallback() -> Response:
        # Normally intercepted client-side by /sw.js so mobile shares land directly in /feedback.
        # Fallback 303 prevents a 405 if a share lands before the Service Worker controls the page.
        return Response(
            status_code=303,
            headers={"Location": "/feedback?share_error=sw_not_ready"},
        )

    @app.get("/share-target", include_in_schema=False)
    def share_target_get_fallback() -> Response:
        return Response(
            status_code=303,
            headers={"Location": "/feedback"},
        )

    @app.get("/")
    def index_page() -> HTMLResponse:
        return _render_portal_html("index.html", "app.js", static_url)

    @app.get("/admin")
    def admin_page() -> HTMLResponse:
        return _render_portal_html("admin.html", "admin.js", static_url)

    @app.get("/feedback")
    def feedback_page() -> HTMLResponse:
        return _render_portal_html("feedback.html", "feedback.js", static_url)

    @app.get("/api/public-config")
    def public_config() -> dict[str, Any]:
        catalog_apps = _catalog_metadata()
        return {
            "hub_title": cfg.hub_title,
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "catalog_apps": catalog_apps,
            "accents": catalog_apps,
        }

    @app.post("/api/auth/google", dependencies=[Depends(require_csrf)])
    def auth_google(
        body: GoogleAuthRequest,
        request: Request,
        response: Response,
    ) -> dict[str, Any]:
        _enforce_auth_rate_limits(_request_client_ip(request))
        try:
            profile = verifier(body.credential, cfg.google_oauth_client_id)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        snap = config_store.load(force_refresh=True)
        if not _is_authorized(profile["email"], snap):
            raise HTTPException(
                status_code=403, detail="This Google account is not on the allowlist."
            )

        token = signer.sign_session(profile["email"], profile["name"], profile["picture"])
        signer.set_session_cookie(response, token, secure=cfg.secure_cookies)
        return _session_payload(profile, snap)

    @app.post(GOOGLE_REDIRECT_AUTH_PATH)
    async def auth_google_redirect(request: Request) -> Response:
        try:
            _enforce_auth_rate_limits(_request_client_ip(request))
        except HTTPException as exc:
            retry_header = (exc.headers or {}).get("Retry-After") if exc.headers else None
            retry_val = int(retry_header) if retry_header and str(retry_header).isdigit() else None
            return render_auth_redirect_error_html(
                str(exc.detail or "Too many requests."),
                status_code=int(exc.status_code),
                retry_after=retry_val,
            )

        try:
            credential = await parse_google_redirect_credential(
                request,
                allowed_origins=(cfg.public_origin,) if cfg.public_origin else (),
            )
            profile = verifier(credential, cfg.google_oauth_client_id)
        except (CoreAuthError, AuthError) as exc:
            return render_auth_redirect_error_html(str(exc), status_code=403)

        snap = config_store.load(force_refresh=True)
        if not _is_authorized(profile["email"], snap):
            return render_auth_redirect_error_html(
                "This Google account is not on the allowlist.",
                status_code=403,
            )

        redirect_resp = RedirectResponse(
            url="/",
            status_code=303,
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )
        token = signer.sign_session(profile["email"], profile["name"], profile["picture"])
        signer.set_session_cookie(redirect_resp, token, secure=cfg.secure_cookies)
        redirect_resp.delete_cookie("g_csrf_token", path="/")
        return redirect_resp

    @app.post("/api/auth/logout", dependencies=[Depends(require_csrf)])
    def auth_logout(response: Response) -> dict[str, bool]:
        signer.clear_session_cookie(response, secure=cfg.secure_cookies)
        return {"ok": True}

    @app.get("/api/me")
    def api_me(
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(current_session),
    ) -> dict[str, Any]:
        user, snap = session
        return _session_payload(user, snap)

    @app.get("/api/status")
    def api_status(
        request: Request,
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(current_session),
    ) -> dict[str, Any]:
        user, snap = session
        _enforce_rate_limit("status", f"{user['email']}:{_request_client_ip(request)}")
        is_super = cfg.is_super_admin(user["email"])
        try:
            vm_status = vm_ctrl.get_status()
        except Exception as exc:
            logger.exception("Failed to check VM status")
            raise HTTPException(status_code=502, detail="Unable to query VM status.") from exc

        if is_super:
            target_keys = list(snap.apps.keys())
        else:
            target_keys = [item["key"] for item in snap.apps_for_user(user["email"])]

        health_map: dict[str, dict[str, bool]] = {key: {"healthy": False} for key in target_keys}
        if vm_status == "RUNNING" and target_keys:
            urls = {key: snap.apps[key]["health_url"] for key in target_keys}
            results = prober(urls, cfg.health_probe_timeout_sec)
            for key, ok in results.items():
                health_map[key] = {"healthy": bool(ok)}

        return {"vm_status": vm_status, "apps": health_map}

    @app.post("/api/wake", dependencies=[Depends(require_csrf)])
    def api_wake(
        request: Request,
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(current_session),
    ) -> dict[str, str]:
        user, _snap = session
        _enforce_rate_limit("wake", f"{user['email']}:{_request_client_ip(request)}")
        try:
            vm_status = vm_ctrl.start()
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Failed to start VM")
            raise HTTPException(status_code=502, detail="Unable to start VM.") from exc
        return {"vm_status": vm_status}

    @app.post("/api/sample-launch", dependencies=[Depends(require_csrf)])
    def api_sample_launch(
        body: SampleLaunchRequest,
        request: Request,
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(require_super_admin),
    ) -> dict[str, Any]:
        user, _ = session
        _enforce_rate_limit("auth", f"sample:{user['email']}:{_request_client_ip(request)}")
        snap = config_store.load(force_refresh=True)
        app_key = (body.app_key or "").strip().lower()
        app_entry = snap.apps.get(app_key)
        if not app_entry:
            raise HTTPException(status_code=404, detail=f"App {app_key!r} is not configured.")
        role = (body.role or "member").strip().lower()
        if role not in VALID_SAMPLE_ROLES:
            raise HTTPException(status_code=400, detail="Role must be 'member' or 'admin'.")
        launch_key = derive_sample_launch_key(cfg.sync_token)
        if not launch_key:
            raise HTTPException(
                status_code=503,
                detail="Wake Hub SYNC_TOKEN is not configured for sample workspace handoff.",
            )
        scenario = (body.scenario or "").strip().lower()
        try:
            ticket = sign_sample_launch_ticket(
                launch_key,
                app_key=app_key,
                actor_email=user["email"],
                actor_name=user.get("name") or "",
                role=role,
                scenario=scenario,
            )
        except SampleLaunchError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        app_url = str(app_entry["url"]).rstrip("/")
        return {
            "ok": True,
            "app_key": app_key,
            "role": role,
            "scenario": scenario,
            "launch_url": f"{app_url}/api/auth/sample-launch?ticket={ticket}",
            "expires_in": DEFAULT_SAMPLE_LAUNCH_TTL_SEC,
        }

    @app.get("/api/admin/config")
    def admin_get_config(
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(require_super_admin),
    ) -> dict[str, Any]:
        _user, _ = session
        snap = config_store.load(force_refresh=True)
        catalog_apps = _catalog_metadata()
        return {
            "version": snap.doc.get("version", 1),
            "updated_at": snap.doc.get("updated_at", ""),
            "updated_by": snap.doc.get("updated_by", ""),
            "generation": snap.generation,
            "super_admins": sorted(cfg.super_admin_emails),
            "apps": snap.apps,
            "catalog_apps": catalog_apps,
            "accents": catalog_apps,
        }

    @app.get("/api/admin/apps")
    def admin_list_apps(
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(require_super_admin),
    ) -> dict[str, Any]:
        _user, _ = session
        snap = config_store.load(force_refresh=True)
        catalog_apps = _catalog_metadata()
        return {
            "apps": snap.apps,
            "catalog_apps": catalog_apps,
            "accents": catalog_apps,
        }

    @app.put("/api/admin/config", dependencies=[Depends(require_csrf)])
    def admin_put_config(
        body: AdminConfigUpdateRequest,
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(require_super_admin),
    ) -> dict[str, Any]:
        user, _ = session
        try:
            snap = config_store.save(
                apps=body.apps,
                updated_by=user["email"],
                expected_generation=body.generation,
                allow_loopback_health_url=not cfg.secure_cookies,
            )
        except ConfigValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        catalog_apps = _catalog_metadata()
        return {
            "version": snap.doc.get("version", 1),
            "updated_at": snap.doc.get("updated_at", ""),
            "updated_by": snap.doc.get("updated_by", ""),
            "generation": snap.generation,
            "super_admins": sorted(cfg.super_admin_emails),
            "apps": snap.apps,
            "catalog_apps": catalog_apps,
            "accents": catalog_apps,
        }

    @app.get("/internal/allowlists", dependencies=[Depends(_require_sync_token)])
    def internal_allowlists(request: Request, response: Response) -> Any:
        snap = config_store.load(force_refresh=True)
        payload = snap.allowlists_payload()
        payload["super_admins"] = sorted(cfg.super_admin_emails)
        # Hash the served payload (not the stored doc) so payload-shape upgrades
        # (e.g. adding display names or super_admins) invalidate host caches without a config edit.
        sync_etag = _compute_etag(payload)
        if request.headers.get("If-None-Match") == sync_etag:
            return Response(status_code=304, headers={"ETag": sync_etag})
        response.headers["ETag"] = sync_etag
        response.headers["Cache-Control"] = "no-store"
        return payload

    @app.post("/internal/feedback", dependencies=[Depends(_require_sync_token)])
    def internal_ingest_feedback(
        body: InternalFeedbackIngestRequest,
    ) -> dict[str, Any]:
        rejections: list[dict[str, Any]] = []
        try:
            counts = fb_store.ingest_batch(body.events, rejections=rejections)
        except FeedbackValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, **counts, **({"rejections": rejections} if rejections else {})}

    @app.get("/internal/feedback", dependencies=[Depends(_require_sync_token)])
    def internal_list_feedback(
        status: str = "",
        app_key: str = "",
        category: str = "",
        trigger: str = "",
        limit: int = 0,
    ) -> dict[str, Any]:
        items, counts = fb_store.list_items(
            status=status,
            app_key=app_key,
            category=category,
            trigger=trigger,
            limit=max(0, min(limit, 500)),
            force_refresh=True,
        )
        return {"items": items, "counts": counts}

    @app.patch("/internal/feedback/{item_id}", dependencies=[Depends(_require_sync_token)])
    def internal_patch_feedback(
        item_id: str,
        body: InternalFeedbackPatchRequest,
    ) -> dict[str, Any]:
        if body.status is None and body.admin_notes is None:
            raise HTTPException(
                status_code=400,
                detail="Specify at least one of 'status' or 'admin_notes'.",
            )
        norm_status = body.status.strip().lower() if body.status is not None else None
        try:
            updated = fb_store.update_item(
                item_id,
                status=norm_status,
                admin_notes=body.admin_notes,
                max_notes_len=INTERNAL_ADMIN_NOTES_MAX_LEN,
            )
        except FeedbackValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Feedback item not found.")
        return {"ok": True, "item": updated, "counts": fb_store.load().detailed_counts()}

    @app.get(
        "/internal/feedback/{item_id}/attachments/{attachment_id}",
        dependencies=[Depends(_require_sync_token)],
    )
    def internal_get_feedback_attachment(item_id: str, attachment_id: str) -> Response:
        found = fb_store.get_attachment(item_id, attachment_id)
        if found is None:
            raise HTTPException(status_code=404, detail="Feedback attachment not found.")
        meta, raw_bytes = found
        return Response(
            content=raw_bytes,
            media_type=meta["content_type"],
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'inline; filename="{meta["filename"]}"',
            },
        )

    @app.get("/api/admin/feedback")
    def admin_list_feedback(
        status: str = "",
        app_key: str = "",
        category: str = "",
        trigger: str = "",
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(require_super_admin),
    ) -> dict[str, Any]:
        _user, snap = session
        items, counts = fb_store.list_items(
            status=status,
            app_key=app_key,
            category=category,
            trigger=trigger,
            force_refresh=True,
        )
        catalog_apps = _catalog_metadata()
        app_names = {
            **{key: meta["name"] for key, meta in catalog_apps.items()},
            **{key: entry["name"] for key, entry in snap.apps.items()},
        }
        return {
            "items": items,
            "counts": counts,
            "app_names": app_names,
            "catalog_apps": catalog_apps,
            "accents": catalog_apps,
        }

    @app.post(
        "/api/admin/feedback",
        status_code=201,
        dependencies=[Depends(require_csrf)],
    )
    def admin_create_feedback(
        body: FeedbackCreateRequest,
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(require_super_admin),
    ) -> dict[str, Any]:
        _user, _ = session
        try:
            created = fb_store.create_item(
                app_key=body.app_key,
                category=body.category,
                severity=body.severity,
                title=body.title,
                detail=body.detail,
                admin_notes=body.admin_notes,
                attachments=[att.model_dump() for att in body.attachments],
            )
        except FeedbackValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"item": created, "counts": fb_store.load().detailed_counts()}

    @app.post(
        "/api/admin/feedback/{item_id}/attachments",
        dependencies=[Depends(require_csrf)],
    )
    def admin_add_feedback_attachments(
        item_id: str,
        body: FeedbackAddAttachmentsRequest,
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(require_super_admin),
    ) -> dict[str, Any]:
        _user, _ = session
        try:
            updated = fb_store.add_attachments(
                item_id,
                [att.model_dump() for att in body.attachments],
            )
        except FeedbackValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Feedback item not found.")
        return {"item": updated, "counts": fb_store.load().detailed_counts()}

    @app.get("/api/admin/feedback/{item_id}/attachments/{attachment_id}")
    def admin_get_feedback_attachment(
        item_id: str,
        attachment_id: str,
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(require_super_admin),
    ) -> Response:
        _user, _ = session
        found = fb_store.get_attachment(item_id, attachment_id)
        if found is None:
            raise HTTPException(status_code=404, detail="Feedback attachment not found.")
        meta, raw_bytes = found
        return Response(
            content=raw_bytes,
            media_type=meta["content_type"],
            headers={
                "Cache-Control": "private, max-age=86400, immutable",
                "Content-Disposition": f'inline; filename="{meta["filename"]}"',
            },
        )

    @app.delete(
        "/api/admin/feedback/{item_id}/attachments/{attachment_id}",
        dependencies=[Depends(require_csrf)],
    )
    def admin_delete_feedback_attachment(
        item_id: str,
        attachment_id: str,
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(require_super_admin),
    ) -> dict[str, Any]:
        _user, _ = session
        updated = fb_store.delete_attachment(item_id, attachment_id)
        if updated is None:
            raise HTTPException(status_code=404, detail="Feedback attachment not found.")
        return {"item": updated, "counts": fb_store.load().detailed_counts()}

    @app.patch("/api/admin/feedback/{item_id}", dependencies=[Depends(require_csrf)])
    def admin_patch_feedback(
        item_id: str,
        body: FeedbackPatchRequest,
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(require_super_admin),
    ) -> dict[str, Any]:
        _user, _ = session
        try:
            updated = fb_store.update_item(
                item_id,
                app_key=body.app_key,
                status=body.status,
                severity=body.severity,
                category=body.category,
                admin_notes=body.admin_notes,
            )
        except FeedbackValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Feedback item not found.")
        return {"item": updated, "counts": fb_store.load().detailed_counts()}

    @app.post("/api/admin/feedback/bulk", dependencies=[Depends(require_csrf)])
    def admin_bulk_feedback(
        body: FeedbackBulkRequest,
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(require_super_admin),
    ) -> dict[str, Any]:
        _user, _ = session
        try:
            updated = fb_store.bulk_update(body.ids, status=body.status)
        except FeedbackValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "updated": updated, "counts": fb_store.load().detailed_counts()}

    @app.delete("/api/admin/feedback/{item_id}", dependencies=[Depends(require_csrf)])
    def admin_delete_feedback(
        item_id: str,
        session: tuple[dict[str, str], ConfigSnapshot] = Depends(require_super_admin),
    ) -> dict[str, Any]:
        _user, _ = session
        removed = fb_store.delete_item(item_id)
        if not removed:
            raise HTTPException(status_code=404, detail="Feedback item not found.")
        return {"ok": True, "counts": fb_store.load().detailed_counts()}

    return app


def _build_default_app() -> FastAPI:
    return create_app()


app = _build_default_app()
