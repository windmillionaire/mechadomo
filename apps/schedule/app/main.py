"""FastAPI application factory for Schedule."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException

from app.agent_runner import ScheduleAgentRunner
from app.config import Settings, load_settings, make_session_signer
from app.db import ScheduleDB
from app.db.sample_data import build_schedule_sample_provider
from app.proposals import build_proposal_registry
from app.routes import ALL_ROUTERS, register_schedule_advisor_routes
from app.routes.deps import (
    AppRuntime,
    capabilities_for_user,
    extra_bootstrap_for_user,
    public_config_payload,
    suite_for_user,
)
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_settings_routes,
    register_shell_routes,
)
from toolbox_core.auth import install_origin_csrf_middleware
from toolbox_core.preferences import SuitePrefsDB

logger = logging.getLogger("schedule.main")

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_schedule_app(
    settings: Settings | None = None,
    *,
    coach_runner: Any | None = None,
    proposal_undo_window_seconds: float = 10.0,
) -> FastAPI:
    cfg = settings or load_settings()
    db = ScheduleDB(cfg.db_path)
    suite_prefs_db = SuitePrefsDB(cfg.resolve_suite_prefs_db())
    signer = make_session_signer(cfg.app_secret_key)
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    runner = coach_runner or ScheduleAgentRunner(cfg, proposal_registry=proposal_registry)

    app = FastAPI(title="Schedule", version="0.2.0", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.suite_prefs_db = suite_prefs_db
    install_origin_csrf_middleware(app, get_allowed_origins=lambda: [cfg.app_origin])

    register_shell_routes(
        app,
        settings=cfg,
        static_dir=STATIC_DIR,
        include_advisor=True,
        extra_precache=["/", "/manifest.json", "/static/icon.svg"],
        sw_cacheable_api_paths=["/api/board", "/api/profile", "/api/presets", "/api/rhythm"],
        auto_precache_static=True,
    )

    def _hydrate_db_user(user: dict[str, Any]) -> dict[str, Any]:
        uid = str(user.get("uid") or "")
        db_user = db.get_user(uid) if uid else None
        if not db_user:
            raise HTTPException(status_code=401, detail="User session not found.")
        if user.get("is_sample_workspace") is True:
            live_role: str | None = str(user.get("role") or "member")
        else:
            live_role = cfg.role_for_email(db_user["email"])
        if not live_role:
            raise HTTPException(status_code=403, detail="This account is no longer on the allowlist.")
        if live_role != db_user["role"]:
            db_user = db.upsert_user(db_user["email"], db_user["name"], db_user["picture"], live_role)
        return db_user

    _current_user = make_current_user_dependency(
        cfg,
        signer,
        on_authenticated=_hydrate_db_user,
        allow_implicit_dev_bypass=False,
        enforce_queue_owner=True,
    )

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
        capabilities=lambda user, req: capabilities_for_user(cfg, user, request=req),
        extra_builder=lambda user, req: extra_bootstrap_for_user(cfg, db, user, request=req),
        suite_builder=lambda user: suite_for_user(cfg, user),
        on_login=_on_login,
        also_auth_me=True,
        include_dev_login=True,
        root_dir=cfg.root_dir,
        public_config_extra=lambda req: public_config_payload(cfg, request=req),
        dev_login_aliases=("/api/auth/dev-login",),
        suite_prefs_db=suite_prefs_db,
        sample_provider=build_schedule_sample_provider(db, cfg),
    )

    def _get_schedule_app_settings(user: dict[str, Any]) -> dict[str, Any]:
        prof = db.get_profile(user["id"])
        return {
            "buffer_pct": int(prof["buffer_pct"]),
            "default_daily_mins": int(prof["default_daily_mins"]),
        }

    def _patch_schedule_app_settings(user: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
        unknown = set(values.keys()) - {"buffer_pct", "default_daily_mins"}
        if unknown:
            raise ValueError(f"Unknown app setting(s): {', '.join(sorted(unknown))}")
        updates: dict[str, Any] = {}
        if "buffer_pct" in values and values["buffer_pct"] is not None:
            raw_buf = values["buffer_pct"]
            if isinstance(raw_buf, bool):
                raise ValueError("buffer_pct must be a number between 0 and 50.")
            try:
                num_buf = float(raw_buf)
            except (TypeError, ValueError) as exc:
                raise ValueError("buffer_pct must be a number between 0 and 50.") from exc
            if num_buf < 0 or num_buf > 50:
                raise ValueError("buffer_pct must be between 0 and 50.")
            updates["buffer_pct"] = int(round(num_buf))
        if "default_daily_mins" in values and values["default_daily_mins"] is not None:
            raw_mins = values["default_daily_mins"]
            if isinstance(raw_mins, bool):
                raise ValueError("default_daily_mins must be a number between 30 and 720.")
            try:
                num_mins = float(raw_mins)
            except (TypeError, ValueError) as exc:
                raise ValueError("default_daily_mins must be a number between 30 and 720.") from exc
            if num_mins < 30 or num_mins > 720:
                raise ValueError("default_daily_mins must be between 30 and 720.")
            updates["default_daily_mins"] = int(round(num_mins))
        if updates:
            db.update_profile(user["id"], updates)
        return _get_schedule_app_settings(user)

    def _schedule_usage_builder(
        user: dict[str, Any],
        month: str,
        *,
        is_admin: bool = False,
    ) -> dict[str, Any]:
        limits = cfg.effective_limits()
        me_raw = db.monthly_usage(user["id"], month_key=month)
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
            app_raw = db.monthly_usage(None, month_key=month)
            result["app"] = {
                "total_tokens": int(app_raw.get("total_tokens") or 0),
                "cost_usd": float(app_raw.get("cost_usd") or 0.0),
                "token_limit": int(limits.get("app_monthly_token_limit") or 0),
                "usd_limit": float(limits.get("app_monthly_usd_limit") or 0.0),
                "by_user": db.monthly_usage_by_user(month),
            }
        return result

    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=_current_user,
        suite_prefs_db=suite_prefs_db,
        app_schema=(
            {
                "key": "buffer_pct",
                "type": "number",
                "label": "Default realism buffer (%)",
                "help": "Unscheduled slack reserved inside each day's capacity.",
                "min": 0,
                "max": 50,
                "step": 5,
                "default": 20,
            },
            {
                "key": "default_daily_mins",
                "type": "number",
                "label": "Default daily capacity (minutes)",
                "help": "Fallback open minutes when a routine preset omits a weekday.",
                "min": 30,
                "max": 720,
                "step": 15,
                "default": 240,
            },
        ),
        get_app_settings=_get_schedule_app_settings,
        patch_app_settings=_patch_schedule_app_settings,
        ai_notes_config={
            "label": "Advisor notes",
            "placeholder": "Focus windows, energy patterns, or constraints",
            "max_length": 2000,
            "get": lambda user: db.get_profile(user["id"]).get("notes", ""),
            "set": lambda user, notes: db.update_profile(user["id"], {"notes": notes}),
        },
        deep_links=(
            {
                "label": "Routine Presets & Tags",
                "description": "Manage weekly templates, recurring anchors, and tags.",
                "tab": "routine",
                "hash": "#tab=routine",
            },
        ),
        usage_builder=_schedule_usage_builder,
        data_actions={
            "exports": [{"label": "Export JSON", "url": "/api/export?format=json"}],
            "print": True,
        },
        allow_admin_prompt_edit=True,
        root_dir=cfg.root_dir,
        suite_builder=lambda user: suite_for_user(cfg, user),
    )

    app.state.current_user = _current_user
    app.state.runtime = AppRuntime(
        cfg=cfg,
        db=db,
        signer=signer,
        proposal_registry=proposal_registry,
        runner=runner,
    )

    for router in ALL_ROUTERS:
        app.include_router(router)
    register_schedule_advisor_routes(app)

    return app


create_app = create_schedule_app

__all__ = ["STATIC_DIR", "create_app", "create_schedule_app"]
