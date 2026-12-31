from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

from app.agent_runner import DockerCoachRunner, FocusAgentRunner
from app.config import (
    Settings,
    get_suite_apps_for_user,
    load_settings,
    make_session_signer,
)
from app.db import FocusDB
from app.db.sample_data import build_focus_sample_provider
from app.extractor import FocusExtractor
from app.proposals import build_proposal_registry
from app.routes import ALL_ROUTERS, register_focus_advisor_routes
from app.routes.deps import AppRuntime, user_tz
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_settings_routes,
    register_shell_routes,
)
from toolbox_core.auth import (
    install_origin_csrf_middleware,
    is_dev_bypass_allowed,
)
from toolbox_core.bridges import BridgeHub, BridgeSpec
from toolbox_core.preferences import SuitePrefsDB
from toolbox_core.push import (
    PushBackgroundDispatcher,
    PushClientError,
    PushReminderSlot,
    WorkerPushClient,
    bind_push_dispatcher,
    build_reminder_rules,
    register_push_routes,
)

logger = logging.getLogger("focus.main")

FOCUS_PUSH_SLOTS: tuple[PushReminderSlot, ...] = (
    PushReminderSlot(
        id="evening",
        label="Daily Focus Check-In",
        description="Log focus, mood, energy, and context tags",
        default_enabled=True,
        default_time="@suite.evening",
        title="Daily Focus Check-In",
        body="Take 15 seconds to log focus, mood, energy, and tags.",
        url="/#tab=log&checkin=1",
        tag="focus-evening-checkin",
        supports_skip_if_done=True,
    ),
    PushReminderSlot(
        id="morning",
        label="Morning Intention & Meds",
        description="Morning intention and medication check-in",
        default_enabled=False,
        default_time="@suite.morning",
        title="Morning Intention & Meds",
        body="Set your morning focus intention and log medications.",
        url="/#tab=log",
        tag="focus-morning-checkin",
        supports_skip_if_done=True,
    ),
)

MAX_WORKER_PUSH_RULES = 8


def build_focus_push_rules(
    db: FocusDB,
    prefs: dict[str, Any],
    user: dict[str, Any],
    suite_prefs: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Merge built-in Focus push slots with per-user custom reminders (capped at Worker's 8-rule limit)."""
    base_rules = build_reminder_rules(
        FOCUS_PUSH_SLOTS,
        prefs,
        app_key="focus",
        suite_prefs=suite_prefs,
    )
    uid = str(user.get("id") or "").strip()
    if not uid:
        return base_rules[:MAX_WORKER_PUSH_RULES]

    custom_rules: list[dict[str, Any]] = []
    seen_ids = {str(r.get("id") or "").lower() for r in base_rules}
    for rem in db.list_reminders(uid, enabled_only=True):
        rid = str(rem.get("id") or "").strip().lower()
        if not rid or rid in seen_ids:
            continue
        seen_ids.add(rid)
        ttype = str(rem.get("target_type") or "custom").strip().lower()
        tid = str(rem.get("target_id") or "").strip().lower()
        if ttype in {"habit", "experiment"} and tid:
            done_slot = tid
        elif ttype == "medication":
            done_slot = "morning"
        elif ttype == "checkin":
            done_slot = "evening"
        else:
            done_slot = rid
        title = str(rem.get("title") or "Focus reminder").strip()[:120]
        body = str(rem.get("body") or "").strip()[:260] or f"Quick check-in: {title}"[:260]
        rule: dict[str, Any] = {
            "id": rid,
            "enabled": True,
            "time": str(rem.get("time_hhmm") or "08:30"),
            "title": title,
            "body": body,
            "url": str(rem.get("url") or "/#tab=habits"),
            "tag": f"focus-{rid}"[:60],
            "skip_if_done": bool(rem.get("skip_if_done", True)),
            "done_slot": done_slot,
        }
        days = rem.get("days_of_week") or []
        if days:
            rule["days_of_week"] = [int(d) for d in days]
        custom_rules.append(rule)

    return (base_rules + custom_rules)[:MAX_WORKER_PUSH_RULES]


__all__ = ["FOCUS_PUSH_SLOTS", "build_focus_push_rules", "create_focus_app"]


def create_focus_app(
    settings: Settings | None = None,
    *,
    coach_runner: DockerCoachRunner | Any | None = None,
    extractor: Any = None,
    push_client: Any = None,
    bridge_hub: BridgeHub | None = None,
    proposal_undo_window_seconds: float = 10.0,
) -> FastAPI:
    cfg = settings or load_settings()
    db = FocusDB(cfg.db_path)
    suite_prefs_db = SuitePrefsDB(cfg.resolve_suite_prefs_db())
    signer = make_session_signer(cfg.app_secret_key)
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    coach = coach_runner or FocusAgentRunner(cfg, proposal_registry=proposal_registry)
    ext = extractor or FocusExtractor(cfg)
    push = push_client or WorkerPushClient(cfg, app_key="focus", slots=FOCUS_PUSH_SLOTS)
    push_dispatcher = PushBackgroundDispatcher(max_workers=2, thread_name_prefix="focus-push")
    bind_push_dispatcher(push, push_dispatcher)
    hub = bridge_hub or BridgeHub(
        "focus",
        settings=cfg,
        bridge_specs=(
            BridgeSpec(
                from_app="health",
                url_env="HEALTH_BRIDGE_URL",
                token_env="HEALTH_BRIDGE_TOKEN",
                name="Health Tracker",
            ),
        ),
    )

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
        push_dispatcher.reopen()
        try:
            yield
        finally:
            await asyncio.to_thread(push_dispatcher.shutdown, wait=True)

    app = FastAPI(title="Focus Lab", docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)
    app.state.suite_prefs_db = suite_prefs_db
    app.state.push_client = push
    app.state.push_dispatcher = push_dispatcher
    app.state.bridge_hub = hub

    install_origin_csrf_middleware(
        app,
        get_allowed_origins=lambda: (
            cfg.app_origin,
            "http://127.0.0.1:8130",
            "http://localhost:8130",
        ),
    )

    static_dir = Path(__file__).resolve().parent / "static"

    register_shell_routes(
        app,
        settings=cfg,
        static_dir=static_dir,
        include_advisor=True,
        extra_precache=[
            "/",
            "/manifest.json",
            "/static/icon.svg",
            "/static/icon-192.png",
            "/static/icon-512.png",
        ],
        sw_cacheable_api_paths=[
            "/api/dashboard",
            "/api/pulses",
            "/api/stamps",
            "/api/catalog/deal",
            "/api/catalog/all",
            "/api/experiments",
        ],
        sw_offline_header="X-Focus-Offline-Cache",
        auto_precache_static=True,
        enable_push=True,
        push_default_title="Focus Lab",
        push_default_url="/#tab=log",
        push_default_badge="/static/icon.svg",
    )

    @app.get("/favicon.ico")
    def favicon() -> FileResponse:
        return FileResponse(
            static_dir / "icon.svg",
            media_type="image/svg+xml",
            headers={"Cache-Control": "no-cache"},
        )

    def _public_config(request: Request | None = None) -> dict[str, Any]:
        dev_bypass = is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request)
        return {
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "wake_origin": cfg.wake_origin,
            "base_domain": cfg.base_domain,
            "has_wake_hub": cfg.has_wake_hub,
            "dev_bypass_enabled": dev_bypass,
            "dev_bypass_active": dev_bypass,
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
            "advisor_enabled": bool(cfg.gemini_api_key or cfg.admin_auth_mode == "antigravity"),
        }

    def _suite_for_user(user: dict[str, Any]) -> dict[str, Any]:
        return get_suite_apps_for_user(
            email=user["email"],
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="focus",
            base_domain=cfg.base_domain,
            user_role=user.get("role", ""),
        )

    def _capabilities_for_user(user: dict[str, Any]) -> dict[str, Any]:
        return {
            "advisor": bool(cfg.gemini_api_key or cfg.admin_auth_mode == "antigravity"),
            "extract": bool(cfg.gemini_api_key),
            "offline": True,
            "push_configured": bool(getattr(push, "configured", False)),
            "health_bridge_configured": "health" in hub.configured_apps(),
            "is_admin": str(user.get("role") or "") == "admin",
        }

    def _hydrate_db_user(user: dict[str, Any]) -> dict[str, Any]:
        uid = str(user.get("uid") or "")
        db_user = db.get_user(uid) if uid else None
        if not db_user:
            raise HTTPException(status_code=401, detail="Sign in required.")
        if user.get("is_sample_workspace") is True:
            live_role: str | None = str(user.get("role") or "member")
        else:
            live_role = cfg.role_for_email(db_user["email"])
        if not live_role:
            raise HTTPException(status_code=401, detail="Sign in required.")
        if live_role != db_user["role"]:
            db_user = db.upsert_user(
                email=db_user["email"],
                name=db_user["name"],
                picture=db_user["picture"],
                role=live_role,
            )
        return db_user

    _current_user = make_current_user_dependency(
        cfg,
        signer,
        on_authenticated=_hydrate_db_user,
        allow_implicit_dev_bypass=False,
        allow_dev_bypass_session_email=False,
        revoked_status_code=401,
        enforce_queue_owner=True,
    )

    def _on_login(user: dict[str, Any]) -> dict[str, Any]:
        return db.upsert_user(
            email=str(user["email"]),
            name=str(user.get("name") or str(user["email"]).split("@")[0]),
            picture=str(user.get("picture") or ""),
            role=str(user["role"]),
        )

    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=_current_user,
        capabilities=_capabilities_for_user,
        extra_builder=lambda _u, request: {"ok": True, "config": _public_config(request)},
        suite_builder=_suite_for_user,
        on_login=_on_login,
        also_auth_me=True,
        include_dev_login=True,
        public_config_extra=lambda request: _public_config(request),
        dev_login_aliases=("/api/auth/dev-login",),
        suite_prefs_db=suite_prefs_db,
        sample_provider=build_focus_sample_provider(db, cfg),
    )

    rt = AppRuntime(
        cfg=cfg,
        db=db,
        signer=signer,
        proposal_registry=proposal_registry,
        coach=coach,
        extractor=ext,
        suite_prefs_db=suite_prefs_db,
        push_client=push,
        push_dispatcher=push_dispatcher,
        bridge_hub=hub,
    )
    app.state.current_user = _current_user
    app.state.runtime = rt

    for router in ALL_ROUTERS:
        app.include_router(router)
    register_focus_advisor_routes(app)

    push_status_builder = register_push_routes(
        app,
        settings=cfg,
        get_current_user=_current_user,
        push_client=push,
        store=db,
        slots=FOCUS_PUSH_SLOTS,
        resolve_tz=lambda req, u: user_tz(rt, req, u["id"], user=u),
        build_rules=lambda prefs, user, suite_prefs: build_focus_push_rules(
            db, prefs, user, suite_prefs
        ),
        user_key_fn=lambda u: str(u["email"]).strip().lower(),
        suite_prefs_db=suite_prefs_db,
    )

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

    def _build_bridges(_user: dict[str, Any], _req: Request) -> dict[str, Any]:
        health_cfg = "health" in hub.configured_apps()
        return {
            "provides": [],
            "consumes": [
                {
                    "from_app": "health",
                    "name": "health_context",
                    "configured": health_cfg,
                    "status": "ok" if health_cfg else "unconfigured",
                    "last_synced_at": "",
                    "refresh_url": "/api/medications/import-health" if health_cfg else "",
                    "refresh_method": "POST",
                    "refresh_body": {},
                }
            ],
        }

    def _on_suite_prefs_changed(
        user: dict[str, Any],
        _suite_prefs: dict[str, Any],
        request: Request,
    ) -> None:
        # Clear any legacy per-app timezone pin so suite timezone governs Focus Lab cleanly
        db.update_profile(user["id"], {"timezone": ""})
        resync_fn = getattr(app.state, "_push_resync_user", None)
        if callable(resync_fn):
            try:
                resync_fn(user, request)
            except (PushClientError, Exception) as exc:  # noqa: BLE001
                logger.warning("Focus push resync after suite settings update skipped: %s", exc)

    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=_current_user,
        suite_prefs_db=suite_prefs_db,
        ai_notes_config={
            "label": "Focus Notes",
            "placeholder": "Schedule, goals, or side effects to note",
            "max_length": 1000,
            "get": lambda user, _req: db.get_profile(user["id"]).get("notes", ""),
            "set": lambda user, notes, _req: db.update_profile(user["id"], {"notes": notes}),
        },
        deep_links=[
            {
                "label": "Customize",
                "description": "Button bars, custom tags, and medications",
                "tab": "setup",
            },
            {
                "label": "Prescriber Summary",
                "description": "Printable clinician summary of logs, meds, and habits",
                "tab": "doctor",
            },
        ],
        push_status_builder=push_status_builder,
        bridges_builder=_build_bridges,
        usage_builder=_build_usage,
        data_actions={
            "exports": [
                {"label": "Export JSON", "url": "/api/export?format=json", "format": "json"},
                {"label": "Export CSV", "url": "/api/export?format=csv", "format": "csv"},
            ],
            "print": False,
            "sample": None,
            "reset": None,
        },
        on_suite_prefs_changed=_on_suite_prefs_changed,
        allow_admin_prompt_edit=True,
        suite_builder=_suite_for_user,
    )

    return app
