"""FastAPI application factory for Health Tracker."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response

from app.agent_runner import DockerAgyRunner, HealthAgentRunner
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import Database
from app.extractor import GeminiMedExtractor
from app.proposals import build_proposal_registry
from app.push_client import WorkerPushClient
from app.routes import ALL_ROUTERS
from app.routes.deps import (
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    PushBackgroundDispatcher,
    bind_push_dispatcher,
    public_config_payload,
    touch_app_activity,
)
from app.routes.sw import HEALTH_SW_EXTRA_JS
from toolbox_core.app_routes import register_shell_routes
from toolbox_core.auth import TokenSigner, check_queue_owner, install_origin_csrf_middleware
from toolbox_core.bootstrap import register_bootstrap_routes

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_health_app(
    settings: Settings | None = None,
    runner: DockerAgyRunner | None = None,
    med_extractor: Any = None,
    push_client: Any = None,
    proposal_undo_window_seconds: float = 10.0,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    agy = runner or HealthAgentRunner(cfg, proposal_registry=proposal_registry)
    extractor = med_extractor or GeminiMedExtractor(cfg)
    push = push_client or WorkerPushClient(cfg, app_key="health")
    signer = TokenSigner(
        cfg.app_secret_key,
        cookie_name=SESSION_COOKIE,
        salt="health-tracker-session-v1",
        max_age_seconds=SESSION_MAX_AGE,
    )

    push_dispatcher = PushBackgroundDispatcher(max_workers=2)
    bind_push_dispatcher(push, push_dispatcher)

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
        push_dispatcher.reopen()
        try:
            yield
        finally:
            await asyncio.to_thread(push_dispatcher.shutdown, wait=True)

    app = FastAPI(title="Health Tracker", docs_url=None, redoc_url=None, lifespan=_lifespan)
    app.state.settings = cfg
    app.state.db = db
    app.state.runner = agy
    app.state.proposal_registry = proposal_registry
    app.state.med_extractor = extractor
    app.state.push_client = push
    app.state.push_dispatcher = push_dispatcher
    app.state.signer = signer

    install_origin_csrf_middleware(
        app,
        get_allowed_origins=lambda: (cfg.health_origin,),
        exempt_prefixes=("/internal/", "/healthz", "/share-target"),
    )

    register_shell_routes(
        app,
        settings=cfg,
        static_dir=STATIC_DIR,
        include_advisor=True,
        extra_precache=[
            "/",
            "/manifest.json",
            "/static/icon.svg",
            "/static/icon-192.png",
            "/static/icon-512.png",
            "/static/badge-96.png",
        ],
        extra_sw_routes_js=HEALTH_SW_EXTRA_JS,
        auto_precache_static=True,
    )

    @app.post("/share-target")
    def share_target_post_fallback() -> Response:
        # Normally intercepted client-side by sw.js so Android image shares work offline & while sleeping.
        # Fallback 303 prevents a 405 if a share lands before the updated Service Worker controls the page.
        return Response(status_code=303, headers={"Location": "/?share_error=sw_not_ready#tab=today"})

    @app.get("/share-target")
    def share_target_get_fallback() -> Response:
        return Response(status_code=303, headers={"Location": "/#tab=today"})

    def _capabilities_for_user(user: dict[str, Any]) -> dict[str, Any]:
        return {
            "push_configured": push.configured,
            "gemini_configured": bool(cfg.gemini_api_key),
            "admin_subscription_active": user.get("role") == "admin" and cfg.admin_auth_mode != "api_key",
        }

    def _current_user(request: Request) -> dict[str, Any]:
        token = request.cookies.get(SESSION_COOKIE, "")
        if not token:
            raise HTTPException(status_code=401, detail="Not authenticated.")
        data = signer.verify_session(token)
        if not data:
            raise HTTPException(status_code=401, detail="Session expired.")
        user = db.get_user(str(data["uid"]))
        if not user:
            raise HTTPException(status_code=401, detail="User not found.")
        live_role = cfg.role_for_email(user["email"])
        if not live_role and not (cfg.dev_bypass_email and user["email"] == cfg.dev_bypass_email):
            raise HTTPException(status_code=403, detail="Account removed from allowlist.")
        effective_role = live_role or "admin"
        if effective_role != user["role"]:
            user = db.upsert_user(
                email=user["email"],
                name=user["name"],
                picture=user["picture"],
                role=effective_role,
            )
        touch_app_activity(cfg)
        check_queue_owner(request, user["id"])
        return user

    app.state.current_user = _current_user

    register_bootstrap_routes(
        app,
        app_key="health",
        get_current_user=_current_user,
        capabilities=_capabilities_for_user,
        extra_builder=lambda _user: {"config": public_config_payload(cfg)},
        suite_builder=lambda user: get_suite_apps_for_user(
            email=user["email"],
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="health",
            base_domain=cfg.base_domain,
            user_role=str(user.get("role") or ""),
        ),
        also_auth_me=True,
        allowlist_file=cfg.allowlist_file,
        wake_origin=cfg.wake_origin,
        base_domain=cfg.base_domain,
    )

    for router in ALL_ROUTERS:
        app.include_router(router)

    return app


create_app = create_health_app

__all__ = ["STATIC_DIR", "create_app", "create_health_app"]
