"""FastAPI application factory for Learn (curiosity & micro-learning PWA)."""

from __future__ import annotations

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
from app.routes.deps import public_config_payload
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_settings_routes,
    register_shell_routes,
)
from toolbox_core.auth import install_origin_csrf_middleware
from toolbox_core.csp import CSPPolicy, expand_loopback_origin_twin
from toolbox_core.memory import MemoryBridgeClient, register_memory_routes
from toolbox_core.preferences import SuitePrefsDB, resolve_settings_suite_prefs_db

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
    mem_client = MemoryBridgeClient(settings=cfg)
    app.state.settings = cfg
    app.state.db = db
    app.state.suite_prefs_db = suite_prefs_db
    app.state.signer = signer
    app.state.proposal_registry = proposal_registry
    app.state.runner = runner
    app.state.memory_bridge_client = mem_client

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
        if mem_client.is_configured:
            summary = mem_client.get_summary(str(user["email"]), source_app="learn")
            due_count = int(summary.get("due_count") or 0)
            total_cards = int(summary.get("total_cards") or 0)
        else:
            due_count = 0
            total_cards = 0
        return {
            "ok": True,
            **public_config_payload(cfg, request=request),
            "preferences": prefs,
            "continue_lesson": db.get_continue_lesson(user["id"]),
            "due_count": due_count,
            "total_cards": total_cards,
        }

    def _resolve_lesson_media(
        user: dict[str, Any],
        media_id: str,
        *,
        source_id: str = "",
    ) -> tuple[bytes, str, str] | None:
        clean_mid = (media_id or "").strip()
        if not clean_mid:
            return None
        item: dict[str, Any] | None = None
        if source_id:
            item = db.get_lesson_media_item(user["id"], source_id.strip(), clean_mid)
        if item is None:
            with db.connect() as conn:
                row = conn.execute(
                    "SELECT * FROM lesson_media WHERE id = ? AND user_id = ? LIMIT 1",
                    (clean_mid, user["id"]),
                ).fetchone()
            if row is not None:
                item = dict(row)
        if not item:
            return None
        lid = str(item.get("lesson_id") or "")
        fname = str(item.get("filename") or "")
        if not lid or not fname:
            return None
        media_dir = (cfg.users_dir / user["id"] / "lessons" / lid / "media").resolve()
        target = (media_dir / fname).resolve()
        try:
            target.relative_to(media_dir)
        except ValueError:
            return None
        if not target.is_file():
            return None
        try:
            return (
                target.read_bytes(),
                str(item.get("mime_type") or "image/png"),
                fname,
            )
        except OSError:
            return None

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
        include_dev_login=True,
        public_config_extra=lambda request: public_config_payload(cfg, request=request),
        suite_prefs_db=suite_prefs_db,
        sample_provider=build_learn_sample_provider(db, cfg),
    )

    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=_require_user,
        suite_prefs_db=suite_prefs_db,
        suite_builder=_suite_for_user,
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

    register_memory_routes(
        app,
        settings=cfg,
        get_current_user=_require_user,
        app_key="learn",
        client=mem_client,
        resolve_media_fn=_resolve_lesson_media,
    )

    for router in ALL_ROUTERS:
        app.include_router(router)

    return app


create_app = create_learn_app

__all__ = [
    "STATIC_DIR",
    "create_app",
    "create_learn_app",
]
