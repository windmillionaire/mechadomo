"""FastAPI application factory for Study Studio."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import sentry_sdk
from fastapi import FastAPI, HTTPException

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
)
from app.routes.deps import ADMIN_MODELS, MEMBER_MODELS, default_model_for
from app.routes.usage import build_study_usage
from app.sample_data import build_study_sample_provider
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_settings_routes,
)
from toolbox_core.auth import install_origin_csrf_middleware
from toolbox_core.memory import MemoryBridgeClient, register_memory_routes
from toolbox_core.preferences import SuitePrefsDB, resolve_settings_suite_prefs_db
from toolbox_core.sample_workspace import is_sample_user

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
    suite_prefs_db = SuitePrefsDB(resolve_settings_suite_prefs_db(cfg))
    signer = make_session_signer(cfg.app_secret_key)
    artifact_signer = ArtifactTokenSigner(cfg.app_secret_key)
    agent_runner = runner or DockerAgyRunner(cfg)

    app = FastAPI(title="Study Studio", docs_url=None, redoc_url=None, openapi_url=None)
    static_dir = Path(__file__).resolve().parent / "static"
    static_dir.mkdir(parents=True, exist_ok=True)
    mem_client = MemoryBridgeClient(settings=cfg)

    app.state.settings = cfg
    app.state.db = db
    app.state.suite_prefs_db = suite_prefs_db
    app.state.signer = signer
    app.state.artifact_signer = artifact_signer
    app.state.runner = agent_runner
    app.state.memory_bridge_client = mem_client

    install_origin_csrf_middleware(
        app,
        get_allowed_origins=lambda: (cfg.study_origin,),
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

    def _study_capabilities(user: dict[str, Any]) -> dict[str, Any]:
        return {
            "gemini_configured": bool(cfg.gemini_api_key),
            "admin_subscription_active": user["role"] == "admin" and cfg.admin_auth_mode != "api_key",
            "dual_port_artifacts": True,
        }

    def _study_suite_builder(user: dict[str, Any]) -> dict[str, Any]:
        is_sample = bool(user.get("is_sample_workspace"))
        lookup_email = str(user.get("actor_email") or user["email"]) if is_sample else str(user["email"])
        out = get_suite_apps_for_user(
            email=lookup_email,
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="study",
            base_domain=cfg.base_domain,
            user_role=user.get("role", ""),
        )
        if is_sample:
            out["is_admin"] = user.get("role") == "admin"
        return out

    def _study_bootstrap_extra(user: dict[str, Any]) -> dict[str, Any]:
        usage = db.user_monthly_usage(user["id"])
        limits = dict(cfg.effective_limits())
        # Synthetic monthly cap for `near_cap` sample workspaces so the in-app Monthly Quota
        # meter renders the 85% amber cap bar matching Settings -> Data & AI even when host caps are unset.
        if (
            is_sample_user(user)
            and str(user.get("sample_scenario") or "").strip().lower() == "near_cap"
            and int(limits.get("member_monthly_token_limit") or 0) <= 0
            and float(limits.get("member_monthly_usd_limit") or 0.0) <= 0.0
        ):
            seeded_cost = float(usage.get("estimated_cost_usd") or 0.0)
            seeded_tokens = int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0)
            synth_usd = max(5.0, round(seeded_cost / 0.85, 2)) if seeded_cost > 0 else 5.0
            synth_tok = (
                max(2_000_000, int(round(seeded_tokens / 0.85 / 100_000) * 100_000))
                if seeded_tokens > 0
                else 2_000_000
            )
            limits["member_monthly_usd_limit"] = synth_usd
            limits["member_monthly_token_limit"] = synth_tok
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
        include_dev_login=False,
        suite_prefs_db=suite_prefs_db,
        sample_provider=build_study_sample_provider(db, cfg),
    )

    valid_study_levels = {lid for lid, _, _ in STUDY_LEVELS}

    def _get_study_app_settings(user: dict[str, Any]) -> dict[str, Any]:
        return {"default_level": normalize_study_level(user.get("default_level"))}

    def _patch_study_app_settings(
        user: dict[str, Any],
        values: Mapping[str, Any],
    ) -> dict[str, Any]:
        if "default_level" in values:
            raw_lvl = str(values["default_level"] or "").strip().lower().replace("-", "_").replace(" ", "_")
            if raw_lvl not in valid_study_levels:
                raise ValueError("Invalid study level.")
            db.set_user_default_level(user["id"], raw_lvl)
            user["default_level"] = raw_lvl
        return {"default_level": normalize_study_level(user.get("default_level"))}

    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=current_user,
        suite_prefs_db=suite_prefs_db,
        suite_builder=_study_suite_builder,
        app_schema=(
            {
                "key": "default_level",
                "label": "Default study level",
                "type": "select",
                "options": [
                    {"value": lid, "label": label}
                    for lid, label, _ in STUDY_LEVELS
                ],
                "default": "college",
            },
        ),
        get_app_settings=_get_study_app_settings,
        patch_app_settings=_patch_study_app_settings,
        ai_notes_config={
            "label": "Study notes",
            "placeholder": "Learning goals, math style, or pacing",
        },
        usage_builder=lambda user, month, is_admin=False: build_study_usage(
            db, cfg, user, month, is_admin=is_admin
        ),
        data_actions={
            "exports": [
                {
                    "label": "Export All Topics (JSON)",
                    "url": "/api/export?format=json",
                    "format": "json",
                },
            ],
            "print": True,
            "sample": None,
            "reset": None,
        },
        allow_admin_prompt_edit=True,
    )
    register_topic_extract_route(app, settings=cfg, db=db, current_user_fn=current_user)
    register_memory_routes(
        app,
        settings=cfg,
        get_current_user=current_user,
        app_key="study",
        client=mem_client,
    )

    for router in (
        topics_router,
        uploads_router,
        turns_router,
        practice_tests_router,
    ):
        app.include_router(router)

    return app


create_app = create_studio_app
