"""FastAPI application factory for Decisions."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

from app.agent_runner import DecisionsAgentRunner
from app.config import Settings, load_settings
from app.db import DecisionsDB
from app.db.schema import VALID_MODES
from app.guided import GuidedAdvisor
from app.priorities_gen import GeminiPriorityGenerator
from app.proposals import build_proposal_registry
from app.routes import ALL_ROUTERS, register_decisions_advisor_routes
from app.routes.deps import (
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    capabilities_for_user,
    check_usage_limits,
    extra_bootstrap_for_user,
    public_config_payload,
    suite_for_user,
)
from app.routes.schemas import (
    DECISION_EXTRACT_SCHEMA,
    DECISION_EXTRACT_SYSTEM_PROMPT,
    postprocess_extracted_decision,
)
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_settings_routes,
    register_shell_routes,
)
from toolbox_core.auth import TokenSigner, install_origin_csrf_middleware
from toolbox_core.gemini_extract import register_extract_endpoint
from toolbox_core.preferences import SuitePrefsDB

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_decisions_app(
    settings: Settings | None = None,
    coach_runner: Any | None = None,
    priorities_generator: Any | None = None,
    guided_advisor: Any | None = None,
    proposal_undo_window_seconds: float = 10.0,
) -> FastAPI:
    cfg = settings or load_settings()
    db = DecisionsDB(cfg.db_path)
    suite_prefs_db = SuitePrefsDB(cfg.resolve_suite_prefs_db())
    signer = TokenSigner(
        cfg.app_secret_key,
        cookie_name=SESSION_COOKIE,
        salt="decisions-session-v1",
        max_age_seconds=SESSION_MAX_AGE,
    )
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    coach = coach_runner or DecisionsAgentRunner(cfg, proposal_registry=proposal_registry)
    prio_gen = priorities_generator or GeminiPriorityGenerator(cfg)
    guide = guided_advisor or GuidedAdvisor(cfg)

    app = FastAPI(title="Decisions", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = cfg
    app.state.db = db
    app.state.suite_prefs_db = suite_prefs_db
    app.state.signer = signer
    app.state.proposal_registry = proposal_registry
    app.state.coach = coach
    app.state.prio_gen = prio_gen
    app.state.guide = guide

    install_origin_csrf_middleware(app, get_allowed_origins=(cfg.app_origin,))

    register_shell_routes(
        app,
        settings=cfg,
        static_dir=STATIC_DIR,
        include_advisor=True,
        extra_precache=["/", "/manifest.json", "/static/icon.svg"],
        sw_cacheable_api_paths=["/api/decisions", "/api/templates", "/api/calibration"],
        auto_precache_static=True,
    )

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
            raise HTTPException(status_code=401, detail="Sign in required.")
        role = str(claims_user.get("role") or user["role"])
        if role != user["role"]:
            user = db.upsert_user(user["email"], user["name"], user["picture"], role)
        return user

    _current_user = make_current_user_dependency(
        cfg,
        signer,
        on_authenticated=_hydrate_db_user,
        allow_implicit_dev_bypass=False,
        allow_dev_bypass_session_email=False,
        revoked_status_code=401,
    )

    app.state.current_user = _current_user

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
        extra_builder=lambda user, request: extra_bootstrap_for_user(cfg, db, user, request),
        suite_builder=lambda user: suite_for_user(cfg, user),
        on_login=_on_login,
        also_auth_me=True,
        include_dev_login=True,
        public_config_extra=lambda request: public_config_payload(cfg, request=request),
        dev_login_aliases=("/api/auth/dev-login",),
        suite_prefs_db=suite_prefs_db,
    )

    register_extract_endpoint(
        app,
        "/api/decisions/extract",
        schema=DECISION_EXTRACT_SCHEMA,
        system_prompt=DECISION_EXTRACT_SYSTEM_PROMPT,
        get_current_user=_current_user,
        check_budget=lambda user: check_usage_limits(db, cfg, user, "api_key"),
        record_usage=lambda user, model, usage: db.record_usage(
            user["id"],
            workflow="decision_extract",
            model=model,
            auth_mode="api_key",
            usage=usage,
        ),
        postprocess=postprocess_extracted_decision,
        api_key_getter=lambda: cfg.gemini_api_key,
    )

    for router in ALL_ROUTERS:
        app.include_router(router)
    register_decisions_advisor_routes(app)

    def _get_app_settings(user: dict[str, Any], _req: Request) -> dict[str, Any]:
        prof = db.get_profile(user["id"])
        return {"default_mode": str(prof.get("default_mode") or "guided")}

    def _patch_app_settings(
        user: dict[str, Any],
        values: dict[str, Any],
        _req: Request,
    ) -> dict[str, Any]:
        if "default_mode" in values:
            mode = str(values["default_mode"] or "").strip().lower()
            if mode not in VALID_MODES:
                raise ValueError("default_mode must be 'guided', 'quick', or 'deep'.")
            updated = db.update_profile(user["id"], default_mode=mode)
            return {"default_mode": str(updated.get("default_mode") or "guided")}
        return _get_app_settings(user, _req)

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

    def _on_suite_prefs_changed(
        user: dict[str, Any],
        _suite_prefs: dict[str, Any],
        _request: Request,
    ) -> None:
        # Clear any legacy per-app timezone pin so suite timezone/auto mode takes effect cleanly
        db.update_profile(user["id"], timezone="")

    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=_current_user,
        suite_prefs_db=suite_prefs_db,
        app_schema=[
            {
                "key": "default_mode",
                "label": "Default decision pace",
                "type": "select",
                "default": "guided",
                "options": [
                    {"value": "guided", "label": "Guided (6 steps)"},
                    {"value": "quick", "label": "Quick (3 steps)"},
                    {"value": "deep", "label": "Deep (5 steps)"},
                ],
            }
        ],
        get_app_settings=_get_app_settings,
        patch_app_settings=_patch_app_settings,
        ai_notes_config={
            "label": "Personal decision principles",
            "placeholder": "e.g. Prefer fast calls on reversible choices",
            "max_length": 2000,
            "get": lambda user, _req: db.get_profile(user["id"]).get("notes", ""),
            "set": lambda user, notes, _req: db.update_profile(user["id"], notes=notes),
        },
        usage_builder=_build_usage,
        data_actions={
            "exports": [
                {"label": "Export JSON", "url": "/api/export?format=json", "format": "json"},
            ],
            "print": False,
            "sample": None,
            "reset": None,
        },
        on_suite_prefs_changed=_on_suite_prefs_changed,
        allow_admin_prompt_edit=True,
        suite_builder=lambda user: suite_for_user(cfg, user),
    )

    return app


create_app = create_decisions_app

__all__ = ["STATIC_DIR", "create_app", "create_decisions_app"]
