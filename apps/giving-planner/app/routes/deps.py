"""Shared FastAPI route dependencies, session/auth helpers, and multipart parsing."""

from __future__ import annotations

import re
from typing import Any

from fastapi import Request, Response

from app.analytics import compute_overview
from app.config import Settings, get_suite_apps_for_user
from app.db import Database
from app.portfolio_bridge import fetch_portfolio_context
from toolbox_core.app_routes import check_usage_budget
from toolbox_core.auth import DEFAULT_SESSION_MAX_AGE, TokenSigner, is_dev_bypass_allowed
from toolbox_core.bootstrap import build_bootstrap_payload
from toolbox_core.bridges import BridgeHub
from toolbox_core.config import touch_activity
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.uploads import parse_multipart_or_json

SESSION_COOKIE = "giving_planner_session"
SESSION_SALT = "giving-planner-session-v1"
SESSION_MAX_AGE = DEFAULT_SESSION_MAX_AGE

SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
ALLOWED_ORG_DOC_EXTENSIONS: frozenset[str] = frozenset(
    {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".txt", ".csv"}
)


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Database:
    return request.app.state.db


def get_runner(request: Request) -> Any:
    return request.app.state.runner


def get_signer(request: Request) -> TokenSigner:
    return request.app.state.signer


def get_proposal_registry(request: Request) -> ProposalRegistry:
    return request.app.state.proposal_registry


def get_bridge_hub(request: Request) -> BridgeHub:
    return request.app.state.bridge_hub


def get_applied_proposals_cache(request: Request) -> dict[tuple[str, str], dict[str, Any]]:
    return request.app.state.applied_proposals_cache


def get_current_user(request: Request, response: Response) -> dict[str, Any]:
    return request.app.state.current_user(request, response)


def touch_app_activity(cfg: Settings) -> None:
    touch_activity(cfg.activity_touch_path, data_dir=cfg.data_dir)


def public_boot_config(cfg: Settings, *, request: Request | None = None) -> dict[str, Any]:
    dev_bypass = is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request)
    return {
        "app_key": "giving",
        "app_name": "Giving Planner",
        "google_oauth_client_id": cfg.google_oauth_client_id,
        "dev_bypass_enabled": dev_bypass,
        "dev_bypass_active": dev_bypass,
        "wake_origin": cfg.wake_origin,
        "base_domain": cfg.base_domain,
        "has_wake_hub": bool(cfg.wake_origin),
        "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
        "sentry_environment": cfg.sentry_environment,
        "sentry_release": cfg.sentry_release,
    }


def set_session_cookie(response: Response, signer: TokenSigner, cfg: Settings, user: dict[str, Any]) -> None:
    token = signer.sign_session(user["id"], user["email"], user["role"])
    signer.set_session_cookie(response, token, secure=cfg.secure_cookies)


def suite_for_user(cfg: Settings, user: dict[str, Any]) -> dict[str, Any]:
    return get_suite_apps_for_user(
        email=user["email"],
        allowlist_file=cfg.allowlist_file,
        wake_origin=cfg.wake_origin,
        current_app_key="giving",
        base_domain=cfg.base_domain,
        user_role=str(user.get("role") or ""),
    )


def user_capabilities(cfg: Settings, _user: dict[str, Any]) -> dict[str, Any]:
    return {
        "advisor": True,
        "propublica_990": True,
        "gemini_extract": bool(cfg.gemini_api_key),
        "portfolio_bridge": bool(cfg.portfolio_bridge_url and cfg.portfolio_bridge_token),
    }


def user_bootstrap_extra(cfg: Settings, db: Database, user: dict[str, Any]) -> dict[str, Any]:
    return {
        "settings": db.get_user_settings(user["id"]),
        "usage": db.get_monthly_usage(user["id"]),
        "limits": cfg.effective_limits(),
    }


def bootstrap_for_user(cfg: Settings, db: Database, user: dict[str, Any]) -> dict[str, Any]:
    return build_bootstrap_payload(
        "giving",
        user["email"],
        is_admin=(str(user.get("role") or "") == "admin"),
        user_name=str(user.get("name") or ""),
        user_role=str(user.get("role") or "member"),
        user_extra={"id": user["id"], "picture": user.get("picture", "")},
        suite=suite_for_user(cfg, user),
        capabilities=user_capabilities(cfg, user),
        extra=user_bootstrap_extra(cfg, db, user),
    )


def build_user_overview(
    cfg: Settings,
    db: Database,
    user: dict[str, Any],
    *,
    timeframe: str = "12m",
    year: int | None = None,
    channel: str = "all",
    custom_from: str = "",
    custom_to: str = "",
    include_portfolio: bool = True,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    uid = user["id"]
    orgs = db.list_orgs(uid)
    causes = db.list_causes(uid)
    grants = db.list_grants(uid)
    contribs = db.list_contributions(uid)
    ckpts = db.list_daf_checkpoints(uid)
    slates = db.list_slates(uid)
    user_settings = db.get_user_settings(uid)
    p_ctx = fetch_portfolio_context(cfg, user["email"]) if include_portfolio else None
    overview = compute_overview(
        orgs=orgs,
        causes=causes,
        all_grants=grants,
        all_contributions=contribs,
        checkpoints=ckpts,
        slates=slates,
        settings=user_settings,
        portfolio_context=p_ctx,
        timeframe=timeframe,
        year=year,
        channel=channel,
        custom_from=custom_from,
        custom_to=custom_to,
    )
    return overview, p_ctx


def check_usage_limits(cfg: Settings, db: Database, user: dict[str, Any], *, auth_mode: str) -> None:
    if auth_mode != "api_key":
        return
    check_usage_budget(
        cfg,
        user,
        lambda email: db.get_monthly_usage(user["id"] if email else None),
    )


def estimate_cost_usd(usage: dict[str, int], model: str) -> float:
    inp = int(usage.get("input_tokens") or 0)
    out = int(usage.get("output_tokens") or 0)
    cached = int(usage.get("cached_tokens") or 0)
    uncached = max(0, inp - cached)
    low_m = (model or "").lower()
    if "neon" in low_m or "pro" in low_m:
        return round((uncached * 1.25 + cached * 0.3125 + out * 10.0) / 1_000_000.0, 5)
    return round((uncached * 0.30 + cached * 0.075 + out * 2.50) / 1_000_000.0, 5)


def parse_bool_flag(raw: Any, default: bool = True) -> bool:
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return default
    val = str(raw).strip().lower()
    if val in {"0", "false", "no", "off"}:
        return False
    if val in {"1", "true", "yes", "on"}:
        return True
    return default


async def parse_form_and_files(
    request: Request,
    *,
    max_file_bytes: int = 20 * 1024 * 1024,
    max_total_bytes: int | None = None,
    max_files: int = 20,
) -> tuple[dict[str, str], list[tuple[str, str, bytes, str]]]:
    """Parse multipart/form-data, x-www-form-urlencoded, or JSON via capped streaming parser."""
    parsed = await parse_multipart_or_json(
        request,
        max_file_bytes=max_file_bytes,
        max_total_bytes=max_total_bytes,
        max_files=max_files,
        allow_json=True,
        file_field_hints=("file", "files", "image", "media"),
    )
    fields = {k: vals[-1] for k, vals in parsed.fields.items() if vals}
    files = [(f.field_name or "file", f.filename, f.data, f.content_type) for f in parsed.files]
    return fields, files
