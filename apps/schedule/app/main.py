"""FastAPI application factory for Schedule."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.routing import APIRoute

from app.agent_runner import ScheduleAgentRunner
from app.config import Settings, load_settings, make_session_signer
from app.db import ScheduleDB
from app.proposals import build_proposal_registry
from app.routes import ALL_ROUTERS
from app.routes.deps import (
    AppRuntime,
    capabilities_for_user,
    extra_bootstrap_for_user,
    suite_for_user,
)
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_shell_routes,
)
from toolbox_core.auth import check_queue_owner, install_origin_csrf_middleware

logger = logging.getLogger("schedule.main")

STATIC_DIR = Path(__file__).resolve().parent / "static"


class _CookieOnlyAuthSettings:
    """Delegate settings to ``make_current_user_dependency`` without implicit loopback auto-login."""

    dev_bypass_email: str = ""

    def __init__(self, cfg: Settings) -> None:
        self._cfg = cfg

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cfg, name)


def create_schedule_app(
    settings: Settings | None = None,
    *,
    coach_runner: Any | None = None,
    proposal_undo_window_seconds: float = 10.0,
) -> FastAPI:
    cfg = settings or load_settings()
    db = ScheduleDB(cfg.db_path)
    signer = make_session_signer(cfg.app_secret_key)
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    runner = coach_runner or ScheduleAgentRunner(cfg, proposal_registry=proposal_registry)

    app = FastAPI(title="Schedule", version="0.2.0", docs_url=None, redoc_url=None)
    install_origin_csrf_middleware(app, get_allowed_origins=lambda: [cfg.app_origin])

    register_shell_routes(
        app,
        settings=cfg,
        static_dir=STATIC_DIR,
        include_advisor=True,
        extra_precache=["/", "/manifest.json", "/static/icon.svg"],
        extra_sw_routes_js='self.__TOOLBOX_SW__.cacheableApiPaths = ["/api/board", "/api/profile", "/api/presets"];',
        auto_precache_static=True,
    )

    def _hydrate_db_user(user: dict[str, Any]) -> dict[str, Any]:
        uid = str(user.get("uid") or "")
        db_user = db.get_user(uid) if uid else None
        if not db_user:
            raise HTTPException(status_code=401, detail="User session not found.")
        live_role = cfg.role_for_email(db_user["email"])
        if not live_role:
            raise HTTPException(status_code=403, detail="This account is no longer on the allowlist.")
        if live_role != db_user["role"]:
            db_user = db.upsert_user(db_user["email"], db_user["name"], db_user["picture"], live_role)
        return db_user

    _base_current_user = make_current_user_dependency(
        _CookieOnlyAuthSettings(cfg),
        signer,
        on_authenticated=_hydrate_db_user,
    )

    def _current_user(request: Request, response: Response) -> dict[str, Any]:
        user = _base_current_user(request, response)
        check_queue_owner(request, user["id"])
        return user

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
        extra_builder=lambda user: extra_bootstrap_for_user(cfg, db, user),
        suite_builder=lambda user: suite_for_user(cfg, user),
        on_login=_on_login,
        also_auth_me=True,
        include_dev_login=True,
        root_dir=cfg.root_dir,
    )

    # Deduplicate core minimal /api/public-config so profile_router serves Schedule's full baseline payload.
    app.router.routes[:] = [
        route
        for route in app.router.routes
        if not (
            isinstance(route, APIRoute)
            and route.path == "/api/public-config"
            and "GET" in (route.methods or set())
        )
    ]

    app.state.current_user = _current_user
    app.state.runtime = AppRuntime(
        cfg=cfg,
        db=db,
        signer=signer,
        proposal_registry=proposal_registry,
        runner=runner,
    )

    for router in ALL_ROUTERS:
        app.include_router(router)

    return app


create_app = create_schedule_app

__all__ = ["STATIC_DIR", "create_app", "create_schedule_app"]
