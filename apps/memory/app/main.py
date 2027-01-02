"""FastAPI application factory for Memory (backed by toolbox_core)."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_settings_routes,
    register_shell_routes,
)
from toolbox_core.auth import TokenSigner, install_origin_csrf_middleware
from toolbox_core.csp import CSPPolicy
from toolbox_core.preferences import SuitePrefsDB, effective_suite_tz, resolve_settings_suite_prefs_db
from toolbox_core.push import (
    PushBackgroundDispatcher,
    WorkerPushClient,
    bind_push_dispatcher,
    register_push_routes,
)
from toolbox_core.runtime import detect_git_release, init_sentry
from toolbox_core.tts import DIALECT_LABELS, GeminiTTSClient
from toolbox_core.tz import resolve_request_tz

from app.agent_runner import MemoryAgentRunner
from app.config import Settings, load_settings
from app.db import MemoryDB
from app.db.sample_data import build_memory_sample_provider
from app.proposals import build_proposal_registry
from app.push_reminders import MEMORY_PUSH_SLOTS, sync_memory_push_done
from app.routes import ALL_ROUTERS, register_memory_advisor_routes

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app(
    *,
    settings: Settings | None = None,
    google_verifier: Callable[[str, str], dict[str, str]] | None = None,
    proposal_undo_window_seconds: float = 10.0,
    agent_runner: ToolboxAgentRunner | None = None,
    push_client: Any = None,
) -> FastAPI:
    cfg = settings or load_settings()
    cfg.validate_runtime()
    if cfg.sentry_backend_dsn:
        init_sentry(
            cfg.sentry_backend_dsn,
            environment=cfg.sentry_environment,
            release=detect_git_release(cfg.app_key, Path(__file__).resolve().parents[1]),
        )

    suite_prefs_db = SuitePrefsDB(resolve_settings_suite_prefs_db(cfg))
    db = MemoryDB(cfg.db_path)
    signer = TokenSigner(
        cfg.app_secret_key,
        cookie_name=f"{cfg.app_key}_session",
        salt=f"{cfg.app_key}-session-v1",
    )
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    runner: ToolboxAgentRunner = agent_runner or MemoryAgentRunner(
        cfg, proposal_registry=proposal_registry
    )
    tts = GeminiTTSClient(
        api_key=lambda: cfg.gemini_api_key,
        cache_dir_fn=cfg.user_tts_dir,
        tts_model=cfg.tts_model,
    )
    eff_push_client = push_client or WorkerPushClient(
        cfg,
        app_key=cfg.app_key,
        slots=MEMORY_PUSH_SLOTS,
    )
    push_dispatcher = PushBackgroundDispatcher(max_workers=2, thread_name_prefix="memory-push")
    bind_push_dispatcher(eff_push_client, push_dispatcher)

    def _hydrate_user(claims: dict[str, Any]) -> dict[str, Any]:
        email = str(claims.get("email") or "").strip().lower()
        if not email:
            raise HTTPException(status_code=401, detail="Sign in required.")
        user = db.upsert_user(
            email=email,
            name=str(claims.get("name") or ""),
            picture=str(claims.get("picture") or ""),
            role=str(claims.get("role") or "member"),
        )
        out = dict(user)
        if claims.get("is_sample_workspace") is True:
            out["is_sample_workspace"] = True
            if claims.get("actor_email"):
                out["actor_email"] = claims["actor_email"]
        return out

    require_user_dep = make_current_user_dependency(
        cfg,
        signer,
        on_authenticated=_hydrate_user,
        enforce_queue_owner=True,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
        push_dispatcher.reopen()
        try:
            yield
        finally:
            push_dispatcher.shutdown(wait=True, timeout=5.0)

    app = FastAPI(
        title=cfg.app_name,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.db = db
    app.state.suite_prefs_db = suite_prefs_db
    app.state.signer = signer
    app.state.runner = runner
    app.state.proposal_registry = proposal_registry
    app.state.tts = tts
    app.state.push_client = eff_push_client
    app.state.push_dispatcher = push_dispatcher
    app.state.require_user = require_user_dep

    install_origin_csrf_middleware(
        app,
        get_allowed_origins=[cfg.origin],
        exempt_prefixes=("/internal/", "/healthz", "/share-target"),
    )

    memory_csp = CSPPolicy(
        script_src=("https://cdn.jsdelivr.net",),
        style_src=("https://cdn.jsdelivr.net",),
        font_src=("https://cdn.jsdelivr.net",),
        media_src=("'self'", "blob:"),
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
        ],
        extra_sw_routes_file="sw-extra.js",
        auto_precache_static=True,
        csp_policy=memory_csp,
        enable_push=True,
        push_default_title=cfg.app_name,
        push_default_url="/#tab=review",
        push_default_badge="/static/icon.svg",
    )

    def _capabilities_for_user(user: dict[str, Any]) -> dict[str, Any]:
        role = str(user.get("role") or "member")
        return {
            "gemini_configured": bool((cfg.gemini_api_key or "").strip()),
            "admin_subscription_active": role == "admin" and cfg.admin_auth_mode != "api_key",
            "tts_dialects": dict(DIALECT_LABELS),
        }

    def _bootstrap_extra(user: dict[str, Any], request: Request | None = None) -> dict[str, Any]:
        tz_name = resolve_request_tz(
            request,
            suite_tz=effective_suite_tz(suite_prefs_db.get_prefs(user["email"])),
        )
        decks = db.list_decks(user["id"], tz_name=tz_name)
        due_total = sum(int(d["due_total"]) for d in decks)
        return {
            "due_total": due_total,
            "deck_count": len(decks),
            "effective_timezone": tz_name,
            "dialects": dict(DIALECT_LABELS),
        }

    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=require_user_dep,
        on_login=_hydrate_user,
        google_verifier=google_verifier,
        capabilities=_capabilities_for_user,
        extra_builder=_bootstrap_extra,
        suite_builder=lambda user: cfg.suite_payload(user["email"], user["role"]),
        suite_prefs_db=suite_prefs_db,
        sample_provider=build_memory_sample_provider(db, cfg),
    )

    push_status_builder = register_push_routes(
        app,
        settings=cfg,
        get_current_user=require_user_dep,
        push_client=eff_push_client,
        store=db,
        slots=MEMORY_PUSH_SLOTS,
        resolve_tz=lambda req, user: resolve_request_tz(
            req, suite_tz=effective_suite_tz(suite_prefs_db.get_prefs(user["email"]))
        ),
        on_after_sync=lambda user, tz, _req: sync_memory_push_done(
            db, eff_push_client, user=user, tz_name=tz
        ),
        suite_prefs_db=suite_prefs_db,
    )

    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=require_user_dep,
        suite_prefs_db=suite_prefs_db,
        suite_builder=lambda user: cfg.suite_payload(user["email"], user["role"]),
        push_status_builder=push_status_builder,
        ai_notes_config={
            "label": "Card style preferences",
            "placeholder": "Cloze preference, conciseness, or hints",
        },
        usage_builder=lambda user, month, is_admin=False: {
            "mine": db.get_monthly_usage(user["id"], month_key=month),
            **({"app": db.get_monthly_usage(None, month_key=month)} if is_admin else {}),
        },
        data_actions={
            "exports": [
                {"label": "Export JSON", "url": "/api/export?format=json", "format": "json"},
                {"label": "Export CSV", "url": "/api/export?format=csv", "format": "csv"},
            ],
            "print": False,
            "sample": None,
            "reset": None,
        },
        allow_admin_prompt_edit=True,
    )

    register_memory_advisor_routes(
        app,
        cfg=cfg,
        db=db,
        runner=runner,
        proposal_registry=proposal_registry,
        get_current_user=require_user_dep,
        suite_prefs_db=suite_prefs_db,
    )

    for router in ALL_ROUTERS:
        app.include_router(router)

    return app
