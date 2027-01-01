"""FastAPI application factory for Health Tracker."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response

from app.agent_runner import DockerAgyRunner, HealthAgentRunner
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import Database
from app.db.sample_data import build_health_sample_provider
from app.extractor import GeminiMedExtractor
from app.proposals import build_proposal_registry
from app.push_client import PushClientError, WorkerPushClient
from app.routes import ALL_ROUTERS, register_health_advisor_routes, register_health_push_routes
from app.routes.deps import (
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    PushBackgroundDispatcher,
    bind_push_dispatcher,
    public_config_payload,
)
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_settings_routes,
    register_shell_routes,
)
from toolbox_core.auth import TokenSigner, install_origin_csrf_middleware
from toolbox_core.preferences import SuitePrefsDB
from toolbox_core.sample_workspace import is_sample_user

logger = logging.getLogger("health_tracker.main")

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_health_app(
    settings: Settings | None = None,
    runner: DockerAgyRunner | None = None,
    med_extractor: Any = None,
    push_client: Any = None,
    proposal_undo_window_seconds: float = 10.0,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    suite_prefs_db = SuitePrefsDB(cfg.resolve_suite_prefs_db())
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    agy = runner or HealthAgentRunner(cfg, proposal_registry=proposal_registry)
    extractor = med_extractor or GeminiMedExtractor(cfg)
    push = push_client or WorkerPushClient(cfg, app_key="health", user_key_prefix="health")
    signer = TokenSigner(
        cfg.app_secret_key,
        cookie_name=SESSION_COOKIE,
        salt="health-tracker-session-v1",
        max_age_seconds=SESSION_MAX_AGE,
    )

    push_dispatcher = PushBackgroundDispatcher(max_workers=2)
    bind_push_dispatcher(push, push_dispatcher)

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
        push_dispatcher.reopen()
        try:
            yield
        finally:
            await asyncio.to_thread(push_dispatcher.shutdown, wait=True)

    app = FastAPI(title="Health Tracker", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)
    app.state.settings = cfg
    app.state.db = db
    app.state.suite_prefs_db = suite_prefs_db
    app.state.runner = agy
    app.state.proposal_registry = proposal_registry
    app.state.med_extractor = extractor
    app.state.push_client = push
    app.state.push_dispatcher = push_dispatcher
    app.state.signer = signer

    install_origin_csrf_middleware(
        app,
        get_allowed_origins=lambda: (cfg.health_origin,),
        exempt_prefixes=("/internal/", "/healthz", "/share-target"),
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
            "/static/icon-192.png",
            "/static/icon-512.png",
            "/static/badge-96.png",
        ],
        extra_sw_routes_file="sw-extra.js",
        auto_precache_static=True,
        enable_push=True,
        push_default_title="Health Tracker",
        push_default_url="/#tab=today&checkin=1",
        push_default_badge="/static/badge-96.png",
    )

    @app.post("/share-target")
    def share_target_post_fallback() -> Response:
        # Normally intercepted client-side by sw.js so Android image shares work offline & while sleeping.
        # Fallback 303 prevents a 405 if a share lands before the updated Service Worker controls the page.
        return Response(status_code=303, headers={"Location": "/?share_error=sw_not_ready#tab=today"})

    @app.get("/share-target")
    def share_target_get_fallback() -> Response:
        return Response(status_code=303, headers={"Location": "/#tab=today"})

    def _capabilities_for_user(user: dict[str, Any]) -> dict[str, Any]:
        return {
            "push_configured": push.configured,
            "gemini_configured": bool(cfg.gemini_api_key),
            "admin_subscription_active": user.get("role") == "admin" and cfg.admin_auth_mode != "api_key",
        }

    def _hydrate_db_user(claims_user: dict[str, Any]) -> dict[str, Any]:
        uid = str(claims_user.get("uid") or "")
        user = db.get_user(uid) if uid else None
        if not user:
            raise HTTPException(status_code=401, detail="User not found.")
        effective_role = str(claims_user.get("role") or user["role"])
        if effective_role != user["role"]:
            user = db.upsert_user(
                email=user["email"],
                name=user["name"],
                picture=user["picture"],
                role=effective_role,
            )
        return user

    _current_user = make_current_user_dependency(
        cfg,
        signer,
        on_authenticated=_hydrate_db_user,
        allow_implicit_dev_bypass=False,
        allow_dev_bypass_session_email=True,
        revoked_status_code=403,
        enforce_queue_owner=True,
    )

    app.state.current_user = _current_user

    def _on_login(user: dict[str, Any]) -> dict[str, Any]:
        email = str(user["email"])
        return db.upsert_user(
            email=email,
            name=str(user.get("name") or email.split("@")[0]),
            picture=str(user.get("picture") or ""),
            role=str(user["role"]),
        )

    def _suite_builder(user: dict[str, Any]) -> dict[str, Any]:
        return get_suite_apps_for_user(
            email=user["email"],
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="health",
            base_domain=cfg.base_domain,
            user_role=str(user.get("role") or ""),
        )

    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=_current_user,
        capabilities=_capabilities_for_user,
        extra_builder=lambda _user, request: {
            "ok": True,
            "config": public_config_payload(cfg, request=request),
        },
        suite_builder=_suite_builder,
        on_login=_on_login,
        also_auth_me=True,
        include_dev_login=True,
        public_config_extra=lambda request: public_config_payload(cfg, request=request),
        dev_login_aliases=("/api/auth/dev-login",),
        suite_prefs_db=suite_prefs_db,
        sample_provider=build_health_sample_provider(db, cfg),
    )

    for router in ALL_ROUTERS:
        app.include_router(router)
    push_status_builder = register_health_push_routes(app)
    register_health_advisor_routes(app)

    def _build_usage(user: dict[str, Any], month: str, is_admin: bool = False) -> dict[str, Any]:
        me_raw = db.monthly_usage(user["id"], month_key=month)
        out: dict[str, Any] = {
            "supported": True,
            "me": {
                "total_tokens": int(me_raw.get("total_tokens") or 0),
                "cost_usd": float(me_raw.get("total_usd") or 0.0),
            },
        }
        if is_admin:
            app_raw = db.monthly_usage(None, month_key=month)
            out["app"] = {
                "total_tokens": int(app_raw.get("total_tokens") or 0),
                "cost_usd": float(app_raw.get("total_usd") or 0.0),
                "by_user": db.monthly_usage_by_user(month),
            }
        return out

    def _build_data_actions(user: dict[str, Any]) -> dict[str, Any]:
        prof = db.get_profile(user["id"])
        return {
            "exports": [
                {"label": "Export JSON", "url": "/api/export?format=json", "format": "json"},
                {"label": "Export CSV", "url": "/api/export?format=csv", "format": "csv"},
            ],
            "print": False,
            "sample": None
            if is_sample_user(user)
            else {
                "active": bool(prof.get("sample_seeded")),
                "seed_url": "/api/sample/seed",
                "clear_url": "/api/sample/clear",
            },
            "reset": None,
        }

    def _on_suite_prefs_changed(
        user: dict[str, Any],
        suite_prefs: dict[str, Any],
        request: Request,
    ) -> None:
        uid = user["id"]
        updates: dict[str, Any] = {}
        sp_units = str(suite_prefs.get("units") or "").strip().lower()
        if sp_units in {"us", "metric"}:
            updates["units"] = sp_units
        # Keep suite timezone authoritative by clearing any legacy profile pin when suite prefs save
        updates["timezone"] = ""
        db.update_profile(uid, updates)

        resync_fn = getattr(app.state, "_push_resync_user", None)
        if callable(resync_fn):
            try:
                resync_fn(user, request)
            except (PushClientError, Exception) as exc:  # noqa: BLE001
                logger.warning("Health push resync after suite settings update skipped: %s", exc)

    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=_current_user,
        suite_prefs_db=suite_prefs_db,
        ai_notes_config={
            "label": "Health Notes",
            "placeholder": "Sensitivities, injuries, or medical context",
            "max_length": 4000,
            "get": lambda user, _req: db.get_profile(user["id"]).get("health_notes", ""),
            "set": lambda user, notes, _req: db.update_profile(user["id"], {"health_notes": notes}),
        },
        deep_links=[
            {
                "label": "Medications & Trials",
                "description": "Regimen, 30-day adherence, dose response, and linked trials",
                "tab": "meds",
            },
            {
                "label": "Labs & Doctor Brief",
                "description": "Bloodwork results and printable clinical flowsheet",
                "tab": "labs",
            },
            {
                "label": "Profile & Targets",
                "description": "Biometrics, clinical targets, and doctor questions",
                "tab": "settings",
            },
        ],
        push_status_builder=push_status_builder,
        bridges_builder=lambda _user, _req: {
            "provides": [
                {
                    "name": "health_context",
                    "active": bool((cfg.internal_context_token or "").strip()),
                }
            ],
            "consumes": [],
        },
        usage_builder=_build_usage,
        data_actions=_build_data_actions,
        on_suite_prefs_changed=_on_suite_prefs_changed,
        allow_admin_prompt_edit=True,
        suite_builder=_suite_builder,
    )

    return app


create_app = create_health_app

__all__ = ["STATIC_DIR", "create_app", "create_health_app"]
