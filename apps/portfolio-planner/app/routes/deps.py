"""Shared FastAPI dependencies, upload parsing, overview assembly, and usage limits."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import Request, Response
from pydantic import BaseModel, Field

from app.config import Settings, get_suite_apps_for_user
from app.db import Database
from app.market_data import MarketDataService
from app.portfolio_engine import compute_portfolio_overview
from app.reminders import compute_review_status
from toolbox_core.auth import is_dev_bypass_allowed
from toolbox_core.config import check_usage_budget
from toolbox_core.preferences import SuitePrefsDB, default_finance_defaults, effective_suite_tz
from toolbox_core.tz import resolve_request_tz
from toolbox_core.uploads import parse_multipart_or_json

SESSION_COOKIE = "portfolio_planner_session"
SESSION_SALT = "portfolio-planner-session-v1"
MAX_UPLOAD_BYTES = 25 * 1024 * 1024


class HoldingPayload(BaseModel):
    ticker: str = ""
    name: str = Field(..., min_length=1, max_length=160)
    shares: float | None = None
    price_usd: float | None = None
    market_value_usd: float
    cost_basis_usd: float | None = None
    has_short_term_lots: bool = False
    is_cash: bool = False
    rebalance_policy: str = "normal"
    daf_priority: bool = False
    notes: str = Field(default="", max_length=500)


def get_current_user(request: Request, response: Response) -> dict[str, Any]:
    """Resolve authenticated user via the dependency wired onto ``app.state``."""
    return request.app.state.current_user(request, response)


def request_tz(request: Request, user: Mapping[str, Any] | None = None) -> str:
    """Resolve effective request timezone respecting pinned Suite Preferences."""
    suite_tz: str | None = None
    prefs_db = getattr(request.app.state, "suite_prefs_db", None)
    email = str((user or {}).get("email") or "").strip().lower()
    if isinstance(prefs_db, SuitePrefsDB) and email:
        suite_tz = effective_suite_tz(prefs_db.get_prefs(email))
    return resolve_request_tz(request, suite_tz=suite_tz)


def get_sync_suite_tax_rates(prefs_db: SuitePrefsDB | None, email: str) -> bool:
    if not isinstance(prefs_db, SuitePrefsDB) or not email.strip():
        return True
    ov = prefs_db.get_app_override(email, "portfolio")
    vals = ov.get("values") if isinstance(ov, Mapping) else None
    if isinstance(vals, Mapping) and "sync_suite_tax_rates" in vals:
        return bool(vals["sync_suite_tax_rates"])
    return True


def resolve_effective_policy(
    policy: dict[str, Any],
    *,
    suite_prefs_db: SuitePrefsDB | None = None,
    user_email: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Apply Tier-1 Suite finance tax defaults cleanly when sync is enabled."""
    fin = default_finance_defaults()
    effective = dict(policy)
    sync_enabled = True
    if isinstance(suite_prefs_db, SuitePrefsDB) and user_email.strip():
        prefs = suite_prefs_db.get_prefs(user_email)
        raw_fin = prefs.get("finance_defaults")
        if isinstance(raw_fin, Mapping):
            fin = {**fin, **dict(raw_fin)}
        sync_enabled = get_sync_suite_tax_rates(suite_prefs_db, user_email)

    applied_suite = False
    if sync_enabled:
        if fin.get("ltcg_rate_pct") is not None:
            effective["default_ltcg_rate_pct"] = float(fin["ltcg_rate_pct"])
            applied_suite = True
        if fin.get("stcg_rate_pct") is not None:
            effective["default_stcg_rate_pct"] = float(fin["stcg_rate_pct"])
            applied_suite = True

    effective["sync_suite_tax_rates"] = sync_enabled
    effective["tax_rates_source"] = "suite" if applied_suite else "policy"
    return effective, fin


def public_boot_config(cfg: Settings, *, request: Request | None = None) -> dict[str, Any]:
    dev_allowed = is_dev_bypass_allowed(
        cfg.dev_bypass_email,
        cfg.secure_cookies,
        request=request,
    )
    return {
        "app_key": cfg.app_key,
        "app_name": cfg.app_name,
        "tagline": cfg.tagline,
        "google_oauth_client_id": cfg.google_oauth_client_id,
        "wake_origin": cfg.wake_origin,
        "dev_bypass_enabled": dev_allowed,
        "dev_bypass_active": dev_allowed,
        "dev_bypass_email": cfg.dev_bypass_email if dev_allowed else "",
        "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
        "sentry_environment": cfg.sentry_environment,
        "sentry_release": cfg.sentry_release,
    }


def suite_for_user(cfg: Settings, user: dict[str, Any]) -> dict[str, Any]:
    return get_suite_apps_for_user(
        email=user["email"],
        allowlist_file=cfg.allowlist_file,
        wake_origin=cfg.wake_origin,
        current_app_key="portfolio",
        base_domain=cfg.base_domain,
        user_role=str(user.get("role") or ""),
    )


def parse_bool_flag(raw: Any, *, default: bool = False) -> bool:
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


async def parse_upload_request(
    request: Request,
    *,
    allow_json: bool = False,
    max_file_bytes: int | None = None,
) -> tuple[dict[str, str], tuple[bytes, str, str] | None]:
    """Parse multipart/form-data, x-www-form-urlencoded, or optional JSON via capped streaming parser."""
    limit = MAX_UPLOAD_BYTES if max_file_bytes is None else max_file_bytes
    parsed = await parse_multipart_or_json(
        request,
        max_file_bytes=limit,
        max_total_bytes=limit + 512 * 1024,
        max_files=4,
        allow_json=allow_json,
        file_field_hints=("file", "image", "media"),
    )
    fields = {k: vals[-1] for k, vals in parsed.fields.items() if vals}
    upload = parsed.first_file()
    if upload is None:
        return fields, None
    return fields, (upload.data, upload.filename, upload.content_type)


def safe_filename(name: str) -> str:
    base = Path(name or "statement").name
    clean = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return clean[:100] or "statement"


def delete_disk_file_safely(path_str: str, allowed_root: Path) -> bool:
    if not path_str:
        return False
    try:
        target = Path(path_str).resolve()
        root = allowed_root.resolve()
        target.relative_to(root)
        if target.is_file():
            target.unlink()
            return True
    except (OSError, ValueError):
        pass
    return False


def sse(event_type: str, payload: dict[str, Any]) -> str:
    return f"event: {event_type}\ndata: {json.dumps(payload)}\n\n"


def check_usage_limits(cfg: Settings, db: Database, user: dict[str, Any], *, auth_mode: str) -> None:
    """Enforce monthly app and non-admin member AI token/USD limits via shared budget guard."""
    if auth_mode != "api_key":
        return

    def _monthly_usage_for(scope_email: str | None) -> dict[str, Any]:
        usage = db.monthly_usage(None if scope_email is None else str(user["id"]))
        return {
            "total_tokens": usage.get("total_tokens", 0),
            "cost_usd": usage.get("total_cost_usd", 0.0),
        }

    check_usage_budget(cfg, user, _monthly_usage_for)


def build_full_overview(
    db: Database,
    market: MarketDataService,
    user_id: str,
    pricing_mode: str = "statement",
    today: date | None = None,
    *,
    suite_prefs_db: SuitePrefsDB | None = None,
    user_email: str = "",
) -> dict[str, Any]:
    latest = db.get_latest_snapshots_per_account(user_id)
    all_snaps = db.list_snapshots(user_id)
    buckets = db.list_target_buckets(user_id)
    classifications = db.list_classifications(user_id)
    raw_policy = db.get_policy(user_id)
    policy, suite_finance_defaults = resolve_effective_policy(
        raw_policy,
        suite_prefs_db=suite_prefs_db,
        user_email=user_email,
    )

    symbols = sorted(
        {
            h["ticker"].upper()
            for entry in latest
            for h in entry["holdings"]
            if h.get("ticker") and not h.get("is_cash")
        }
    )
    market_cache = market.get_cached(symbols)

    overview = compute_portfolio_overview(
        latest_account_snaps=latest,
        all_snapshots=all_snaps,
        target_buckets=buckets,
        classifications=classifications,
        policy=policy,
        market_cache=market_cache,
        pricing_mode=pricing_mode,
        today=today,
    )
    overview["policy"] = policy
    overview["suite_finance_defaults"] = suite_finance_defaults
    overview["target_buckets"] = buckets
    overview["classifications"] = classifications
    overview["review_status"] = compute_review_status(policy, overview["accounts"], today=today)
    overview["review_logs"] = db.list_review_logs(user_id, limit=20)
    overview["is_sample_portfolio"] = any(a.get("is_sample") for a in overview["accounts"])
    return overview
