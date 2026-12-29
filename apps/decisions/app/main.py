"""FastAPI application factory for Decisions."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

from app.agent_runner import DecisionsAgentRunner
from app.config import Settings, load_settings
from app.db import DecisionsDB
from app.guided import GuidedAdvisor
from app.priorities_gen import GeminiPriorityGenerator
from app.proposals import build_proposal_registry
from app.routes import ALL_ROUTERS
from app.routes.deps import (
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    capabilities_for_user,
    check_usage_limits,
    extra_bootstrap_for_user,
    suite_for_user,
    touch_app_activity,
)
from app.routes.schemas import (
    DECISION_EXTRACT_SCHEMA,
    DECISION_EXTRACT_SYSTEM_PROMPT,
    postprocess_extracted_decision,
)
from toolbox_core.app_routes import register_auth_routes, register_shell_routes
from toolbox_core.auth import TokenSigner, install_origin_csrf_middleware
from toolbox_core.gemini_extract import register_extract_endpoint

STATIC_DIR = Path(__file__).resolve().parent / "static"


def _rewrite_icon_urls(rendered: str, static_url: Callable[[str], str]) -> str:
    icon_url = static_url("icon.svg")
    return rendered.replace('href="/static/icon.svg"', f'href="{icon_url}"').replace(
        'src="/static/icon.svg"',
        f'src="{icon_url}"',
    )


def create_decisions_app(
    settings: Settings | None = None,
    coach_runner: Any | None = None,
    priorities_generator: Any | None = None,
    guided_advisor: Any | None = None,
    proposal_undo_window_seconds: float = 10.0,
) -> FastAPI:
    cfg = settings or load_settings()
    db = DecisionsDB(cfg.db_path)
    signer = TokenSigner(
        cfg.app_secret_key,
        cookie_name=SESSION_COOKIE,
        salt="decisions-session-v1",
        max_age_seconds=SESSION_MAX_AGE,
    )
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    coach = coach_runner or DecisionsAgentRunner(cfg, proposal_registry=proposal_registry)
    prio_gen = priorities_generator or GeminiPriorityGenerator(cfg)
    guide = guided_advisor or GuidedAdvisor(cfg)

    app = FastAPI(title="Decisions", docs_url=None, redoc_url=None)
    app.state.settings = cfg
    app.state.db = db
    app.state.signer = signer
    app.state.proposal_registry = proposal_registry
    app.state.coach = coach
    app.state.prio_gen = prio_gen
    app.state.guide = guide

    install_origin_csrf_middleware(app, get_allowed_origins=(cfg.app_origin,))

    register_shell_routes(
        app,
        settings=cfg,
        static_dir=STATIC_DIR,
        include_advisor=True,
        extra_precache=["/", "/manifest.json", "/static/icon.svg"],
        extra_sw_routes_js=(
            'self.__TOOLBOX_SW__.cacheableApiPaths = ["/api/decisions", "/api/templates", "/api/calibration"];'
        ),
        auto_precache_static=True,
        html_transform=_rewrite_icon_urls,
    )

    @app.get("/favicon.ico")
    def favicon() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "icon.svg",
            media_type="image/svg+xml",
            headers={"Cache-Control": "no-cache"},
        )

    def _current_user(request: Request) -> dict[str, Any]:
        payload = signer.read_session_from_request(request)
        if not payload:
            raise HTTPException(status_code=401, detail="Sign in required.")
        user = db.get_user(str(payload.get("uid") or ""))
        if not user:
            raise HTTPException(status_code=401, detail="Sign in required.")
        role = cfg.role_for_email(user["email"])
        if not role:
            raise HTTPException(status_code=401, detail="Sign in required.")
        if role != user["role"]:
            user = db.upsert_user(user["email"], user["name"], user["picture"], role)
        touch_app_activity(cfg)
        return user

    app.state.current_user = _current_user

    def _on_login(user: dict[str, Any]) -> dict[str, Any]:
        return db.upsert_user(
            str(user["email"]),
            str(user.get("name") or "Local Dev"),
            str(user.get("picture") or ""),
            str(user["role"]),
        )

    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=_current_user,
        capabilities=lambda user: capabilities_for_user(cfg, user),
        extra_builder=lambda user, request: extra_bootstrap_for_user(cfg, db, user, request),
        suite_builder=lambda user: suite_for_user(cfg, user),
        on_login=_on_login,
        also_auth_me=True,
        include_dev_login=True,
    )
    # Deduplicate minimal core /api/public-config so auth_router serves Decisions' full public config payload.
    app.router.routes[:] = [
        route
        for route in app.router.routes
        if not (getattr(route, "path", None) == "/api/public-config" and "GET" in (getattr(route, "methods", None) or ()))
    ]

    def _current_user_for_extract(request: Request) -> dict[str, Any]:
        user = _current_user(request)
        check_usage_limits(db, cfg, user, "api_key")
        return user

    register_extract_endpoint(
        app,
        "/api/decisions/extract",
        schema=DECISION_EXTRACT_SCHEMA,
        system_prompt=DECISION_EXTRACT_SYSTEM_PROMPT,
        get_current_user=_current_user_for_extract,
        postprocess=postprocess_extracted_decision,
        api_key_getter=lambda: cfg.gemini_api_key,
    )

    for router in ALL_ROUTERS:
        app.include_router(router)

    return app


create_app = create_decisions_app

__all__ = ["STATIC_DIR", "create_app", "create_decisions_app"]
