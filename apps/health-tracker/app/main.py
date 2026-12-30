"""FastAPI application factory for Health Tracker."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Response

from app.agent_runner import DockerAgyRunner, HealthAgentRunner
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import Database
from app.extractor import GeminiMedExtractor
from app.proposals import build_proposal_registry
from app.push_client import WorkerPushClient
from app.routes import ALL_ROUTERS, register_health_advisor_routes
from app.routes.deps import (
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    PushBackgroundDispatcher,
    bind_push_dispatcher,
    public_config_payload,
)
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_shell_routes,
)
from toolbox_core.auth import TokenSigner, install_origin_csrf_middleware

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

    app = FastAPI(title="Health Tracker", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)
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
        extra_sw_routes_file="sw-extra.js",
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

    def _hydrate_db_user(claims_user: dict[str, Any]) -> dict[str, Any]:
        uid = str(claims_user.get("uid") or "")
        user = db.get_user(uid) if uid else None
        if not user:
            raise HTTPException(status_code=401, detail="User not found.")
        effective_role = str(claims_user.get("role") or user["role"])
        if effective_role != user["role"]:
            user = db.upsert_user(
                email=user["email"],
                name=user["name"],
                picture=user["picture"],
                role=effective_role,
            )
        return user

    _current_user = make_current_user_dependency(
        cfg,
        signer,
        on_authenticated=_hydrate_db_user,
        allow_implicit_dev_bypass=False,
        allow_dev_bypass_session_email=True,
        revoked_status_code=403,
        enforce_queue_owner=True,
    )

    app.state.current_user = _current_user

    def _on_login(user: dict[str, Any]) -> dict[str, Any]:
        email = str(user["email"])
        return db.upsert_user(
            email=email,
            name=str(user.get("name") or email.split("@")[0]),
            picture=str(user.get("picture") or ""),
            role=str(user["role"]),
        )

    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=_current_user,
        capabilities=_capabilities_for_user,
        extra_builder=lambda _user, request: {
            "ok": True,
            "config": public_config_payload(cfg, request=request),
        },
        suite_builder=lambda user: get_suite_apps_for_user(
            email=user["email"],
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="health",
            base_domain=cfg.base_domain,
            user_role=str(user.get("role") or ""),
        ),
        on_login=_on_login,
        also_auth_me=True,
        include_dev_login=True,
        public_config_extra=lambda request: public_config_payload(cfg, request=request),
        dev_login_aliases=("/api/auth/dev-login",),
    )

    for router in ALL_ROUTERS:
        app.include_router(router)
    register_health_advisor_routes(app)

    return app


create_app = create_health_app

__all__ = ["STATIC_DIR", "create_app", "create_health_app"]
