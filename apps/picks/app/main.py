"""FastAPI application factory for Picks (backed by toolbox_core shared UI chassis & agent kernel)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_settings_routes,
    register_shell_routes,
)
from toolbox_core.auth import TokenSigner, install_origin_csrf_middleware
from toolbox_core.csp import CSPPolicy
from toolbox_core.preferences import SuitePrefsDB, resolve_settings_suite_prefs_db
from toolbox_core.runtime import detect_git_release, init_sentry
from toolbox_core.shares import WorkerShareClient, register_share_routes
from toolbox_core.ui import _get_dir_version_hash

from app.agent_runner import PicksAgentRunner
from app.config import Settings, load_settings
from app.db import PicksDB
from app.db.sample_data import build_picks_sample_provider
from app.proposals import build_proposal_registry
from app.routes import ALL_ROUTERS, register_picks_advisor_routes
from app.shares import build_picks_share_handlers
from app.sync_hooks import ExternalSyncManager

STATIC_DIR = Path(__file__).resolve().parent / "static"

PICKS_APP_SETTINGS_SCHEMA: tuple[dict[str, Any], ...] = (
    {
        "key": "book_taste_notes",
        "label": "Books taste notes",
        "type": "textarea",
        "rows": 3,
        "max_length": 4000,
        "placeholder": "Pacing, genres, tone, or dealbreakers",
    },
)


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
    share_client: Any = None,
) -> FastAPI:
    cfg = settings or load_settings()
    cfg.validate_runtime()
    db = PicksDB(cfg.db_path)
    suite_prefs_db = SuitePrefsDB(resolve_settings_suite_prefs_db(cfg))
    sync_mgr = ExternalSyncManager(cfg.data_dir, db, debounce_seconds=sync_debounce_seconds)
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    runner: ToolboxAgentRunner = agent_runner or PicksAgentRunner(
        cfg,
        proposal_registry=proposal_registry,
    )
    eff_share_client = share_client or WorkerShareClient(cfg, app_key=cfg.app_key)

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
    app.state.suite_prefs_db = suite_prefs_db
    app.state.sync_mgr = sync_mgr
    app.state.runner = runner
    app.state.proposal_registry = proposal_registry
    app.state.share_client = eff_share_client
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
            "share_enabled": bool(getattr(eff_share_client, "configured", False)),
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
        suite_prefs_db=suite_prefs_db,
        sample_provider=build_picks_sample_provider(db, cfg),
    )

    def _get_picks_app_settings(user: dict[str, Any]) -> dict[str, Any]:
        return {
            "book_taste_notes": db.get_taste_notes(user["email"], "book"),
        }

    def _patch_picks_app_settings(
        user: dict[str, Any],
        values: Mapping[str, Any],
    ) -> dict[str, Any]:
        if "book_taste_notes" in values:
            raw_notes = str(values["book_taste_notes"] or "").strip()
            if len(raw_notes) > 4000:
                raise ValueError("Books taste notes must be at most 4000 characters.")
            db.set_taste_notes(user["email"], "book", raw_notes)
        return _get_picks_app_settings(user)

    def _build_picks_usage(
        user: dict[str, Any],
        month: str,
        _request: Request,
        *,
        is_admin: bool = False,
    ) -> dict[str, Any]:
        limits = cfg.effective_limits()
        me_raw = db.monthly_usage(user["email"], month=month)
        out: dict[str, Any] = {
            "supported": True,
            "me": {
                "total_tokens": me_raw["total_tokens"],
                "cost_usd": me_raw["cost_usd"],
                "calls": me_raw["calls"],
                "token_limit": limits["member_monthly_token_limit"],
                "usd_limit": limits["member_monthly_usd_limit"],
            },
            "limits": limits,
        }
        if is_admin:
            app_raw = db.monthly_usage(None, month=month)
            by_user = [
                {
                    "email": row["user_email"],
                    "total_tokens": row["total_tokens"],
                    "cost_usd": row["est_usd"],
                    "calls": row["calls"],
                }
                for row in db.monthly_usage_by_user(month=month)
            ]
            out["app"] = {
                "total_tokens": app_raw["total_tokens"],
                "cost_usd": app_raw["cost_usd"],
                "calls": app_raw["calls"],
                "token_limit": limits["app_monthly_token_limit"],
                "usd_limit": limits["app_monthly_usd_limit"],
                "by_user": by_user,
            }
        return out

    picks_card_builders, picks_preview_builders = build_picks_share_handlers(db)
    share_status_builder = register_share_routes(
        app,
        settings=cfg,
        get_current_user=current_user,
        share_client=eff_share_client,
        store=db,
        card_builders=picks_card_builders,
        preview_builders=picks_preview_builders,
        suite_prefs_db=suite_prefs_db,
    )

    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=current_user,
        suite_prefs_db=suite_prefs_db,
        share_status_builder=share_status_builder,
        app_schema=PICKS_APP_SETTINGS_SCHEMA,
        get_app_settings=_get_picks_app_settings,
        patch_app_settings=_patch_picks_app_settings,
        ai_notes_config={
            "label": "Movies taste notes",
            "placeholder": "Pacing, eras, tone, or dealbreakers",
            "max_length": 4000,
            "get": lambda user: db.get_taste_notes(user["email"], "movie"),
            "set": lambda user, notes: db.set_taste_notes(user["email"], "movie", notes),
        },
        deep_links=[
            {
                "label": "Taste Analytics",
                "description": "Rating distribution, genres, and top creators",
                "tab": "taste",
            },
            {
                "label": "Import CSV",
                "description": "Import Goodreads, Letterboxd, or library CSVs",
                "action": "import_csv",
            },
            {
                "label": "External Sync",
                "description": "Pull updates or push pending ratings",
                "tab": "taste",
                "action": "external_sync",
            },
        ],
        bridges_builder=lambda _user: {"provides": [], "consumes": []},
        usage_builder=_build_picks_usage,
        data_actions={
            "exports": [
                {"label": "Export JSON", "url": "/api/export?format=json", "format": "json"},
                {"label": "Export Books CSV", "url": "/api/export?format=csv&medium=book", "format": "csv"},
                {"label": "Export Movies CSV", "url": "/api/export?format=csv&medium=movie", "format": "csv"},
            ],
            "print": True,
            "sample": None,
            "reset": None,
        },
        custom_hooks_builder=lambda _user: sync_mgr.get_hook_status_entries(),
        allow_admin_prompt_edit=True,
    )

    register_picks_advisor_routes(
        app,
        cfg=cfg,
        db=db,
        sync_mgr=sync_mgr,
        runner=runner,
        proposal_registry=proposal_registry,
        get_current_user_dep=current_user,
        suite_prefs_db=suite_prefs_db,
    )

    for router in ALL_ROUTERS:
        app.include_router(router)

    return app


__all__ = [
    "STATIC_DIR",
    "create_app",
    "get_app_static_hash",
]
