"""FastAPI application factory for Giving Planner."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.routing import APIRoute

from app.agent_runner import GivingAgentRunner
from app.config import Settings, load_settings
from app.db import Database
from app.portfolio_bridge import build_bridge_hub
from app.proposals import build_proposal_registry
from app.routes import ALL_ROUTERS, register_giving_advisor_routes
from app.routes.deps import (
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    SESSION_SALT,
    public_boot_config,
    suite_for_user,
    user_bootstrap_extra,
    user_capabilities,
)
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_shell_routes,
)
from toolbox_core.auth import TokenSigner, install_origin_csrf_middleware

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

    app = FastAPI(title="Giving Planner", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = cfg
    app.state.db = db
    app.state.signer = signer
    app.state.runner = runner
    app.state.proposal_registry = proposal_registry
    app.state.bridge_hub = bridge_hub

    install_origin_csrf_middleware(app, get_allowed_origins=(cfg.giving_origin,))

    def _inject_boot(rendered: str, _static_url: Callable[[str], str]) -> str:
        boot_json = json.dumps(public_boot_config(cfg)).replace("</", "<\\/")
        return rendered.replace("__BOOT_CONFIG_JSON__", boot_json)

    register_shell_routes(
        app,
        settings=cfg,
        static_dir=STATIC_DIR,
        include_advisor=True,
        extra_precache=["/", "/manifest.json", "/static/icon.svg"],
        extra_sw_routes_file="sw-extra.js",
        auto_precache_static=True,
        html_transform=_inject_boot,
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

    def _hydrate_db_user(claims_user: dict[str, Any]) -> dict[str, Any]:
        uid = str(claims_user.get("uid") or "")
        user = db.get_user(uid) if uid else None
        if not user:
            raise HTTPException(status_code=401, detail="User not found.")
        role = str(claims_user.get("role") or user.get("role") or "member")
        if role != user.get("role"):
            user = db.upsert_user(
                email=user["email"],
                name=user.get("name", ""),
                picture=user.get("picture", ""),
                role=role,
            )
        return user

    _current_user = make_current_user_dependency(
        cfg,
        signer,
        on_authenticated=_hydrate_db_user,
        allow_implicit_dev_bypass=False,
        allow_dev_bypass_session_email=True,
        revoked_status_code=403,
    )

    app.state.current_user = _current_user

    def _on_login(user: dict[str, Any]) -> dict[str, Any]:
        return db.upsert_user(
            email=str(user["email"]),
            name=str(user.get("name") or "Local Developer"),
            picture=str(user.get("picture") or ""),
            role=str(user["role"]),
        )

    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=_current_user,
        capabilities=lambda user: user_capabilities(cfg, user),
        extra_builder=lambda user: user_bootstrap_extra(cfg, db, user),
        suite_builder=lambda user: suite_for_user(cfg, user),
        on_login=_on_login,
        also_auth_me=True,
        include_dev_login=True,
        public_config_extra=lambda request: public_boot_config(cfg, request=request),
        public_config_aliases=("/api/config",),
        dev_login_aliases=("/api/auth/dev-login",),
    )

    register_giving_advisor_routes(
        app,
        cfg=cfg,
        db=db,
        proposal_registry=proposal_registry,
        bridge_hub=bridge_hub,
        get_current_user_dep=_current_user,
    )

    for router in ALL_ROUTERS:
        app.include_router(router)

    return app


create_app = create_giving_app

__all__ = ["STATIC_DIR", "create_app", "create_giving_app"]
