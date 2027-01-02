"""FastAPI application factory for Travel Planner."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import sentry_sdk
from fastapi import FastAPI, HTTPException

from app.agent_runner import TravelAgentRunner
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import STAGES, Database
from app.db.sample_data import build_travel_sample_provider
from app.events import TripEventHub
from app.extractor import GeminiBookingExtractor
from app.routes import (
    admin_router,
    artifacts_router,
    decisions_router,
    register_travel_shell_routes,
    schedule_router,
    trips_router,
    turns_router,
    uploads_router,
)
from app.routes.deps import (
    ADMIN_MODELS,
    MEMBER_MODELS,
    SESSION_COOKIE,
    SESSION_SALT,
)
from app.templates import list_templates_metadata
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_settings_routes,
)
from toolbox_core.auth import TokenSigner, install_origin_csrf_middleware
from toolbox_core.memory import MemoryBridgeClient, register_memory_routes
from toolbox_core.preferences import SuitePrefsDB

__all__ = [
    "ADMIN_MODELS",
    "MEMBER_MODELS",
    "SESSION_COOKIE",
    "SESSION_SALT",
    "create_app",
    "create_travel_app",
]


def create_travel_app(
    settings: Settings | None = None,
    runner: Any | None = None,
    extractor: Any | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    suite_prefs_db = SuitePrefsDB(cfg.resolve_suite_prefs_db())
    signer = TokenSigner(
        cfg.app_secret_key,
        cookie_name=SESSION_COOKIE,
        salt=SESSION_SALT,
    )
    agent_runner = runner or TravelAgentRunner(cfg)
    booking_extractor = extractor or GeminiBookingExtractor(cfg)
    event_hub = TripEventHub()

    app = FastAPI(title="Travel Planner", docs_url=None, redoc_url=None, openapi_url=None)
    static_dir = Path(__file__).resolve().parent / "static"
    static_dir.mkdir(parents=True, exist_ok=True)

    app.state.settings = cfg
    app.state.db = db
    app.state.suite_prefs_db = suite_prefs_db
    app.state.signer = signer
    app.state.runner = agent_runner
    app.state.extractor = booking_extractor
    app.state.event_hub = event_hub
    mem_client = MemoryBridgeClient(settings=cfg)
    app.state.memory_bridge_client = mem_client

    # strict-origin-when-cross-origin preserves Referer for OpenStreetMap Leaflet tiles.
    install_origin_csrf_middleware(
        app,
        get_allowed_origins=lambda: (cfg.travel_origin,),
        exempt_prefixes=("/healthz",),
        referrer_policy="strict-origin-when-cross-origin",
        frame_options="DENY",
    )

    def _on_authenticated(user: dict[str, Any]) -> dict[str, Any]:
        uid = str(user.get("uid") or "").strip()
        if uid:
            db_user = db.get_user(uid)
            if not db_user:
                raise HTTPException(status_code=401, detail="Sign in required.")
            if db_user["role"] != user["role"]:
                db_user = db.upsert_user(
                    email=db_user["email"],
                    name=db_user["name"],
                    role=user["role"],
                    picture=db_user.get("picture", ""),
                )
        else:
            db_user = db.upsert_user(
                email=user["email"],
                name=user["name"],
                role=user["role"],
            )
        sentry_sdk.set_user({"id": db_user["id"], "username": db_user["role"]})
        return db_user

    def _on_login(profile: dict[str, Any]) -> dict[str, Any]:
        return db.upsert_user(
            email=profile["email"],
            name=profile["name"],
            role=profile["role"],
            picture=profile.get("picture", ""),
        )

    current_user = make_current_user_dependency(
        cfg,
        signer,
        on_authenticated=_on_authenticated,
    )
    app.state.current_user = current_user

    def _travel_capabilities(user: dict[str, Any]) -> dict[str, Any]:
        return {
            "gemini_configured": bool(cfg.gemini_api_key),
            "admin_subscription_active": user["role"] == "admin" and cfg.admin_auth_mode != "api_key",
            "offline_pocket_plan": True,
        }

    def _travel_suite_builder(user: dict[str, Any]) -> dict[str, Any]:
        is_sample = bool(user.get("is_sample_workspace"))
        lookup_email = str(user.get("actor_email") or user["email"]) if is_sample else str(user["email"])
        out = get_suite_apps_for_user(
            email=lookup_email,
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="travel",
            base_domain=cfg.base_domain,
            user_role=user.get("role", ""),
        )
        if is_sample:
            out["is_admin"] = user.get("role") == "admin"
        return out

    def _travel_bootstrap_extra(user: dict[str, Any]) -> dict[str, Any]:
        usage = db.user_monthly_usage(user["id"])
        limits = cfg.effective_limits()
        model_defaults = {
            k: v for k, v in cfg.effective_model_defaults().items() if not k.startswith("_")
        }
        use_admin_models = user["role"] == "admin" and cfg.admin_auth_mode != "api_key"
        return {
            "base_domain": cfg.base_domain,
            "has_wake_hub": cfg.has_wake_hub,
            "usage": usage,
            "monthly_limit": limits["member_monthly_token_limit"] if user["role"] == "member" else 0,
            "limits": limits,
            "model_defaults": model_defaults,
            "available_models": [
                {"id": mid, "label": label}
                for mid, label in (ADMIN_MODELS if use_admin_models else MEMBER_MODELS)
            ],
            "templates": list_templates_metadata(),
            "stages": list(STAGES),
        }

    def _travel_usage_builder(
        user: dict[str, Any],
        month: str,
        *,
        is_admin: bool = False,
    ) -> dict[str, Any]:
        me_raw = db.get_monthly_usage(user["id"], month)
        limits = cfg.effective_limits()
        is_user_admin = user.get("role") == "admin"
        result: dict[str, Any] = {
            "supported": True,
            "me": {
                "total_tokens": int(me_raw.get("total_tokens") or 0),
                "cost_usd": float(me_raw.get("cost_usd") or 0.0),
                "token_limit": 0 if is_user_admin else int(limits.get("member_monthly_token_limit") or 0),
                "usd_limit": 0.0 if is_user_admin else float(limits.get("member_monthly_usd_limit") or 0.0),
            },
            "limits": limits,
        }
        if is_admin:
            app_raw = db.get_monthly_usage(None, month)
            users_rows = db.all_users_monthly_usage(month)
            result["app"] = {
                "total_tokens": int(app_raw.get("total_tokens") or 0),
                "cost_usd": float(app_raw.get("cost_usd") or 0.0),
                "token_limit": int(limits.get("app_monthly_token_limit") or 0),
                "usd_limit": float(limits.get("app_monthly_usd_limit") or 0.0),
                "by_user": [
                    {
                        "email": str(row.get("email") or ""),
                        "total_tokens": int(row.get("input_tokens") or 0) + int(row.get("output_tokens") or 0),
                        "cost_usd": float(row.get("estimated_cost_usd") or 0.0),
                        "calls": int(row.get("turns") or 0),
                    }
                    for row in users_rows
                ],
            }
        return result

    def _travel_deep_links(user: dict[str, Any]) -> list[dict[str, Any]]:
        trips = db.list_trips_for_user(email=user["email"], role=user["role"])
        if not trips:
            return []
        links: list[dict[str, Any]] = []
        if user.get("role") == "admin":
            links.append({
                "label": "Trip Settings & Access",
                "description": "Edit active trip details and participant access.",
                "action": "open-trip-settings",
            })
        links.append({
            "label": "Print / Pocket Itinerary",
            "description": "Open printable Full Itinerary and Bifold Pocket Sheet.",
            "action": "open-pocket-plan",
            "url": f"/plan/{trips[0]['id']}",
        })
        return links

    register_travel_shell_routes(app, settings=cfg, static_dir=static_dir)
    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=current_user,
        capabilities=_travel_capabilities,
        suite_builder=_travel_suite_builder,
        extra_builder=_travel_bootstrap_extra,
        on_login=_on_login,
        include_dev_login=False,
        suite_prefs_db=suite_prefs_db,
        sample_provider=build_travel_sample_provider(db, cfg),
    )
    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=current_user,
        suite_prefs_db=suite_prefs_db,
        suite_builder=_travel_suite_builder,
        ai_notes_config={
            "label": "Travel advisor notes",
            "placeholder": "Flight, hotel, or pace preferences",
            "max_length": 2000,
        },
        deep_links=_travel_deep_links,
        usage_builder=_travel_usage_builder,
        data_actions={
            "exports": [{"label": "Export JSON", "url": "/api/export?format=json"}],
            "print": False,
        },
        allow_admin_prompt_edit=True,
        root_dir=cfg.root_dir,
    )
    register_memory_routes(
        app,
        settings=cfg,
        get_current_user=current_user,
        app_key="travel",
        client=mem_client,
    )

    for router in (
        admin_router,
        trips_router,
        decisions_router,
        artifacts_router,
        schedule_router,
        uploads_router,
        turns_router,
    ):
        app.include_router(router)

    return app


create_app = create_travel_app
