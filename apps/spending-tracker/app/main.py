"""FastAPI entrypoint for Spending Tracker (backed by toolbox_core shared routes & UI chassis)."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

from app.agent_runner import SpendingAgentRunner
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import Database
from app.db.sample_data import build_spending_sample_provider
from app.duplicate_reviewer import DuplicateReviewManager, GeminiDuplicateReviewer
from app.extractor import GeminiReceiptExtractor
from app.parsers import get_custom_hook_errors, normalize_merchant
from app.portfolio_bridge import fetch_portfolio_context
from app.proposals import build_proposal_registry
from app.routes import AppDeps, register_spending_routers
from app.routes.deps import MAX_UPLOAD_BYTES
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_settings_routes,
    register_shell_routes,
)
from toolbox_core.auth import (
    TokenSigner,
    install_origin_csrf_middleware,
    is_dev_bypass_allowed,
)
from toolbox_core.bridges import BridgeHub
from toolbox_core.overrides import get_override_errors
from toolbox_core.preferences import SuitePrefsDB
from toolbox_core.proposals import DEFAULT_UNDO_WINDOW_SECONDS
from toolbox_core.sample_workspace import is_sample_user

logger = logging.getLogger("spending_tracker.main")

STATIC_DIR = Path(__file__).resolve().parent / "static"
SESSION_COOKIE = "spending_tracker_session"
_SESSION_SALT = "spending-tracker-session-v1"

_CACHEABLE_API_PATHS: tuple[str, ...] = (
    "/api/bootstrap",
    "/api/me",
    "/api/overview",
    "/api/transactions",
    "/api/rules",
    "/api/imports",
    "/api/accounts",
    "/api/categories",
)


def create_spending_app(
    settings: Settings | None = None,
    extractor: Any | None = None,
    duplicate_reviewer: Any | None = None,
    *,
    proposal_undo_window_seconds: float = DEFAULT_UNDO_WINDOW_SECONDS,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    db.renormalize_all_users_merchant_keys(normalize_merchant)
    suite_prefs_db = SuitePrefsDB(cfg.resolve_suite_prefs_db())
    signer = TokenSigner(
        cfg.app_secret_key,
        cookie_name=SESSION_COOKIE,
        salt=_SESSION_SALT,
    )
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    bridge_hub = BridgeHub("spending", settings=cfg)
    runner = SpendingAgentRunner(
        cfg,
        proposal_registry=proposal_registry,
        bridge_hub=bridge_hub,
    )
    receipt_extractor = extractor if extractor is not None else GeminiReceiptExtractor(cfg)
    dup_reviewer = duplicate_reviewer if duplicate_reviewer is not None else GeminiDuplicateReviewer(cfg)
    dup_review_enabled = (duplicate_reviewer is not None) or bool(cfg.gemini_api_key.strip())
    dup_review_manager = DuplicateReviewManager(
        db,
        cfg,
        dup_reviewer,
        enabled=dup_review_enabled,
    )

    app = FastAPI(title="Spending Tracker", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = cfg
    app.state.db = db
    app.state.suite_prefs_db = suite_prefs_db
    app.state.runner = runner
    app.state.proposal_registry = proposal_registry
    app.state.bridge_hub = bridge_hub
    app.state.extractor = receipt_extractor
    app.state.duplicate_reviewer = dup_reviewer
    app.state.duplicate_review_manager = dup_review_manager

    install_origin_csrf_middleware(app, get_allowed_origins=(cfg.spending_origin,))

    def _public_boot_config(request: Request | None = None) -> dict[str, Any]:
        dev_allowed = is_dev_bypass_allowed(
            cfg.dev_bypass_email,
            cfg.secure_cookies,
            request=request,
        )
        return {
            "app_key": cfg.app_key,
            "app_name": "Spending Tracker",
            "tagline": cfg.tagline,
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "wake_origin": cfg.wake_origin,
            "base_domain": cfg.base_domain,
            "has_wake_hub": bool(cfg.wake_origin),
            "dev_bypass_enabled": dev_allowed,
            "dev_bypass_active": dev_allowed,
            "dev_bypass_email": cfg.dev_bypass_email if dev_allowed else "",
            "categorize_model": cfg.categorize_model,
            "categorize_max_workers": cfg.categorize_max_workers,
            "portfolio_bridge_configured": bool(cfg.portfolio_bridge_url and cfg.portfolio_bridge_token),
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
        }

    def _transform_index_html(html: str, _static_url: Callable[[str], str]) -> str:
        boot_json = json.dumps(_public_boot_config()).replace("</", "<\\/")
        return html.replace("__BOOT_CONFIG_JSON__", boot_json)

    # ── Shared Shell Routes (UI Chassis, Content-Hashed Static, PWA SW & Manifest) ──
    register_shell_routes(
        app,
        settings=cfg,
        static_dir=STATIC_DIR,
        include_advisor=True,
        extra_precache=["/", "/manifest.json", "/static/icon.svg"],
        sw_cacheable_api_paths=_CACHEABLE_API_PATHS,
        sw_offline_header="X-Toolbox-Offline-Cache",
        auto_precache_static=True,
        html_transform=_transform_index_html,
    )

    @app.get("/favicon.ico")
    def favicon() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "icon.svg",
            media_type="image/svg+xml",
            headers={"Cache-Control": "no-cache"},
        )

    # ── Authentication & Bootstrap ────────────────────────────────────────────
    def _hydrate_db_user(session_user: dict[str, Any]) -> dict[str, Any]:
        uid = str(session_user.get("uid") or "")
        user = db.get_user(uid) if uid else None
        if not user:
            raise HTTPException(status_code=401, detail="User record not found.")
        role = str(session_user.get("role") or user["role"])
        if user["role"] != role:
            db.update_user_role(user["id"], role)
            user["role"] = role
        return user

    get_current_user = make_current_user_dependency(
        cfg,
        signer,
        on_authenticated=_hydrate_db_user,
        allow_implicit_dev_bypass=False,
        allow_dev_bypass_session_email=True,
        revoked_status_code=403,
        enforce_queue_owner=True,
    )

    def _upsert_login_user(profile: dict[str, Any]) -> dict[str, Any]:
        email = str(profile["email"])
        return db.upsert_user(
            email=email,
            name=str(profile.get("name") or email.split("@")[0].title()),
            picture=str(profile.get("picture") or ""),
            role=str(profile["role"]),
        )

    def _suite_builder(user: dict[str, Any]) -> dict[str, Any]:
        return get_suite_apps_for_user(
            email=user["email"],
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="spending",
            base_domain=cfg.base_domain,
            user_role=str(user.get("role") or ""),
        )

    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=get_current_user,
        on_login=_upsert_login_user,
        also_auth_me=True,
        include_dev_login=True,
        public_config_extra=lambda request: _public_boot_config(request=request),
        dev_login_aliases=("/api/auth/dev-login",),
        suite_builder=_suite_builder,
        suite_prefs_db=suite_prefs_db,
        sample_provider=build_spending_sample_provider(db, cfg),
        capabilities={
            "advisor": True,
            "proposals_undo": True,
            "receipt_autofill": True,
            "categorize_swarm": True,
            "portfolio_bridge": bool(cfg.portfolio_bridge_url and cfg.portfolio_bridge_token),
            "offline_queue": True,
        },
    )

    def _get_app_settings(user: dict[str, Any]) -> dict[str, Any]:
        st = db.get_settings(user["id"])
        return {
            "llc_label": str(st.get("llc_label") or "LLC"),
            "opaque_threshold_usd": float(st.get("opaque_threshold_usd") or 250.0),
        }

    def _patch_app_settings(user: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
        patch: dict[str, Any] = {}
        if "llc_label" in values:
            lbl = str(values["llc_label"] or "").strip()
            if len(lbl) > 40:
                raise ValueError("llc_label must be at most 40 characters.")
            patch["llc_label"] = lbl or "LLC"
        if "opaque_threshold_usd" in values and values["opaque_threshold_usd"] is not None:
            raw_thr = values["opaque_threshold_usd"]
            if isinstance(raw_thr, bool):
                raise ValueError("opaque_threshold_usd must be a number.")
            thr = float(raw_thr)
            if thr < 0 or thr > 100000:
                raise ValueError("opaque_threshold_usd must be between 0 and 100000.")
            patch["opaque_threshold_usd"] = thr
        if patch:
            db.update_settings(user["id"], patch)
        return _get_app_settings(user)

    def _bridges_builder(user: dict[str, Any]) -> dict[str, Any]:
        p_configured = bool(cfg.portfolio_bridge_url and cfg.portfolio_bridge_token)
        if p_configured:
            ctx = fetch_portfolio_context(cfg, str(user["email"]))
            if ctx.get("connected") and ctx.get("found"):
                status = "ok"
            elif ctx.get("connected"):
                status = "empty"
            else:
                status = "error"
            last_synced = str(ctx.get("as_of_date") or "")
        else:
            status = "unconfigured"
            last_synced = ""
        return {
            "provides": [
                {
                    "name": "spending_context",
                    "active": bool(cfg.internal_context_token),
                }
            ],
            "consumes": [
                {
                    "from_app": "portfolio",
                    "name": "portfolio_context",
                    "configured": p_configured,
                    "status": status,
                    "last_synced_at": last_synced,
                    "refresh_url": "/api/portfolio-context" if p_configured else "",
                    "refresh_method": "GET",
                }
            ],
        }

    def _usage_builder(user: dict[str, Any], month: str, is_admin: bool = False) -> dict[str, Any]:
        me_u = db.monthly_usage(user["id"], month_key=month)
        app_u = None
        if is_admin:
            tot = db.monthly_usage(None, month_key=month)
            app_u = {
                "total_tokens": tot["total_tokens"],
                "cost_usd": tot["cost_usd"],
                "by_user": db.monthly_usage_by_user(month),
            }
        return {
            "supported": True,
            "me": {
                "total_tokens": me_u["total_tokens"],
                "cost_usd": me_u["cost_usd"],
            },
            "app": app_u,
        }

    def _data_actions(user: dict[str, Any]) -> dict[str, Any]:
        accounts = db.list_accounts(user["id"], include_archived=True)
        has_sample = any(bool(a.get("is_sample")) for a in accounts)
        has_any = len(accounts) > 0
        return {
            "exports": [
                {"label": "Export JSON", "url": "/api/export?format=json"},
                {"label": "Export CSV", "url": "/api/export?format=csv"},
                {"label": "Tax Summary CSV", "url": "/api/export?format=tax_csv"},
            ],
            "print": True,
            "sample": None
            if is_sample_user(user)
            else {
                "active": has_sample,
                "seed_url": "" if has_any else "/api/demo/seed",
                "clear_url": "/api/data/clear",
                "clear_method": "POST",
                "clear_body": {"scope": "sample"},
            },
            "reset": {
                "label": "Reset All Data",
                "description": "Deletes all accounts, transactions, imports, and custom rules.",
                "url": "/api/data/clear",
                "method": "POST",
                "body": {"scope": "all"},
                "confirm_title": "Reset all spending data?",
                "confirm_message": "Permanently deletes all accounts, transactions, imports, and custom merchant rules.",
            },
        }

    def _custom_hooks_builder(_user: dict[str, Any]) -> list[dict[str, Any]]:
        hooks: list[dict[str, Any]] = []
        env_override = os.environ.get("SPENDING_CUSTOM_PARSERS_FILE", "").strip()
        default_hook_path = Path(__file__).resolve().parents[1] / "data" / "custom_parsers.py"
        hook_path = (
            Path(env_override).expanduser()
            if env_override
            else cfg.data_dir / "custom_parsers.py"
        )
        if hook_path.is_file():
            errs = (
                get_custom_hook_errors()
                if (env_override or hook_path.resolve() == default_hook_path.resolve())
                else []
            )
            hooks.append(
                {
                    "filename": "custom_parsers.py",
                    "status": "error" if errs else "ok",
                    "error": "; ".join(errs),
                }
            )
        else:
            hooks.append(
                {
                    "filename": "custom_parsers.py",
                    "status": "inactive",
                    "error": "",
                }
            )
        override_errs = get_override_errors(cfg.data_dir)
        if cfg.data_dir.is_dir():
            for p in sorted(cfg.data_dir.iterdir()):
                if p.name in {"custom_prompt.md", "custom_parsers.py"} or not p.name.startswith("custom_"):
                    continue
                err = override_errs.get(p.name, "")
                hooks.append({"filename": p.name, "status": "error" if err else "ok", "error": err})
        return hooks

    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=get_current_user,
        suite_prefs_db=suite_prefs_db,
        suite_builder=_suite_builder,
        app_schema=[
            {
                "key": "llc_label",
                "type": "text",
                "label": "Business / LLC display name",
                "placeholder": "LLC",
                "max_length": 40,
                "default": "LLC",
            },
            {
                "key": "opaque_threshold_usd",
                "type": "number",
                "label": "Opaque triage threshold ($)",
                "min": 0,
                "max": 100000,
                "step": 25,
                "default": 250,
            },
        ],
        get_app_settings=_get_app_settings,
        patch_app_settings=_patch_app_settings,
        ai_notes_config={
            "label": "Life & Planning Notes",
            "placeholder": "Business run rate, major plans, tax bracket",
            "max_length": 16000,
            "get": lambda user: db.get_settings(user["id"]).get("life_notes") or "",
            "set": lambda user, notes: db.update_settings(user["id"], {"life_notes": notes}),
        },
        deep_links=[
            {
                "label": "Rules",
                "description": "Categories, merchant rules, and transfer matching",
                "tab": "settings",
                "hash": "#tab=settings",
            },
        ],
        bridges_builder=_bridges_builder,
        usage_builder=_usage_builder,
        data_actions=_data_actions,
        custom_hooks_builder=_custom_hooks_builder,
        allow_admin_prompt_edit=True,
    )

    # ── Domain Routers ────────────────────────────────────────────────────────
    deps = AppDeps(
        settings=cfg,
        db=db,
        runner=runner,
        proposal_registry=proposal_registry,
        bridge_hub=bridge_hub,
        extractor=receipt_extractor,
        duplicate_reviewer=dup_reviewer,
        duplicate_review_manager=dup_review_manager,
        get_current_user=get_current_user,
        suite_prefs_db=suite_prefs_db,
    )
    register_spending_routers(app, deps)

    return app


__all__ = [
    "MAX_UPLOAD_BYTES",
    "SESSION_COOKIE",
    "STATIC_DIR",
    "DuplicateReviewManager",
    "create_spending_app",
]
