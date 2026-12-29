"""Shared FastAPI dependencies, upload parsing, overview assembly, and usage limits."""

from __future__ import annotations

import json
import re
from datetime import date
from email.parser import BytesParser
from email.policy import default as email_default_policy
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.config import Settings, get_suite_apps_for_user
from app.db import Database
from app.market_data import MarketDataService
from app.portfolio_engine import compute_portfolio_overview
from app.reminders import compute_review_status
from toolbox_core.auth import is_dev_bypass_allowed
from toolbox_core.config import check_usage_budget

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
    notes: str = ""


def get_current_user(request: Request, response: Response) -> dict[str, Any]:
    """Resolve authenticated user via the dependency wired onto ``app.state``."""
    return request.app.state.current_user(request, response)


def public_boot_config(cfg: Settings, *, request: Request | None = None) -> dict[str, Any]:
    dev_enabled = bool(cfg.dev_bypass_email and not cfg.secure_cookies)
    return {
        "app_key": cfg.app_key,
        "app_name": cfg.app_name,
        "tagline": cfg.tagline,
        "google_oauth_client_id": cfg.google_oauth_client_id,
        "wake_origin": cfg.wake_origin,
        "dev_bypass_enabled": dev_enabled,
        "dev_bypass_active": is_dev_bypass_allowed(
            cfg.dev_bypass_email,
            cfg.secure_cookies,
            request=request,
        ),
        "dev_bypass_email": cfg.dev_bypass_email if dev_enabled else "",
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
) -> tuple[dict[str, str], tuple[bytes, str, str] | None]:
    """Parse multipart/form-data, x-www-form-urlencoded, or optional JSON without requiring python-multipart."""
    content_type = (request.headers.get("content-type") or "").lower()
    fields: dict[str, str] = {}
    uploaded_file: tuple[bytes, str, str] | None = None

    if allow_json and ("application/json" in content_type or not content_type):
        raw_body = await request.body()
        if raw_body:
            try:
                body = json.loads(raw_body.decode("utf-8"))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Invalid JSON request body.") from exc
            if not isinstance(body, dict):
                raise HTTPException(status_code=400, detail="Request body must be a JSON object.")
            for k, v in body.items():
                if v is not None:
                    fields[str(k)] = str(v) if not isinstance(v, bool) else ("true" if v else "false")
        return fields, None

    if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        try:
            form = await request.form()
            for key, val in form.multi_items():
                if not isinstance(val, str):
                    raw_filename = str(getattr(val, "filename", "") or "")
                    raw_mime = str(getattr(val, "content_type", "") or "")
                    if uploaded_file is None and (raw_filename or raw_mime or key in {"file", "image", "media"}):
                        raw_bytes = await val.read()
                        uploaded_file = (bytes(raw_bytes), raw_filename, raw_mime)
                else:
                    fields[str(key)] = val
            return fields, uploaded_file
        except (RuntimeError, AssertionError) as exc:
            if "python-multipart" not in str(exc):
                raise HTTPException(status_code=400, detail="Could not parse form payload.") from exc
            raw_body = await request.body()
            if "multipart/form-data" in content_type:
                raw_ct = request.headers.get("content-type") or ""
                header_bytes = f"Content-Type: {raw_ct}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1")
                msg = BytesParser(policy=email_default_policy).parsebytes(header_bytes + raw_body)
                if msg.is_multipart():
                    for part in msg.iter_parts():
                        raw_disp = part.get_param("name", header="content-disposition")
                        disp_str = raw_disp[2] if isinstance(raw_disp, tuple) else (raw_disp or "")
                        disp_name = disp_str.strip()
                        part_filename = part.get_filename() or ""
                        raw_payload = part.get_payload(decode=True)
                        payload_bytes = raw_payload if isinstance(raw_payload, bytes) else b""
                        if part_filename or disp_name.lower() in {"file", "image", "media"}:
                            if uploaded_file is None:
                                uploaded_file = (payload_bytes, part_filename, part.get_content_type() or "")
                        elif disp_name:
                            fields[disp_name] = payload_bytes.decode("utf-8", errors="replace")
            else:
                parsed = parse_qs(raw_body.decode("utf-8", errors="replace"), keep_blank_values=True)
                for k, vals in parsed.items():
                    fields[k] = vals[0] if vals else ""
            return fields, uploaded_file

    raise HTTPException(
        status_code=415,
        detail="Unsupported Content-Type. Send multipart/form-data or application/json.",
    )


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
) -> dict[str, Any]:
    latest = db.get_latest_snapshots_per_account(user_id)
    all_snaps = db.list_snapshots(user_id)
    buckets = db.list_target_buckets(user_id)
    classifications = db.list_classifications(user_id)
    policy = db.get_policy(user_id)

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
    overview["target_buckets"] = buckets
    overview["classifications"] = classifications
    overview["review_status"] = compute_review_status(policy, overview["accounts"], today=today)
    overview["is_sample_portfolio"] = any(a.get("is_sample") for a in overview["accounts"])
    return overview
