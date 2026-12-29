"""FastAPI application factory for Study Studio."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import sentry_sdk
from fastapi import FastAPI, HTTPException, Request, Response

from app.agent_runner import DockerAgyRunner
from app.artifact_auth import (
    SESSION_COOKIE,
    SESSION_SALT,
    ArtifactTokenSigner,
    make_session_signer,
)
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import Database
from app.prompts import STUDY_LEVELS, normalize_study_level
from app.routes import (
    infer_topic_title,
    practice_tests_router,
    register_study_shell_routes,
    register_topic_extract_route,
    topics_router,
    turns_router,
    uploads_router,
    usage_router,
)
from app.routes.deps import ADMIN_MODELS, MEMBER_MODELS, default_model_for
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
)

__all__ = [
    "ADMIN_MODELS",
    "MEMBER_MODELS",
    "SESSION_COOKIE",
    "SESSION_SALT",
    "create_app",
    "create_studio_app",
    "infer_topic_title",
]


def create_studio_app(
    settings: Settings | None = None,
    runner: Any | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    signer = make_session_signer(cfg.app_secret_key)
    artifact_signer = ArtifactTokenSigner(cfg.app_secret_key)
    agent_runner = runner or DockerAgyRunner(cfg)

    app = FastAPI(title="Study Studio", docs_url=None, redoc_url=None)
    static_dir = Path(__file__).resolve().parent / "static"
    static_dir.mkdir(parents=True, exist_ok=True)

    app.state.settings = cfg
    app.state.db = db
    app.state.signer = signer
    app.state.artifact_signer = artifact_signer
    app.state.runner = agent_runner

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Response:
        response: Response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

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

    def _study_capabilities(user: dict[str, Any]) -> dict[str, Any]:
        return {
            "gemini_configured": bool(cfg.gemini_api_key),
            "admin_subscription_active": user["role"] == "admin" and cfg.admin_auth_mode != "api_key",
            "dual_port_artifacts": True,
        }

    def _study_suite_builder(user: dict[str, Any]) -> dict[str, Any]:
        return get_suite_apps_for_user(
            email=user["email"],
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="study",
            base_domain=cfg.base_domain,
            user_role=user.get("role", ""),
        )

    def _study_bootstrap_extra(user: dict[str, Any]) -> dict[str, Any]:
        usage = db.user_monthly_usage(user["id"])
        limits = cfg.effective_limits()
        model_defaults = {
            k: v for k, v in cfg.effective_model_defaults().items() if not k.startswith("_")
        }
        use_admin_models = user["role"] == "admin" and cfg.admin_auth_mode != "api_key"
        suite = _study_suite_builder(user)
        return {
            "usage": usage,
            "monthly_limit": limits["member_monthly_token_limit"] if user["role"] == "member" else 0,
            "limits": limits,
            "model_defaults": model_defaults,
            "default_model": default_model_for(cfg, user),
            "default_effort": cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort,
            "default_level": normalize_study_level(user.get("default_level")),
            "available_models": [
                {"id": mid, "label": label}
                for mid, label in (ADMIN_MODELS if use_admin_models else MEMBER_MODELS)
            ],
            "available_levels": [
                {"id": lid, "label": label}
                for lid, label, _ in STUDY_LEVELS
            ],
            "suite_apps": suite["suite_apps"],
            "wake_origin": suite["wake_origin"],
            "base_domain": cfg.base_domain,
            "has_wake_hub": cfg.has_wake_hub,
            "is_admin": suite["is_admin"],
        }

    register_study_shell_routes(app, settings=cfg, static_dir=static_dir)
    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=current_user,
        capabilities=_study_capabilities,
        suite_builder=_study_suite_builder,
        extra_builder=_study_bootstrap_extra,
        on_login=_on_login,
        also_auth_me=True,
        include_dev_login=False,
    )
    register_topic_extract_route(app, settings=cfg, current_user_fn=current_user)

    for router in (
        topics_router,
        uploads_router,
        turns_router,
        practice_tests_router,
        usage_router,
    ):
        app.include_router(router)

    return app


create_app = create_studio_app
