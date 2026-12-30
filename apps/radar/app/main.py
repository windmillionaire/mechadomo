"""FastAPI application factory for Radar (backed by toolbox_core shared UI chassis & agent kernel)."""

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
from toolbox_core.gemini_extract import extract_structured_json_with_usage
from toolbox_core.runtime import detect_git_release, init_sentry
from toolbox_core.ui import _get_dir_version_hash

from app.agent_runner import RadarAgentRunner
from app.config import Settings, load_settings
from app.db import EVENT_CATEGORIES, PLACE_CATEGORIES, VALID_RATINGS, RadarDB
from app.places_verify import (
    autocomplete_places,
    expand_google_maps_short_links,
    get_place_details,
    reverse_geocode_area,
    search_nearby_visitable_places,
    verify_place_candidate,
)
from app.proposals import build_proposal_registry
from app.radar_ai import discover_events, discover_places
from app.routes import (
    ALL_ROUTERS,
    register_radar_advisor_routes,
    register_radar_extract_route,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"


def get_app_static_hash() -> str:
    return _get_dir_version_hash(STATIC_DIR)


def create_app(
    *,
    settings: Settings | None = None,
    google_verifier: Callable[[str, str], dict[str, str]] | None = None,
    proposal_undo_window_seconds: float = 10.0,
    agent_runner: ToolboxAgentRunner | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    cfg.validate_runtime()
    if cfg.sentry_backend_dsn:
        init_sentry(
            cfg.sentry_backend_dsn,
            environment=cfg.sentry_environment,
            release=detect_git_release(cfg.app_key, Path(__file__).resolve().parents[1]),
        )

    db = RadarDB(cfg.db_path)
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
    current_user = make_current_user_dependency(cfg, signer)

    app = FastAPI(title=cfg.app_name, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = cfg
    app.state.db = db
    app.state.runner = runner
    app.state.proposal_registry = proposal_registry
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
