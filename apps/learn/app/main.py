"""FastAPI application factory for Learn (curiosity & micro-learning PWA)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request

from app.agent_runner import LearnAgentRunner
from app.artifact_auth import LearnTokenSigner
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import Database
from app.proposals import build_proposal_registry
from app.routes import ALL_ROUTERS
from app.routes.deps import ADMIN_MODELS, MEMBER_MODELS, public_config_payload
from app.routes.sw import LEARN_SW_EXTRA_ROUTES_JS
from toolbox_core.app_routes import register_shell_routes
from toolbox_core.auth import check_queue_owner, install_origin_csrf_middleware
from toolbox_core.bootstrap import register_bootstrap_routes
from toolbox_core.config import touch_activity

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_learn_app(
    settings: Settings | None = None,
    *,
    proposal_undo_window_seconds: float = 10.0,
    agent_runner: LearnAgentRunner | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    signer = LearnTokenSigner(cfg.app_secret_key)
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    runner = agent_runner or LearnAgentRunner(cfg, proposal_registry=proposal_registry)
    applied_proposals_cache: dict[tuple[str, str], dict[str, Any]] = {}

    app = FastAPI(title="Learn", docs_url=None, redoc_url=None)
    app.state.settings = cfg
    app.state.db = db
    app.state.signer = signer
    app.state.proposal_registry = proposal_registry
    app.state.runner = runner
    app.state.applied_proposals_cache = applied_proposals_cache

    install_origin_csrf_middleware(
        app,
        get_allowed_origins=lambda: (cfg.app_origin, "http://127.0.0.1:8190", "http://localhost:8190"),
    )

    register_shell_routes(
        app,
        settings=cfg,
        static_dir=STATIC_DIR,
        include_advisor=True,
        extra_precache=["/", "/manifest.json", "/static/icon.svg"],
        extra_sw_routes_js=LEARN_SW_EXTRA_ROUTES_JS,
        auto_precache_static=True,
        html_transform=lambda html, static_url: html.replace(
            'href="/static/icon.svg"', f'href="{static_url("icon.svg")}"'
        ),
    )

    def _current_user_optional(request: Request) -> dict[str, Any] | None:
        raw_cookie = request.cookies.get(signer.cookie_name)
        if not raw_cookie:
            return None
        payload = signer.verify(raw_cookie)
        if not isinstance(payload, dict):
            return None
        uid = str(payload.get("uid") or "")
        email = str(payload.get("email") or "").strip().lower()
        if not uid or not email:
            return None
        role = cfg.role_for_email(email)
        if not role:
            return None
        user = db.get_user(uid)
        if not user:
            return None
        user["role"] = role
        touch_activity(cfg.activity_touch_path, data_dir=cfg.data_dir)
        check_queue_owner(request, user["id"])
        return user

    def _require_user(request: Request) -> dict[str, Any]:
        user = _current_user_optional(request)
        if not user:
            raise HTTPException(status_code=401, detail="Sign in required.")
        return user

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

    def _bootstrap_extra_for_user(user: dict[str, Any]) -> dict[str, Any]:
        prefs = db.get_preferences(user["id"])
        due = db.get_due_queue(user["id"], limit=1)
        models = ADMIN_MODELS if user["role"] == "admin" else MEMBER_MODELS
        return {
            **public_config_payload(cfg),
            "preferences": prefs,
            "continue_lesson": db.get_continue_lesson(user["id"]),
            "due_count": due["due_count"],
            "total_cards": due["total_cards"],
            "models": [{"id": m[0], "label": m[1]} for m in models],
        }

    register_bootstrap_routes(
        app,
        app_key="learn",
        get_current_user=_require_user,
        capabilities=_capabilities_for_user,
        extra_builder=_bootstrap_extra_for_user,
        suite_builder=_suite_for_user,
        also_auth_me=True,
        allowlist_file=cfg.allowlist_file,
        wake_origin=cfg.wake_origin,
        base_domain=cfg.base_domain,
    )

    for router in ALL_ROUTERS:
        app.include_router(router)

    return app


create_app = create_learn_app

__all__ = [
    "ADMIN_MODELS",
    "LEARN_SW_EXTRA_ROUTES_JS",
    "MEMBER_MODELS",
    "STATIC_DIR",
    "create_app",
    "create_learn_app",
]
