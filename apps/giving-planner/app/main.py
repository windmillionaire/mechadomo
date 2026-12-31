"""FastAPI application factory for Giving Planner."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.routing import APIRoute

from app.agent_runner import GivingAgentRunner
from app.config import Settings, load_settings
from app.db import Database
from app.db.sample_data import build_giving_sample_provider
from app.parsers import get_custom_hook_errors
from app.portfolio_bridge import build_bridge_hub, fetch_portfolio_context
from app.proposals import build_proposal_registry
from app.routes import ALL_ROUTERS, register_giving_advisor_routes
from app.routes.deps import (
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    SESSION_SALT,
    get_sync_suite_tax_rates,
    public_boot_config,
    suite_for_user,
    user_bootstrap_extra,
    user_capabilities,
)
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_settings_routes,
    register_shell_routes,
)
from toolbox_core.auth import TokenSigner, install_origin_csrf_middleware
from toolbox_core.preferences import SuitePrefsDB
from toolbox_core.sample_workspace import is_sample_user

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_giving_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    suite_prefs_db = SuitePrefsDB(cfg.resolve_suite_prefs_db())
    signer = TokenSigner(
        cfg.app_secret_key,
        cookie_name=SESSION_COOKIE,
        salt=SESSION_SALT,
        max_age_seconds=SESSION_MAX_AGE,
    )
    proposal_registry = build_proposal_registry()
    bridge_hub = build_bridge_hub(cfg)
    runner = GivingAgentRunner(cfg, proposal_registry=proposal_registry, bridge_hub=bridge_hub)

    app = FastAPI(title="Giving Planner", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = cfg
    app.state.db = db
    app.state.suite_prefs_db = suite_prefs_db
    app.state.signer = signer
    app.state.runner = runner
    app.state.proposal_registry = proposal_registry
    app.state.bridge_hub = bridge_hub

    install_origin_csrf_middleware(app, get_allowed_origins=(cfg.giving_origin,))

    def _inject_boot(rendered: str, _static_url: Callable[[str], str]) -> str:
        boot_json = json.dumps(public_boot_config(cfg)).replace("</", "<\\/")
        return rendered.replace("__BOOT_CONFIG_JSON__", boot_json)

    register_shell_routes(
        app,
        settings=cfg,
        static_dir=STATIC_DIR,
        include_advisor=True,
        extra_precache=["/", "/manifest.json", "/static/icon.svg"],
        extra_sw_routes_file="sw-extra.js",
        auto_precache_static=True,
        html_transform=_inject_boot,
    )

    index_route = next(
        (r for r in app.routes if isinstance(r, APIRoute) and r.path == "/"),
        None,
    )

    @app.get("/orgs/{org_id}", response_class=HTMLResponse)
    def org_dossier_page(org_id: str = "") -> HTMLResponse:
        _ = org_id
        if index_route is not None:
            return index_route.endpoint()
        return HTMLResponse(content="", status_code=404)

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
            raise HTTPException(status_code=401, detail="User not found.")
        role = str(claims_user.get("role") or user.get("role") or "member")
        if role != user.get("role"):
            user = db.upsert_user(
                email=user["email"],
                name=user.get("name", ""),
                picture=user.get("picture", ""),
                role=role,
            )
        return user

    _current_user = make_current_user_dependency(
        cfg,
        signer,
        on_authenticated=_hydrate_db_user,
        allow_implicit_dev_bypass=False,
        allow_dev_bypass_session_email=True,
        revoked_status_code=403,
    )

    app.state.current_user = _current_user

    def _on_login(user: dict[str, Any]) -> dict[str, Any]:
        return db.upsert_user(
            email=str(user["email"]),
            name=str(user.get("name") or "Local Developer"),
            picture=str(user.get("picture") or ""),
            role=str(user["role"]),
        )

    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=_current_user,
        capabilities=lambda user: user_capabilities(cfg, user),
        extra_builder=lambda user: user_bootstrap_extra(cfg, db, user, suite_prefs_db=suite_prefs_db),
        suite_builder=lambda user: suite_for_user(cfg, user),
        on_login=_on_login,
        also_auth_me=True,
        include_dev_login=True,
        public_config_extra=lambda request: public_boot_config(cfg, request=request),
        dev_login_aliases=("/api/auth/dev-login",),
        suite_prefs_db=suite_prefs_db,
        sample_provider=build_giving_sample_provider(db, cfg),
    )

    def _get_app_settings(user: dict[str, Any]) -> dict[str, Any]:
        st = db.get_user_settings(user["id"])
        return {
            "daf_provider": str(st.get("daf_provider") or ""),
            "annual_giving_target_usd": float(st.get("annual_giving_target_usd") or 0.0),
            "target_pct_of_portfolio": float(st.get("target_pct_of_portfolio") or 0.0),
            "review_cadence_months": int(st.get("review_cadence_months") or 12),
            "sync_suite_tax_rates": get_sync_suite_tax_rates(suite_prefs_db, str(user["email"])),
        }

    def _patch_app_settings(user: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
        patch: dict[str, Any] = {}
        if "daf_provider" in values:
            prov = str(values["daf_provider"] or "").strip()
            if len(prov) > 80:
                raise ValueError("daf_provider must be at most 80 characters.")
            patch["daf_provider"] = prov
        if "annual_giving_target_usd" in values and values["annual_giving_target_usd"] is not None:
            raw_amt = values["annual_giving_target_usd"]
            if isinstance(raw_amt, bool):
                raise ValueError("annual_giving_target_usd must be a number.")
            amt = float(raw_amt)
            if amt < 0 or amt > 100_000_000:
                raise ValueError("annual_giving_target_usd must be between 0 and 100000000.")
            patch["annual_giving_target_usd"] = amt
        if "target_pct_of_portfolio" in values and values["target_pct_of_portfolio"] is not None:
            raw_pct = values["target_pct_of_portfolio"]
            if isinstance(raw_pct, bool):
                raise ValueError("target_pct_of_portfolio must be a number.")
            pct = float(raw_pct)
            if pct < 0 or pct > 100:
                raise ValueError("target_pct_of_portfolio must be between 0 and 100.")
            patch["target_pct_of_portfolio"] = pct
        if "review_cadence_months" in values and values["review_cadence_months"] is not None:
            raw_cad = values["review_cadence_months"]
            if isinstance(raw_cad, bool):
                raise ValueError("review_cadence_months must be an integer.")
            cad = int(raw_cad)
            if cad < 1 or cad > 60:
                raise ValueError("review_cadence_months must be between 1 and 60.")
            patch["review_cadence_months"] = cad
        if "sync_suite_tax_rates" in values:
            enabled = bool(values["sync_suite_tax_rates"])
            suite_prefs_db.update_app_override(
                str(user["email"]),
                "giving",
                values={"sync_suite_tax_rates": enabled},
            )
            if enabled:
                fin = suite_prefs_db.get_prefs(str(user["email"])).get("finance_defaults") or {}
                if fin.get("marginal_tax_rate_pct") is not None:
                    patch["marginal_fed_state_rate_pct"] = float(fin["marginal_tax_rate_pct"])
                if fin.get("ltcg_rate_pct") is not None:
                    patch["ltcg_rate_pct"] = float(fin["ltcg_rate_pct"])
        if patch:
            db.update_user_settings(user["id"], patch)
        return _get_app_settings(user)

    def _on_suite_prefs_changed(user: dict[str, Any], suite_prefs: dict[str, Any]) -> None:
        if not get_sync_suite_tax_rates(suite_prefs_db, str(user["email"])):
            return
        fin = suite_prefs.get("finance_defaults") if isinstance(suite_prefs, dict) else None
        if not isinstance(fin, dict):
            return
        patch: dict[str, Any] = {}
        if fin.get("marginal_tax_rate_pct") is not None:
            patch["marginal_fed_state_rate_pct"] = float(fin["marginal_tax_rate_pct"])
        if fin.get("ltcg_rate_pct") is not None:
            patch["ltcg_rate_pct"] = float(fin["ltcg_rate_pct"])
        if patch:
            db.update_user_settings(user["id"], patch)

    def _bridges_builder(user: dict[str, Any]) -> dict[str, Any]:
        p_configured = bool(cfg.portfolio_bridge_url and cfg.portfolio_bridge_token)
        if p_configured:
            ctx = fetch_portfolio_context(cfg, str(user["email"]))
            is_connected = bool(ctx.get("connected") or ctx.get("ok"))
            if is_connected and ctx.get("found"):
                status = "ok"
            elif is_connected:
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
                    "name": "giving_context",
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
        me_u = db.get_monthly_usage(user["id"], month_key=month)
        app_u = None
        if is_admin:
            tot = db.get_monthly_usage(None, month_key=month)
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
        st = db.get_user_settings(user["id"])
        has_sample = bool(st.get("is_sample_data"))
        has_any = db.has_user_data(user["id"])
        return {
            "exports": [
                {"label": "Export JSON", "url": "/api/export?format=json"},
                {"label": "Export Grants CSV", "url": "/api/export?format=csv"},
                {"label": "Export Tax Summary CSV", "url": "/api/export?format=tax_csv"},
            ],
            "print": True,
            "sample": None
            if is_sample_user(user)
            else {
                "active": has_sample,
                "seed_url": "" if has_any else "/api/sample/seed",
                "clear_url": "/api/sample/clear",
                "clear_method": "POST",
                "clear_body": {"force": False},
            },
            "reset": {
                "label": "Reset All Data",
                "description": "Permanently removes organizations, grants, contributions, checkpoints, slates, and uploaded documents.",
                "url": "/api/sample/clear",
                "method": "POST",
                "body": {"force": True},
                "confirm_title": "Reset all giving data?",
                "confirm_message": "Permanently remove all organizations, grants, contributions, checkpoints, slates, and uploaded documents from your workspace?",
            },
        }

    def _custom_hooks_builder(_user: dict[str, Any]) -> list[dict[str, Any]]:
        hooks: list[dict[str, Any]] = []
        env_override = os.environ.get("GIVING_CUSTOM_PARSERS_FILE", "").strip()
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
        if cfg.data_dir.is_dir():
            for entry in sorted(cfg.data_dir.iterdir()):
                if entry.name.startswith("custom_") and entry.name not in {"custom_prompt.md", "custom_parsers.py"}:
                    hooks.append(
                        {
                            "filename": entry.name,
                            "status": "ok",
                            "error": "",
                        }
                    )
        return hooks

    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=_current_user,
        suite_prefs_db=suite_prefs_db,
        suite_builder=lambda user: suite_for_user(cfg, user),
        app_schema=[
            {
                "key": "daf_provider",
                "type": "text",
                "label": "DAF Provider",
                "placeholder": "e.g. Schwab Charitable",
            },
            {
                "key": "annual_giving_target_usd",
                "type": "number",
                "label": "Annual Giving Target ($)",
                "min": 0,
                "step": 100,
            },
            {
                "key": "target_pct_of_portfolio",
                "type": "number",
                "label": "Target % of Portfolio",
                "min": 0,
                "max": 100,
                "step": 0.1,
                "help": "Annual giving goal as a percentage of total portfolio value.",
            },
            {
                "key": "review_cadence_months",
                "type": "number",
                "label": "Org Re-Audit Cadence (Months)",
                "min": 1,
                "max": 60,
                "step": 1,
            },
            {
                "key": "sync_suite_tax_rates",
                "type": "switch",
                "label": "Sync tax rates from Suite Finance Defaults",
                "help": "Use Suite marginal and LTCG rates for charitable tax-leverage math.",
            },
        ],
        get_app_settings=_get_app_settings,
        patch_app_settings=_patch_app_settings,
        ai_notes_config={
            "label": "Giving Thesis & Principles",
            "description": "Shared with the AI Giving Advisor for charity audits and grant slates.",
            "placeholder": "Cause priorities, evidence bar, sunsetting rules…",
            "get": lambda user: str(db.get_user_settings(user["id"]).get("thesis_notes") or ""),
            "set": lambda user, text: db.update_user_settings(user["id"], {"thesis_notes": text}),
        },
        deep_links=[
            {
                "label": "Thesis",
                "description": "Giving thesis, tax rates, and cause bucket weights",
                "tab": "thesis",
                "hash": "#tab=thesis",
            }
        ],
        bridges_builder=_bridges_builder,
        usage_builder=_usage_builder,
        data_actions=_data_actions,
        custom_hooks_builder=_custom_hooks_builder,
        on_suite_prefs_changed=_on_suite_prefs_changed,
        allow_admin_prompt_edit=True,
    )

    register_giving_advisor_routes(
        app,
        cfg=cfg,
        db=db,
        proposal_registry=proposal_registry,
        bridge_hub=bridge_hub,
        get_current_user_dep=_current_user,
    )

    for router in ALL_ROUTERS:
        app.include_router(router)

    return app


create_app = create_giving_app

__all__ = ["STATIC_DIR", "create_app", "create_giving_app"]
