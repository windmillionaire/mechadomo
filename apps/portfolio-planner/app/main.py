"""FastAPI application factory for Portfolio Planner."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException

from app.agent_runner import PortfolioAgentRunner
from app.config import Settings, load_settings
from app.db import Database
from app.db.sample_data import build_portfolio_sample_provider
from app.extractor import GeminiHoldingExtractor
from app.market_data import MarketDataService
from app.privacy import get_custom_hook_errors
from app.proposals import build_proposal_registry
from app.routes import (
    accounts_router,
    advisor_router,
    imports_router,
    portfolio_router,
    rebalance_whatif_router,
    register_portfolio_advisor_routes,
    system_router,
)
from app.routes.deps import (
    SESSION_COOKIE,
    SESSION_SALT,
    get_sync_suite_tax_rates,
    public_boot_config,
    suite_for_user,
)
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_settings_routes,
    register_shell_routes,
)
from toolbox_core.auth import TokenSigner, install_origin_csrf_middleware
from toolbox_core.bridges import BridgeHub
from toolbox_core.config import format_model_tier_label
from toolbox_core.overrides import get_override_errors
from toolbox_core.preferences import SuitePrefsDB
from toolbox_core.sample_workspace import is_sample_user

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_portfolio_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    suite_prefs_db = SuitePrefsDB(cfg.resolve_suite_prefs_db())
    signer = TokenSigner(
        cfg.app_secret_key,
        cookie_name=SESSION_COOKIE,
        salt=SESSION_SALT,
    )
    market = MarketDataService(db, tiingo_api_key=cfg.tiingo_api_key)
    proposal_registry = build_proposal_registry(undo_window_seconds=10.0)
    bridge_hub = BridgeHub("portfolio", settings=cfg)
    runner = PortfolioAgentRunner(cfg, proposal_registry=proposal_registry, bridge_hub=bridge_hub)
    extractor = GeminiHoldingExtractor(cfg)

    def _hydrate_db_user(claims_user: dict[str, Any]) -> dict[str, Any]:
        uid = str(claims_user.get("uid") or "")
        user = db.get_user(uid) if uid else db.get_user_by_email(str(claims_user.get("email") or ""))
        if not user:
            raise HTTPException(status_code=401, detail="User record not found.")
        live_role = str(claims_user.get("role") or user["role"])
        if user["role"] != live_role:
            db.update_user_role(user["id"], live_role)
            user["role"] = live_role
        return user

    current_user = make_current_user_dependency(
        cfg,
        signer,
        on_authenticated=_hydrate_db_user,
        allow_implicit_dev_bypass=False,
        allow_dev_bypass_session_email=True,
        revoked_status_code=403,
    )

    app = FastAPI(title="Portfolio Planner", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = cfg
    app.state.db = db
    app.state.suite_prefs_db = suite_prefs_db
    app.state.signer = signer
    app.state.current_user = current_user
    app.state.market = market
    app.state.proposal_registry = proposal_registry
    app.state.bridge_hub = bridge_hub
    app.state.runner = runner
    app.state.extractor = extractor

    install_origin_csrf_middleware(app, get_allowed_origins=lambda: (cfg.origin,))

    def _transform_index_html(html: str, _static_url: Callable[[str], str]) -> str:
        boot_json = json.dumps(public_boot_config(cfg)).replace("</", "<\\/")
        return html.replace("__BOOT_CONFIG_JSON__", boot_json)

    register_shell_routes(
        app,
        settings=cfg,
        static_dir=STATIC_DIR,
        include_advisor=True,
        extra_precache=["/", "/manifest.json", "/static/icon.svg"],
        sw_cacheable_api_paths=[
            "/api/portfolio/overview",
            "/api/rebalance/plans",
            "/api/whatif/scenarios",
        ],
        auto_precache_static=True,
        html_transform=_transform_index_html,
    )

    def _suite_builder(user: dict[str, Any]) -> dict[str, Any]:
        if is_sample_user(user):
            actor_email = str(user.get("actor_email") or user["email"])
            sim_role = str(user.get("role") or "member")
            suite = suite_for_user(cfg, {**user, "email": actor_email})
            return {**suite, "is_admin": sim_role == "admin"}
        return suite_for_user(cfg, user)

    def _bootstrap_extra(user: dict[str, Any]) -> dict[str, Any]:
        suite = _suite_builder(user)
        suite_ai_tier = str(suite_prefs_db.get_prefs(str(user["email"])).get("ai_tier") or "auto")
        resolved_model = cfg.resolve_auto_model(str(user["role"]), workflow="chat", tier=suite_ai_tier)
        return {
            "market_data_provider": market.primary_provider,
            "default_model": format_model_tier_label(resolved_model),
            "suite_apps": suite["suite_apps"],
            "wake_origin": suite["wake_origin"],
            "is_admin": suite["is_admin"],
        }

    def _on_login(user: dict[str, Any]) -> dict[str, Any]:
        return db.upsert_user(
            email=str(user["email"]),
            name=str(user.get("name") or str(user["email"]).split("@")[0]),
            picture=str(user.get("picture") or ""),
            role=str(user.get("role") or "member"),
        )

    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=current_user,
        capabilities={
            "advisor": True,
            "pwa": True,
            "feedback": True,
            "gemini_extract": bool(cfg.gemini_api_key),
            "market_data_provider": market.primary_provider,
        },
        extra_builder=_bootstrap_extra,
        suite_builder=_suite_builder,
        on_login=_on_login,
        include_dev_login=True,
        public_config_extra=lambda request: public_boot_config(cfg, request=request),
        suite_prefs_db=suite_prefs_db,
        sample_provider=build_portfolio_sample_provider(db, cfg),
    )

    def _get_app_settings(user: dict[str, Any]) -> dict[str, Any]:
        return {
            "sync_suite_tax_rates": get_sync_suite_tax_rates(suite_prefs_db, str(user["email"])),
        }

    def _patch_app_settings(user: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
        if "sync_suite_tax_rates" in values:
            enabled = bool(values["sync_suite_tax_rates"])
            suite_prefs_db.update_app_override(
                str(user["email"]),
                "portfolio",
                values={"sync_suite_tax_rates": enabled},
            )
            if enabled:
                fin = suite_prefs_db.get_prefs(str(user["email"])).get("finance_defaults") or {}
                pol_patch: dict[str, Any] = {}
                if fin.get("ltcg_rate_pct") is not None:
                    pol_patch["default_ltcg_rate_pct"] = float(fin["ltcg_rate_pct"])
                if fin.get("stcg_rate_pct") is not None:
                    pol_patch["default_stcg_rate_pct"] = float(fin["stcg_rate_pct"])
                if pol_patch:
                    db.update_policy(user["id"], pol_patch)
        return _get_app_settings(user)

    def _on_suite_prefs_changed(user: dict[str, Any], suite_prefs: dict[str, Any]) -> None:
        if not get_sync_suite_tax_rates(suite_prefs_db, str(user["email"])):
            return
        fin = suite_prefs.get("finance_defaults") if isinstance(suite_prefs, dict) else None
        if not isinstance(fin, dict):
            return
        pol_patch: dict[str, Any] = {}
        if fin.get("ltcg_rate_pct") is not None:
            pol_patch["default_ltcg_rate_pct"] = float(fin["ltcg_rate_pct"])
        if fin.get("stcg_rate_pct") is not None:
            pol_patch["default_stcg_rate_pct"] = float(fin["stcg_rate_pct"])
        if pol_patch:
            db.update_policy(user["id"], pol_patch)

    def _bridges_builder(_user: dict[str, Any]) -> dict[str, Any]:
        return {
            "provides": [
                {
                    "name": "portfolio_context",
                    "active": bool(cfg.internal_context_token),
                }
            ],
            "consumes": [],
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
        accounts = db.list_accounts(user["id"])
        has_sample = any(bool(a.get("is_sample")) for a in accounts)
        has_any = len(accounts) > 0
        return {
            "exports": [
                {"label": "Export JSON", "url": "/api/export?format=json"},
                {"label": "Export CSV", "url": "/api/export?format=csv"},
            ],
            "print": True,
            "sample": None
            if is_sample_user(user)
            else {
                "active": has_sample,
                "seed_url": "" if has_any else "/api/demo/seed",
                "clear_url": "/api/portfolio/clear",
                "clear_method": "POST",
                "clear_body": {"scope": "sample"},
            },
            "reset": {
                "label": "Reset All Data",
                "description": "Deletes accounts, snapshots, plans, and What-If scenarios.",
                "url": "/api/portfolio/clear",
                "method": "POST",
                "body": {"scope": "all"},
                "confirm_title": "Reset all portfolio data?",
                "confirm_message": "Removes all accounts, snapshots, checklists, and What-If scenarios. Targets and policy settings are kept.",
            },
        }

    def _custom_hooks_builder(_user: dict[str, Any]) -> list[dict[str, Any]]:
        hooks: list[dict[str, Any]] = []
        env_override = os.environ.get("PORTFOLIO_CUSTOM_PARSERS_FILE", "").strip()
        default_hook_path = Path(__file__).resolve().parents[1] / "data" / "custom_broker_parsers.py"
        hook_path = (
            Path(env_override).expanduser()
            if env_override
            else cfg.data_dir / "custom_broker_parsers.py"
        )
        if hook_path.is_file():
            errs = (
                get_custom_hook_errors()
                if (env_override or hook_path.resolve() == default_hook_path.resolve())
                else []
            )
            hooks.append(
                {
                    "filename": "custom_broker_parsers.py",
                    "status": "error" if errs else "ok",
                    "error": "; ".join(errs),
                }
            )
        else:
            hooks.append(
                {
                    "filename": "custom_broker_parsers.py",
                    "status": "inactive",
                    "error": "",
                }
            )
        override_errs = get_override_errors(cfg.data_dir)
        if cfg.data_dir.is_dir():
            for p in sorted(cfg.data_dir.iterdir()):
                if p.name in {"custom_prompt.md", "custom_broker_parsers.py"} or not p.name.startswith("custom_"):
                    continue
                err = override_errs.get(p.name, "")
                hooks.append({"filename": p.name, "status": "error" if err else "ok", "error": err})
        return hooks

    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=current_user,
        suite_prefs_db=suite_prefs_db,
        suite_builder=_suite_builder,
        app_schema=[
            {
                "key": "sync_suite_tax_rates",
                "type": "switch",
                "label": "Use Suite tax rate defaults",
                "help": "Apply LTCG and STCG rates from Suite defaults.",
                "default": True,
            },
        ],
        get_app_settings=_get_app_settings,
        patch_app_settings=_patch_app_settings,
        ai_notes_config={
            "label": "Investment Policy (IPS) Notes",
            "placeholder": "Rebalancing rules, sleeve caps, tax placement",
            "max_length": 4000,
            "get": lambda user: db.get_policy(user["id"]).get("ips_notes") or "",
            "set": lambda user, notes: db.update_policy(user["id"], {"ips_notes": notes}),
        },
        deep_links=[
            {
                "label": "Targets",
                "description": "Allocation targets, guardrails, and review cadence",
                "tab": "targets",
                "hash": "#tab=targets",
            },
        ],
        bridges_builder=_bridges_builder,
        usage_builder=_usage_builder,
        data_actions=_data_actions,
        custom_hooks_builder=_custom_hooks_builder,
        on_suite_prefs_changed=_on_suite_prefs_changed,
        allow_admin_prompt_edit=True,
    )

    app.include_router(system_router)
    app.include_router(portfolio_router)
    app.include_router(accounts_router)
    app.include_router(imports_router)
    app.include_router(rebalance_whatif_router)
    app.include_router(advisor_router)
    register_portfolio_advisor_routes(app)

    return app


create_app = create_portfolio_app
