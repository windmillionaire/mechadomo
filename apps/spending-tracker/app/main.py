"""FastAPI entrypoint for Spending Tracker (backed by toolbox_core shared routes & UI chassis)."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

from app.agent_runner import SpendingAgentRunner
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import Database
from app.duplicate_reviewer import DuplicateReviewManager, GeminiDuplicateReviewer
from app.extractor import GeminiReceiptExtractor
from app.parsers import normalize_merchant
from app.proposals import build_proposal_registry
from app.routes import AppDeps, register_spending_routers
from app.routes.deps import MAX_UPLOAD_BYTES
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_shell_routes,
)
from toolbox_core.auth import (
    TokenSigner,
    install_origin_csrf_middleware,
    is_dev_bypass_allowed,
)
from toolbox_core.bridges import BridgeHub
from toolbox_core.proposals import DEFAULT_UNDO_WINDOW_SECONDS

logger = logging.getLogger("spending_tracker.main")

STATIC_DIR = Path(__file__).resolve().parent / "static"
SESSION_COOKIE = "spending_tracker_session"
_SESSION_SALT = "spending-tracker-session-v1"

_CACHEABLE_API_PATHS: tuple[str, ...] = (
    "/api/bootstrap",
    "/api/me",
    "/api/overview",
    "/api/transactions",
    "/api/rules",
    "/api/imports",
    "/api/accounts",
    "/api/categories",
)


def create_spending_app(
    settings: Settings | None = None,
    extractor: Any | None = None,
    duplicate_reviewer: Any | None = None,
    *,
    proposal_undo_window_seconds: float = DEFAULT_UNDO_WINDOW_SECONDS,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    db.renormalize_all_users_merchant_keys(normalize_merchant)
    signer = TokenSigner(
        cfg.app_secret_key,
        cookie_name=SESSION_COOKIE,
        salt=_SESSION_SALT,
    )
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    bridge_hub = BridgeHub("spending", settings=cfg)
    runner = SpendingAgentRunner(
        cfg,
        proposal_registry=proposal_registry,
        bridge_hub=bridge_hub,
    )
    receipt_extractor = extractor if extractor is not None else GeminiReceiptExtractor(cfg)
    dup_reviewer = duplicate_reviewer if duplicate_reviewer is not None else GeminiDuplicateReviewer(cfg)
    dup_review_enabled = (duplicate_reviewer is not None) or bool(cfg.gemini_api_key.strip())
    dup_review_manager = DuplicateReviewManager(
        db,
        cfg,
        dup_reviewer,
        enabled=dup_review_enabled,
    )

    app = FastAPI(title="Spending Tracker", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = cfg
    app.state.db = db
    app.state.runner = runner
    app.state.proposal_registry = proposal_registry
    app.state.bridge_hub = bridge_hub
    app.state.extractor = receipt_extractor
    app.state.duplicate_reviewer = dup_reviewer
    app.state.duplicate_review_manager = dup_review_manager

    install_origin_csrf_middleware(app, get_allowed_origins=(cfg.spending_origin,))

    def _public_boot_config(request: Request | None = None) -> dict[str, Any]:
        dev_allowed = is_dev_bypass_allowed(
            cfg.dev_bypass_email,
            cfg.secure_cookies,
            request=request,
        )
        return {
            "app_key": cfg.app_key,
            "app_name": "Spending Tracker",
            "tagline": cfg.tagline,
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "wake_origin": cfg.wake_origin,
            "base_domain": cfg.base_domain,
            "has_wake_hub": bool(cfg.wake_origin),
            "dev_bypass_enabled": dev_allowed,
            "dev_bypass_active": dev_allowed,
            "dev_bypass_email": cfg.dev_bypass_email if dev_allowed else "",
            "categorize_model": cfg.categorize_model,
            "categorize_max_workers": cfg.categorize_max_workers,
            "portfolio_bridge_configured": bool(cfg.portfolio_bridge_url and cfg.portfolio_bridge_token),
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
        }

    def _transform_index_html(html: str, static_url: Callable[[str], str]) -> str:
        html = html.replace('href="/static/icon.svg"', f'href="{static_url("icon.svg")}"')
        html = html.replace('src="/static/icon.svg"', f'src="{static_url("icon.svg")}"')
        boot_json = json.dumps(_public_boot_config()).replace("</", "<\\/")
        return html.replace("__BOOT_CONFIG_JSON__", boot_json)

    # ── Shared Shell Routes (UI Chassis, Content-Hashed Static, PWA SW & Manifest) ──
    register_shell_routes(
        app,
        settings=cfg,
        static_dir=STATIC_DIR,
        include_advisor=True,
        extra_precache=["/", "/manifest.json"],
        sw_cacheable_api_paths=_CACHEABLE_API_PATHS,
        sw_offline_header="X-Toolbox-Offline-Cache",
        auto_precache_static=True,
        html_transform=_transform_index_html,
    )

    @app.get("/favicon.ico")
    def favicon() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "icon.svg",
            media_type="image/svg+xml",
            headers={"Cache-Control": "no-cache"},
        )

    # ── Authentication & Bootstrap ────────────────────────────────────────────
    def _hydrate_db_user(session_user: dict[str, Any]) -> dict[str, Any]:
        uid = str(session_user.get("uid") or "")
        user = db.get_user(uid) if uid else None
        if not user:
            raise HTTPException(status_code=401, detail="User record not found.")
        role = str(session_user.get("role") or user["role"])
        if user["role"] != role:
            db.update_user_role(user["id"], role)
            user["role"] = role
        return user

    get_current_user = make_current_user_dependency(
        cfg,
        signer,
        on_authenticated=_hydrate_db_user,
        allow_implicit_dev_bypass=False,
        allow_dev_bypass_session_email=True,
        revoked_status_code=403,
        enforce_queue_owner=True,
    )

    def _upsert_login_user(profile: dict[str, Any]) -> dict[str, Any]:
        email = str(profile["email"])
        return db.upsert_user(
            email=email,
            name=str(profile.get("name") or email.split("@")[0].title()),
            picture=str(profile.get("picture") or ""),
            role=str(profile["role"]),
        )

    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=get_current_user,
        on_login=_upsert_login_user,
        also_auth_me=True,
        include_dev_login=True,
        public_config_extra=lambda request: _public_boot_config(request=request),
        public_config_aliases=("/api/config",),
        dev_login_aliases=("/api/auth/dev-login",),
        suite_builder=lambda user: get_suite_apps_for_user(
            email=user["email"],
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="spending",
            base_domain=cfg.base_domain,
            user_role=str(user.get("role") or ""),
        ),
        capabilities={
            "advisor": True,
            "proposals_undo": True,
            "receipt_autofill": True,
            "categorize_swarm": True,
            "portfolio_bridge": bool(cfg.portfolio_bridge_url and cfg.portfolio_bridge_token),
            "offline_queue": True,
        },
    )

    # ── Domain Routers ────────────────────────────────────────────────────────
    deps = AppDeps(
        settings=cfg,
        db=db,
        runner=runner,
        proposal_registry=proposal_registry,
        bridge_hub=bridge_hub,
        extractor=receipt_extractor,
        duplicate_reviewer=dup_reviewer,
        duplicate_review_manager=dup_review_manager,
        get_current_user=get_current_user,
    )
    register_spending_routers(app, deps)

    return app


__all__ = [
    "MAX_UPLOAD_BYTES",
    "SESSION_COOKIE",
    "STATIC_DIR",
    "DuplicateReviewManager",
    "create_spending_app",
]
