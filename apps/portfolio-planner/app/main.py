"""FastAPI application factory for Portfolio Planner."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response

from app.agent_runner import PortfolioAgentRunner
from app.config import Settings, load_settings
from app.db import Database
from app.extractor import GeminiHoldingExtractor
from app.market_data import MarketDataService
from app.proposals import build_proposal_registry
from app.routes import (
    accounts_router,
    advisor_router,
    imports_router,
    portfolio_router,
    rebalance_whatif_router,
    system_router,
)
from app.routes.deps import (
    SESSION_COOKIE,
    SESSION_SALT,
    public_boot_config,
    suite_for_user,
)
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_shell_routes,
)
from toolbox_core.auth import TokenSigner, install_origin_csrf_middleware
from toolbox_core.bridges import BridgeHub
from toolbox_core.config import touch_activity

STATIC_DIR = Path(__file__).resolve().parent / "static"

_EXTRA_SW_ROUTES_JS = (
    'self.__TOOLBOX_SW__.cacheableApiPaths = ['
    '"/api/portfolio/overview", '
    '"/api/rebalance/plans", '
    '"/api/whatif/scenarios"'
    "];"
)


def create_portfolio_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    signer = TokenSigner(
        cfg.app_secret_key,
        cookie_name=SESSION_COOKIE,
        salt=SESSION_SALT,
    )
    market = MarketDataService(db, tiingo_api_key=cfg.tiingo_api_key)
    proposal_registry = build_proposal_registry(undo_window_seconds=10.0)
    bridge_hub = BridgeHub("portfolio", settings=cfg)
    runner = PortfolioAgentRunner(cfg, proposal_registry=proposal_registry, bridge_hub=bridge_hub)
    extractor = GeminiHoldingExtractor(cfg)

    def _hydrate_db_user(claims_user: dict[str, Any]) -> dict[str, Any]:
        uid = str(claims_user.get("uid") or "")
        user = db.get_user(uid) if uid else db.get_user_by_email(str(claims_user.get("email") or ""))
        if not user:
            raise HTTPException(status_code=401, detail="User record not found.")
        live_role = str(claims_user.get("role") or user["role"])
        if user["role"] != live_role:
            db.update_user_role(user["id"], live_role)
            user["role"] = live_role
        return user

    base_current_user = make_current_user_dependency(
        cfg,
        signer,
        on_authenticated=_hydrate_db_user,
    )

    def current_user(request: Request, response: Response) -> dict[str, Any]:
        token = request.cookies.get(SESSION_COOKIE)
        if not token:
            raise HTTPException(status_code=401, detail="Authentication required.")
        claims = signer.verify_session(token)
        if not claims:
            raise HTTPException(status_code=401, detail="Session expired. Please sign in again.")
        email = str(claims.get("email") or "").strip().lower()
        live_role = cfg.role_for_email(email)
        if not live_role:
            if cfg.dev_bypass_email and not cfg.secure_cookies and email == cfg.dev_bypass_email:
                user = _hydrate_db_user(
                    {"uid": claims.get("uid"), "email": email, "role": claims.get("role") or "admin"}
                )
                touch_activity(cfg.activity_file, data_dir=cfg.data_dir)
                return user
            signer.clear_session_cookie(response, secure=cfg.secure_cookies)
            raise HTTPException(status_code=403, detail="Access removed from allowlist.")
        return base_current_user(request, response)

    app = FastAPI(title="Portfolio Planner", version="0.1.0")
    app.state.settings = cfg
    app.state.db = db
    app.state.signer = signer
    app.state.current_user = current_user
    app.state.market = market
    app.state.proposal_registry = proposal_registry
    app.state.bridge_hub = bridge_hub
    app.state.runner = runner
    app.state.extractor = extractor

    install_origin_csrf_middleware(app, get_allowed_origins=lambda: (cfg.origin,))

    def _transform_index_html(html: str, static_url: Callable[[str], str]) -> str:
        boot_json = json.dumps(public_boot_config(cfg)).replace("</", "<\\/")
        return (
            html.replace('href="/static/icon.svg"', f'href="{static_url("icon.svg")}"')
            .replace("__BOOT_CONFIG_JSON__", boot_json)
        )

    register_shell_routes(
        app,
        settings=cfg,
        static_dir=STATIC_DIR,
        include_advisor=True,
        extra_precache=["/", "/manifest.json", "/static/icon.svg"],
        extra_sw_routes_js=_EXTRA_SW_ROUTES_JS,
        auto_precache_static=True,
        html_transform=_transform_index_html,
    )

    def _suite_builder(user: dict[str, Any]) -> dict[str, Any]:
        return suite_for_user(cfg, user)

    def _bootstrap_extra(user: dict[str, Any]) -> dict[str, Any]:
        suite = _suite_builder(user)
        return {
            "market_data_provider": market.primary_provider,
            "suite_apps": suite["suite_apps"],
            "wake_origin": suite["wake_origin"],
            "is_admin": suite["is_admin"],
        }

    def _on_login(user: dict[str, Any]) -> dict[str, Any]:
        return db.upsert_user(
            email=str(user["email"]),
            name=str(user.get("name") or str(user["email"]).split("@")[0]),
            picture=str(user.get("picture") or ""),
            role=str(user.get("role") or "member"),
        )

    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=current_user,
        capabilities={
            "advisor": True,
            "pwa": True,
            "feedback": True,
            "gemini_extract": bool(cfg.gemini_api_key),
            "market_data_provider": market.primary_provider,
        },
        extra_builder=_bootstrap_extra,
        suite_builder=_suite_builder,
        on_login=_on_login,
        also_auth_me=True,
        include_dev_login=True,
    )

    # Deduplicate /api/public-config so system_router serves Portfolio's full public_boot_config payload.
    app.router.routes = [r for r in app.router.routes if getattr(r, "path", None) != "/api/public-config"]

    app.include_router(system_router)
    app.include_router(portfolio_router)
    app.include_router(accounts_router)
    app.include_router(imports_router)
    app.include_router(rebalance_whatif_router)
    app.include_router(advisor_router)

    return app


create_app = create_portfolio_app
