"""FastAPI application factory for Picks (backed by toolbox_core shared UI chassis & agent kernel)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_shell_routes,
)
from toolbox_core.auth import TokenSigner, install_origin_csrf_middleware
from toolbox_core.csp import CSPPolicy
from toolbox_core.runtime import detect_git_release, init_sentry
from toolbox_core.ui import _get_dir_version_hash

from app.agent_runner import PicksAgentRunner
from app.config import Settings, load_settings
from app.db import PicksDB
from app.proposals import build_proposal_registry
from app.routes import ALL_ROUTERS, register_picks_advisor_routes
from app.sync_hooks import ExternalSyncManager

STATIC_DIR = Path(__file__).resolve().parent / "static"


def get_app_static_hash() -> str:
    """Deterministic 12-char SHA-256 content hash over ``apps/picks/app/static/`` (zero manual ?v=N)."""
    return _get_dir_version_hash(STATIC_DIR)


def create_app(
    *,
    settings: Settings | None = None,
    google_verifier: Callable[[str, str], dict[str, str]] | None = None,
    sync_debounce_seconds: float = 5.0,
    proposal_undo_window_seconds: float = 10.0,
    agent_runner: ToolboxAgentRunner | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    cfg.validate_runtime()
    db = PicksDB(cfg.db_path)
    sync_mgr = ExternalSyncManager(cfg.data_dir, db, debounce_seconds=sync_debounce_seconds)
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    runner: ToolboxAgentRunner = agent_runner or PicksAgentRunner(
        cfg,
        proposal_registry=proposal_registry,
    )

    if cfg.sentry_backend_dsn:
        init_sentry(
            cfg.sentry_backend_dsn,
            environment=cfg.sentry_environment,
            release=detect_git_release(cfg.app_key, Path(__file__).resolve().parents[1]),
        )

    signer = TokenSigner(
        cfg.app_secret_key,
        cookie_name=f"{cfg.app_key}_session",
        salt=f"{cfg.app_key}-session-v1",
    )
    current_user = make_current_user_dependency(cfg, signer)

    app = FastAPI(title=cfg.app_name, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = cfg
    app.state.db = db
    app.state.sync_mgr = sync_mgr
    app.state.runner = runner
    app.state.proposal_registry = proposal_registry
    app.state.current_user = current_user

    install_origin_csrf_middleware(
        app,
        get_allowed_origins=[cfg.origin],
        exempt_prefixes=("/healthz",),
    )

    picks_csp = CSPPolicy(img_src=("https:",))

    register_shell_routes(
        app,
        settings=cfg,
        static_dir=STATIC_DIR,
        include_advisor=True,
        extra_precache=["/", "/manifest.json", "/static/icon.svg"],
        sw_cacheable_api_paths=["/api/taste", "/api/library", "/api/trails"],
        auto_precache_static=True,
        csp_policy=picks_csp,
    )

    def _capabilities_for_user(user: dict[str, Any]) -> dict[str, Any]:
        role = str(user.get("role") or "member")
        return {
            "tmdb_configured": cfg.tmdb_configured,
            "gemini_configured": bool(cfg.gemini_api_key),
            "admin_subscription_active": role == "admin" and cfg.admin_auth_mode != "api_key",
        }

    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=current_user,
        google_verifier=google_verifier,
        capabilities=_capabilities_for_user,
        extra_builder=lambda user: {"sync": sync_mgr.get_status(user["email"])},
        suite_builder=lambda user: cfg.suite_payload(user["email"], user["role"]),
        also_auth_me=True,
        include_dev_login=True,
    )

    register_picks_advisor_routes(
        app,
        cfg=cfg,
        db=db,
        sync_mgr=sync_mgr,
        runner=runner,
        proposal_registry=proposal_registry,
        get_current_user_dep=current_user,
    )

    for router in ALL_ROUTERS:
        app.include_router(router)

    return app


__all__ = [
    "STATIC_DIR",
    "create_app",
    "get_app_static_hash",
]
