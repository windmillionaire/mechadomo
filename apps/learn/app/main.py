"""FastAPI application factory for Learn (curiosity & micro-learning PWA)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request

from app.agent_runner import LearnAgentRunner
from app.artifact_auth import LearnTokenSigner
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import Database
from app.db.sample_data import build_learn_sample_provider
from app.domains import build_custom_hooks
from app.proposals import build_proposal_registry
from app.routes import ALL_ROUTERS, register_learn_advisor_routes
from app.routes.auth import build_learn_usage
from app.routes.deps import ADMIN_MODELS, MEMBER_MODELS, public_config_payload
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_settings_routes,
    register_shell_routes,
)
from toolbox_core.auth import install_origin_csrf_middleware
from toolbox_core.csp import CSPPolicy, expand_loopback_origin_twin
from toolbox_core.preferences import SuitePrefsDB, effective_suite_tz, resolve_settings_suite_prefs_db
from toolbox_core.tz import resolve_request_tz

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_learn_app(
    settings: Settings | None = None,
    *,
    proposal_undo_window_seconds: float = 10.0,
    agent_runner: LearnAgentRunner | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    suite_prefs_db = SuitePrefsDB(resolve_settings_suite_prefs_db(cfg))
    signer = LearnTokenSigner(cfg.app_secret_key)
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    runner = agent_runner or LearnAgentRunner(cfg, proposal_registry=proposal_registry)

    app = FastAPI(title="Learn", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = cfg
    app.state.db = db
    app.state.suite_prefs_db = suite_prefs_db
    app.state.signer = signer
    app.state.proposal_registry = proposal_registry
    app.state.runner = runner

    install_origin_csrf_middleware(
        app,
        get_allowed_origins=lambda: (cfg.app_origin, "http://127.0.0.1:8190", "http://localhost:8190"),
    )

    learn_csp = CSPPolicy(
        script_src=("https://cdn.jsdelivr.net",),
        style_src=("https://cdn.jsdelivr.net",),
        font_src=("https://cdn.jsdelivr.net",),
        img_src=(
            "https://covers.openlibrary.org",
            "https://archive.org",
            "https://*.archive.org",
            "https://*.ytimg.com",
        ),
        frame_src=expand_loopback_origin_twin(cfg.artifact_origin),
    )

    register_shell_routes(
        app,
        settings=cfg,
        static_dir=STATIC_DIR,
        include_advisor=True,
        extra_precache=["/", "/manifest.json", "/static/icon.svg"],
        extra_sw_routes_file="sw-extra.js",
        auto_precache_static=True,
        csp_policy=learn_csp,
    )

    def _hydrate_db_user(claims_user: dict[str, Any]) -> dict[str, Any]:
        uid = str(claims_user.get("uid") or "")
        user = db.get_user(uid) if uid else None
        if not user:
            raise HTTPException(status_code=401, detail="Sign in required.")
        role = str(claims_user.get("role") or user.get("role") or "member")
        if role != user.get("role"):
            user = db.upsert_user(
                email=user["email"],
                name=user.get("name") or "",
                picture=user.get("picture") or "",
                role=role,
            )
        return user

    _require_user = make_current_user_dependency(
        cfg,
        signer,
        on_authenticated=_hydrate_db_user,
        allow_implicit_dev_bypass=False,
        allow_dev_bypass_session_email=True,
        revoked_status_code=401,
        enforce_queue_owner=True,
    )

    app.state.require_user = _require_user

    def _capabilities_for_user(user: dict[str, Any]) -> dict[str, Any]:
        role = str(user.get("role") or "member")
        return {
            "gemini_configured": bool(cfg.gemini_api_key),
            "youtube_enabled": bool(cfg.youtube_api_key),
            "admin_subscription_active": role == "admin" and cfg.admin_auth_mode != "api_key",
            "interactive_artifacts": True,
        }

    def _suite_for_user(user: dict[str, Any]) -> dict[str, Any]:
        return get_suite_apps_for_user(
            user["email"],
            cfg.allowlist_file,
            cfg.wake_origin,
            "learn",
            base_domain=cfg.base_domain,
            user_role=user["role"],
        )

    def _bootstrap_extra_for_user(user: dict[str, Any], request: Request | None = None) -> dict[str, Any]:
        prefs = db.get_preferences(user["id"])
        suite_tz = effective_suite_tz(suite_prefs_db.get_prefs(user["email"]))
        tz_name = resolve_request_tz(request, suite_tz=suite_tz)
        due = db.get_due_queue(user["id"], limit=1, tz_name=tz_name)
        models = ADMIN_MODELS if user["role"] == "admin" else MEMBER_MODELS
        return {
            "ok": True,
            **public_config_payload(cfg, request=request),
            "preferences": prefs,
            "continue_lesson": db.get_continue_lesson(user["id"]),
            "due_count": due["due_count"],
            "total_cards": due["total_cards"],
            "models": [{"id": m[0], "label": m[1]} for m in models],
        }

    def _on_login(user: dict[str, Any]) -> dict[str, Any]:
        email = str(user["email"])
        return db.upsert_user(
            email=email,
            name=str(user.get("name") or email.split("@")[0].title()),
            picture=str(user.get("picture") or ""),
            role=str(user["role"]),
        )

    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=_require_user,
        capabilities=_capabilities_for_user,
        extra_builder=_bootstrap_extra_for_user,
        suite_builder=_suite_for_user,
        on_login=_on_login,
        also_auth_me=True,
        include_dev_login=True,
        public_config_extra=lambda request: public_config_payload(cfg, request=request),
        dev_login_aliases=("/api/auth/dev-login",),
        suite_prefs_db=suite_prefs_db,
        sample_provider=build_learn_sample_provider(db, cfg),
    )

    def _get_learn_app_settings(user: dict[str, Any]) -> dict[str, Any]:
        prefs = db.get_preferences(user["id"])
        return {"fast_mode": bool(prefs.get("fast_mode", False))}

    def _patch_learn_app_settings(
        user: dict[str, Any],
        values: Mapping[str, Any],
    ) -> dict[str, Any]:
        if "fast_mode" in values:
            prefs = db.update_preferences(user["id"], fast_mode=bool(values["fast_mode"]))
        else:
            prefs = db.get_preferences(user["id"])
        return {"fast_mode": bool(prefs.get("fast_mode", False))}

    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=_require_user,
        suite_prefs_db=suite_prefs_db,
        suite_builder=_suite_for_user,
        app_schema=(
            {
                "key": "fast_mode",
                "label": "Fast lesson generation",
                "type": "switch",
                "help": "Use the faster model tier when generating lessons.",
                "default": False,
            },
        ),
        get_app_settings=_get_learn_app_settings,
        patch_app_settings=_patch_learn_app_settings,
        ai_notes_config={
            "label": "Learning preferences",
            "placeholder": "Preferred depth, analogies, or pacing",
        },
        deep_links=(
            {
                "label": "Customize Domains",
                "description": "Pin, hide, or add Explore domains",
                "action": "open-domains",
            },
        ),
        usage_builder=lambda user, month, is_admin=False: build_learn_usage(
            db, user, month, is_admin=is_admin
        ),
        data_actions={
            "exports": [
                {"label": "Export JSON", "url": "/api/export", "format": "json"},
            ],
            "print": True,
            "sample": None,
            "reset": None,
        },
        custom_hooks_builder=lambda: build_custom_hooks(cfg.data_dir),
        allow_admin_prompt_edit=True,
    )

    register_learn_advisor_routes(
        app,
        cfg=cfg,
        db=db,
        signer=signer,
        proposal_registry=proposal_registry,
        get_current_user_dep=_require_user,
        suite_prefs_db=suite_prefs_db,
    )

    for router in ALL_ROUTERS:
        app.include_router(router)

    return app


create_app = create_learn_app

__all__ = [
    "ADMIN_MODELS",
    "MEMBER_MODELS",
    "STATIC_DIR",
    "create_app",
    "create_learn_app",
]
