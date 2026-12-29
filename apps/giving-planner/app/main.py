"""FastAPI application factory for Giving Planner."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.routing import APIRoute

from app.agent_runner import GivingAgentRunner
from app.config import Settings, load_settings
from app.db import Database
from app.portfolio_bridge import build_bridge_hub
from app.proposals import build_proposal_registry
from app.routes import ALL_ROUTERS
from app.routes.deps import (
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    SESSION_SALT,
    public_boot_config,
    suite_for_user,
    touch_app_activity,
    user_bootstrap_extra,
    user_capabilities,
)
from app.routes.sw import GIVING_SW_ROUTES_JS
from toolbox_core.app_routes import register_shell_routes
from toolbox_core.auth import TokenSigner, install_origin_csrf_middleware
from toolbox_core.bootstrap import register_bootstrap_routes

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_giving_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    signer = TokenSigner(
        cfg.app_secret_key,
        cookie_name=SESSION_COOKIE,
        salt=SESSION_SALT,
        max_age_seconds=SESSION_MAX_AGE,
    )
    proposal_registry = build_proposal_registry()
    bridge_hub = build_bridge_hub(cfg)
    runner = GivingAgentRunner(cfg, proposal_registry=proposal_registry, bridge_hub=bridge_hub)
    applied_proposals_cache: dict[tuple[str, str], dict[str, Any]] = {}

    app = FastAPI(title="Giving Planner", docs_url=None, redoc_url=None)
    app.state.settings = cfg
    app.state.db = db
    app.state.signer = signer
    app.state.runner = runner
    app.state.proposal_registry = proposal_registry
    app.state.bridge_hub = bridge_hub
    app.state.applied_proposals_cache = applied_proposals_cache

    install_origin_csrf_middleware(app, get_allowed_origins=(cfg.giving_origin,))

    def _inject_boot_and_icon(rendered: str, static_url: Callable[[str], str]) -> str:
        boot_json = json.dumps(public_boot_config(cfg)).replace("</", "<\\/")
        return rendered.replace('"/static/icon.svg"', f'"{static_url("icon.svg")}"').replace(
            "__BOOT_CONFIG_JSON__", boot_json
        )

    register_shell_routes(
        app,
        settings=cfg,
        static_dir=STATIC_DIR,
        include_advisor=True,
        extra_precache=["/", "/manifest.json", "/static/icon.svg"],
        extra_sw_routes_js=GIVING_SW_ROUTES_JS,
        auto_precache_static=True,
        html_transform=_inject_boot_and_icon,
    )

    index_route = next(
        (r for r in app.routes if isinstance(r, APIRoute) and r.path == "/"),
        None,
    )

    @app.get("/orgs/{org_id}", response_class=HTMLResponse)
    def org_dossier_page(org_id: str = "") -> HTMLResponse:
        _ = org_id
        if index_route is not None:
            return index_route.endpoint()
        return HTMLResponse(content="", status_code=404)

    @app.get("/favicon.ico")
    def favicon() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "icon.svg",
            media_type="image/svg+xml",
            headers={"Cache-Control": "no-cache"},
        )

    def _current_user(request: Request) -> dict[str, Any]:
        token = request.cookies.get(SESSION_COOKIE, "")
        if not token:
            raise HTTPException(status_code=401, detail="Not authenticated.")
        data = signer.verify_session(token)
        if not data:
            raise HTTPException(status_code=401, detail="Session expired or invalid.")
        user = db.get_user(str(data["uid"]))
        if not user:
            raise HTTPException(status_code=401, detail="User not found.")
        if not cfg.secure_cookies and cfg.dev_bypass_email and user["email"] == cfg.dev_bypass_email:
            role = "admin"
        else:
            role = cfg.role_for_email(user["email"])
            if not role:
                raise HTTPException(status_code=403, detail="Account is no longer on the allowlist.")
        if role != user.get("role"):
            user = db.upsert_user(
                email=user["email"],
                name=user.get("name", ""),
                picture=user.get("picture", ""),
                role=role,
            )
        touch_app_activity(cfg)
        return user

    app.state.current_user = _current_user

    register_bootstrap_routes(
        app,
        app_key="giving",
        get_current_user=_current_user,
        capabilities=lambda user: user_capabilities(cfg, user),
        extra_builder=lambda user: user_bootstrap_extra(cfg, db, user),
        suite_builder=lambda user: suite_for_user(cfg, user),
        also_auth_me=True,
        allowlist_file=cfg.allowlist_file,
        wake_origin=cfg.wake_origin,
        base_domain=cfg.base_domain,
    )

    for router in ALL_ROUTERS:
        app.include_router(router)

    return app


create_app = create_giving_app

__all__ = ["STATIC_DIR", "create_app", "create_giving_app"]
