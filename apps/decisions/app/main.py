"""FastAPI application factory for Decisions."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

from app.agent_runner import DecisionsAgentRunner
from app.config import Settings, load_settings
from app.db import DecisionsDB
from app.db.sample_data import build_decisions_sample_provider
from app.db.schema import VALID_MODES
from app.guided import GuidedAdvisor
from app.priorities_gen import GeminiPriorityGenerator
from app.proposals import build_proposal_registry
from app.push_reminders import (
    DECISIONS_PUSH_SLOTS,
    build_decisions_reminder_rules,
    build_decisions_test_payload,
    dispatch_all_due_revisit_pushes,
    schedule_revisit_push_check,
)
from app.routes import ALL_ROUTERS, register_decisions_advisor_routes
from app.routes.deps import (
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    capabilities_for_user,
    check_usage_limits,
    extra_bootstrap_for_user,
    public_config_payload,
    suite_for_user,
    user_tz,
)
from app.routes.schemas import (
    DECISION_EXTRACT_SCHEMA,
    DECISION_EXTRACT_SYSTEM_PROMPT,
    postprocess_extracted_decision,
)
from app.shares import build_decisions_share_handlers
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_settings_routes,
    register_shell_routes,
)
from toolbox_core.auth import TokenSigner, install_origin_csrf_middleware
from toolbox_core.gemini_extract import register_extract_endpoint
from toolbox_core.preferences import SuitePrefsDB
from toolbox_core.push import (
    PushBackgroundDispatcher,
    PushClientError,
    WorkerPushClient,
    bind_push_dispatcher,
    register_push_routes,
)
from toolbox_core.shares import WorkerShareClient, register_share_routes

logger = logging.getLogger("decisions.main")

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_decisions_app(
    settings: Settings | None = None,
    coach_runner: Any | None = None,
    priorities_generator: Any | None = None,
    guided_advisor: Any | None = None,
    proposal_undo_window_seconds: float = 10.0,
    push_client: Any | None = None,
    share_client: Any | None = None,
    revisit_check_interval_seconds: float = 900.0,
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
    eff_push_client = push_client or WorkerPushClient(
        cfg,
        app_key="decisions",
        slots=DECISIONS_PUSH_SLOTS,
    )
    push_dispatcher = PushBackgroundDispatcher(max_workers=2, thread_name_prefix="decisions-push")
    bind_push_dispatcher(eff_push_client, push_dispatcher)
    eff_share_client = share_client or WorkerShareClient(cfg, app_key="decisions")

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
        push_dispatcher.reopen()
        bg_task: asyncio.Task[None] | None = None

        async def _revisit_loop() -> None:
            interval = max(30.0, float(revisit_check_interval_seconds))
            while True:
                try:
                    await asyncio.to_thread(
                        dispatch_all_due_revisit_pushes,
                        db,
                        eff_push_client,
                        suite_prefs_db,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Revisit push check tick skipped: %s", exc)
                await asyncio.sleep(interval)

        if revisit_check_interval_seconds > 0 and getattr(eff_push_client, "configured", False):
            bg_task = asyncio.create_task(_revisit_loop())
        try:
            yield
        finally:
            if bg_task is not None:
                bg_task.cancel()
                with suppress(asyncio.CancelledError):
                    await bg_task
            await asyncio.to_thread(push_dispatcher.shutdown, wait=True)

    app = FastAPI(title="Decisions", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)
    app.state.settings = cfg
    app.state.db = db
    app.state.suite_prefs_db = suite_prefs_db
    app.state.signer = signer
    app.state.proposal_registry = proposal_registry
    app.state.coach = coach
    app.state.prio_gen = prio_gen
    app.state.guide = guide
    app.state.push_client = eff_push_client
    app.state.push_dispatcher = push_dispatcher
    app.state.share_client = eff_share_client

    install_origin_csrf_middleware(app, get_allowed_origins=(cfg.app_origin,))

    register_shell_routes(
        app,
        settings=cfg,
        static_dir=STATIC_DIR,
        include_advisor=True,
        extra_precache=["/", "/manifest.json", "/static/icon.svg"],
        sw_cacheable_api_paths=["/api/decisions", "/api/templates", "/api/calibration"],
        auto_precache_static=True,
        enable_push=True,
        push_default_title="Decisions",
        push_default_url="/#tab=journal",
        push_default_badge="/static/icon.svg",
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
        capabilities=lambda user: capabilities_for_user(
            cfg,
            user,
            push_configured=bool(getattr(eff_push_client, "configured", False)),
            share_enabled=bool(getattr(eff_share_client, "configured", False)),
        ),
        extra_builder=lambda user, request: extra_bootstrap_for_user(cfg, db, user, request),
        suite_builder=lambda user: suite_for_user(cfg, user),
        on_login=_on_login,
        also_auth_me=True,
        include_dev_login=True,
        public_config_extra=lambda request: public_config_payload(cfg, request=request),
        dev_login_aliases=("/api/auth/dev-login",),
        suite_prefs_db=suite_prefs_db,
        sample_provider=build_decisions_sample_provider(db, cfg),
    )

    push_status_builder = register_push_routes(
        app,
        settings=cfg,
        get_current_user=_current_user,
        push_client=eff_push_client,
        store=db,
        slots=DECISIONS_PUSH_SLOTS,
        resolve_tz=lambda req, user: user_tz(req, db, user["id"], user=user),
        build_rules=build_decisions_reminder_rules,
        on_after_sync=lambda user, tz, _req: schedule_revisit_push_check(
            db,
            eff_push_client,
            push_dispatcher,
            suite_prefs_db,
            user,
            tz_override=tz,
        ),
        build_test_payload=lambda user, tz, _req: build_decisions_test_payload(db, user, tz),
        user_key_fn=lambda u: str(u["email"]).strip().lower(),
        suite_prefs_db=suite_prefs_db,
    )

    decisions_card_builders, decisions_preview_builders = build_decisions_share_handlers(db)
    share_status_builder = register_share_routes(
        app,
        settings=cfg,
        get_current_user=_current_user,
        share_client=eff_share_client,
        store=db,
        card_builders=decisions_card_builders,
        preview_builders=decisions_preview_builders,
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
        request: Request,
    ) -> None:
        # Clear any legacy per-app timezone pin so suite timezone/auto mode takes effect cleanly
        db.update_profile(user["id"], timezone="")
        resync_fn = getattr(app.state, "_push_resync_user", None)
        if callable(resync_fn):
            try:
                resync_fn(user, request)
            except (PushClientError, Exception) as exc:  # noqa: BLE001
                logger.warning("Decisions push resync after suite settings update skipped: %s", exc)

    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=_current_user,
        suite_prefs_db=suite_prefs_db,
        push_status_builder=push_status_builder,
        share_status_builder=share_status_builder,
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
            "print": True,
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
