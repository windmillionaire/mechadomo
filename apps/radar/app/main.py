"""FastAPI application factory for Radar (backed by toolbox_core shared UI chassis & agent kernel)."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import asynccontextmanager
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
from toolbox_core.gemini_extract import extract_structured_json_with_usage
from toolbox_core.preferences import SuitePrefsDB, resolve_settings_suite_prefs_db
from toolbox_core.push import (
    PushBackgroundDispatcher,
    WorkerPushClient,
    bind_push_dispatcher,
    register_push_routes,
)
from toolbox_core.runtime import detect_git_release, init_sentry
from toolbox_core.shares import WorkerShareClient, register_share_routes
from toolbox_core.ui import _get_dir_version_hash

from app.agent_runner import RadarAgentRunner
from app.config import Settings, load_settings
from app.db import EVENT_CATEGORIES, PLACE_CATEGORIES, VALID_RATINGS, RadarDB
from app.db.sample_data import build_radar_sample_provider
from app.places_verify import (
    autocomplete_places,
    expand_google_maps_short_links,
    get_place_details,
    reverse_geocode_area,
    search_nearby_visitable_places,
    verify_place_candidate,
)
from app.proposals import build_proposal_registry
from app.push_reminders import (
    RADAR_PUSH_SLOTS,
    build_radar_test_payload,
    schedule_radar_daily_summary,
)
from app.radar_ai import discover_events, discover_places
from app.routes import (
    ALL_ROUTERS,
    register_radar_advisor_routes,
    register_radar_extract_route,
)
from app.routes.deps import resolve_radar_tz
from app.shares import build_radar_share_handlers

logger = logging.getLogger("radar.main")

STATIC_DIR = Path(__file__).resolve().parent / "static"

RADAR_APP_SETTINGS_SCHEMA: tuple[dict[str, Any], ...] = (
    {
        "key": "default_radius_miles",
        "label": "Default Nearby radius (miles)",
        "type": "number",
        "min": 0.5,
        "max": 50,
        "step": 0.5,
        "default": 5,
        "placeholder": "5",
        "help": "Radius for saved places shown on the Now tab (0.5–50 mi).",
    },
)


def get_app_static_hash() -> str:
    return _get_dir_version_hash(STATIC_DIR)


def create_app(
    *,
    settings: Settings | None = None,
    google_verifier: Callable[[str, str], dict[str, str]] | None = None,
    proposal_undo_window_seconds: float = 10.0,
    agent_runner: ToolboxAgentRunner | None = None,
    push_client: Any = None,
    share_client: Any = None,
) -> FastAPI:
    cfg = settings or load_settings()
    cfg.validate_runtime()
    if cfg.sentry_backend_dsn:
        init_sentry(
            cfg.sentry_backend_dsn,
            environment=cfg.sentry_environment,
            release=detect_git_release(cfg.app_key, Path(__file__).resolve().parents[1]),
        )

    suite_prefs_db = SuitePrefsDB(resolve_settings_suite_prefs_db(cfg))
    db = RadarDB(cfg.db_path, suite_prefs_db=suite_prefs_db)
    signer = TokenSigner(
        cfg.app_secret_key,
        cookie_name=f"{cfg.app_key}_session",
        salt=f"{cfg.app_key}-session-v1",
    )
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    runner: ToolboxAgentRunner = agent_runner or RadarAgentRunner(
        cfg,
        proposal_registry=proposal_registry,
    )
    eff_push_client = push_client or WorkerPushClient(
        cfg,
        app_key=cfg.app_key,
        slots=RADAR_PUSH_SLOTS,
    )
    push_dispatcher = PushBackgroundDispatcher(max_workers=2, thread_name_prefix="radar-push")
    bind_push_dispatcher(eff_push_client, push_dispatcher)
    eff_share_client = share_client or WorkerShareClient(cfg, app_key=cfg.app_key)
    current_user = make_current_user_dependency(cfg, signer)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
        push_dispatcher.reopen()
        try:
            yield
        finally:
            push_dispatcher.shutdown(wait=True, timeout=5.0)

    app = FastAPI(
        title=cfg.app_name,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.db = db
    app.state.suite_prefs_db = suite_prefs_db
    app.state.runner = runner
    app.state.proposal_registry = proposal_registry
    app.state.push_client = eff_push_client
    app.state.push_dispatcher = push_dispatcher
    app.state.share_client = eff_share_client
    app.state.current_user = current_user

    # strict-origin-when-cross-origin ensures OpenStreetMap Leaflet tiles get a compliant Referer
    install_origin_csrf_middleware(
        app,
        get_allowed_origins=[cfg.origin],
        exempt_prefixes=("/internal/", "/healthz", "/share-target"),
        referrer_policy="strict-origin-when-cross-origin",
    )

    radar_csp = CSPPolicy(
        script_src=("https://cdn.jsdelivr.net",),
        style_src=("https://cdn.jsdelivr.net",),
        img_src=("https://cdn.jsdelivr.net", "https://*.tile.openstreetmap.org"),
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
            "/static/icon-maskable.svg",
            "/static/icon-192.png",
            "/static/icon-512.png",
        ],
        extra_sw_routes_file="sw-extra.js",
        auto_precache_static=True,
        csp_policy=radar_csp,
        enable_push=True,
        push_default_title=cfg.app_name,
        push_default_url="/#tab=now",
        push_default_badge="/static/icon.svg",
    )

    def _capabilities_for_user(user: dict[str, Any]) -> dict[str, Any]:
        role = str(user.get("role") or "member")
        return {
            "google_places_configured": cfg.google_places_configured,
            "gemini_configured": bool(cfg.gemini_api_key),
            "admin_subscription_active": role == "admin" and cfg.admin_auth_mode != "api_key",
            "place_categories": list(PLACE_CATEGORIES),
            "event_categories": list(EVENT_CATEGORIES),
            "ratings": list(VALID_RATINGS),
            "share_enabled": bool(getattr(eff_share_client, "configured", False)),
        }

    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=current_user,
        google_verifier=google_verifier,
        capabilities=_capabilities_for_user,
        extra_builder=lambda user: {
            "preferences": db.get_preferences(user["email"]),
            "facets": db.get_facets(user["email"]),
        },
        suite_builder=lambda user: cfg.suite_payload(user["email"], user["role"]),
        also_auth_me=True,
        suite_prefs_db=suite_prefs_db,
        sample_provider=build_radar_sample_provider(db, cfg, suite_prefs_db),
    )

    push_status_builder = register_push_routes(
        app,
        settings=cfg,
        get_current_user=current_user,
        push_client=eff_push_client,
        store=db,
        slots=RADAR_PUSH_SLOTS,
        resolve_tz=lambda req, user: resolve_radar_tz(req, user, suite_prefs_db),
        on_after_sync=lambda user, tz, _req: schedule_radar_daily_summary(
            db,
            eff_push_client,
            push_dispatcher,
            str(user["email"]),
            tz,
        ),
        build_test_payload=lambda user, tz, _req: build_radar_test_payload(
            db,
            str(user["email"]),
            tz,
        ),
        user_key_fn=lambda u: str(u["email"]).strip().lower(),
        suite_prefs_db=suite_prefs_db,
    )

    radar_card_builders, radar_preview_builders = build_radar_share_handlers(db)
    share_status_builder = register_share_routes(
        app,
        settings=cfg,
        get_current_user=current_user,
        share_client=eff_share_client,
        store=db,
        card_builders=radar_card_builders,
        preview_builders=radar_preview_builders,
        suite_prefs_db=suite_prefs_db,
    )

    def _build_radar_usage(
        user: dict[str, Any],
        month: str,
        _request: Request,
        *,
        is_admin: bool = False,
    ) -> dict[str, Any]:
        limits = cfg.effective_limits()
        me_raw = db.get_monthly_usage(user["email"], month_key=month)
        out: dict[str, Any] = {
            "supported": True,
            "me": {
                "total_tokens": me_raw["total_tokens"],
                "cost_usd": me_raw["cost_usd"],
                "calls": me_raw["events"],
                "token_limit": limits["member_monthly_token_limit"],
                "usd_limit": limits["member_monthly_usd_limit"],
            },
            "limits": limits,
        }
        if is_admin:
            app_raw = db.get_monthly_usage(None, month_key=month)
            out["app"] = {
                "total_tokens": app_raw["total_tokens"],
                "cost_usd": app_raw["cost_usd"],
                "token_limit": limits["app_monthly_token_limit"],
                "usd_limit": limits["app_monthly_usd_limit"],
                "by_user": db.get_monthly_usage_by_user(month_key=month),
            }
        return out

    def _on_suite_prefs_changed(
        user: Mapping[str, Any],
        updated_prefs: Mapping[str, Any],
        request: Request,
    ) -> None:
        email = str(user["email"]).strip().lower()
        db.update_preferences(
            email,
            home_city=str(updated_prefs.get("home_city") or ""),
            home_area=str(updated_prefs.get("home_area") or ""),
        )
        resync_fn = getattr(app.state, "_push_resync_user", None)
        if callable(resync_fn):
            try:
                resync_fn(user, request)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Radar push resync after suite settings update skipped: %s", exc)

    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=current_user,
        suite_prefs_db=suite_prefs_db,
        app_schema=RADAR_APP_SETTINGS_SCHEMA,
        ai_notes_config={
            "label": "Places & events taste notes",
            "placeholder": "Cuisines, neighborhoods, or event vibes you love",
            "max_length": 2000,
            "get": lambda user: db.get_preferences(user["email"]).get("taste_notes", ""),
            "set": lambda user, notes: db.update_preferences(user["email"], taste_notes=notes),
        },
        push_status_builder=push_status_builder,
        share_status_builder=share_status_builder,
        bridges_builder=lambda _user: {
            "provides": [
                {
                    "name": "radar_context",
                    "active": bool(cfg.internal_context_token.strip()),
                }
            ],
            "consumes": [],
        },
        usage_builder=_build_radar_usage,
        data_actions={
            "exports": [
                {"label": "Export JSON", "url": "/api/export?format=json", "format": "json"},
            ],
            "print": True,
            "sample": None,
            "reset": None,
        },
        on_suite_prefs_changed=_on_suite_prefs_changed,
        allow_admin_prompt_edit=True,
    )

    register_radar_extract_route(
        app,
        cfg=cfg,
        db=db,
        get_current_user_dep=current_user,
    )

    register_radar_advisor_routes(
        app,
        cfg=cfg,
        db=db,
        get_current_user_dep=current_user,
        proposal_registry=proposal_registry,
        suite_prefs_db=suite_prefs_db,
    )

    for router in ALL_ROUTERS:
        app.include_router(router)

    return app


app = create_app()

__all__ = [
    "STATIC_DIR",
    "app",
    "autocomplete_places",
    "create_app",
    "discover_events",
    "discover_places",
    "expand_google_maps_short_links",
    "extract_structured_json_with_usage",
    "get_app_static_hash",
    "get_place_details",
    "reverse_geocode_area",
    "search_nearby_visitable_places",
    "verify_place_candidate",
]
