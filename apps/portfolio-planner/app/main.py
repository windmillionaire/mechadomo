from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import os
import re
import time
from datetime import UTC, date, datetime
from email.parser import BytesParser
from email.policy import default as email_default_policy
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.agent_runner import PortfolioAgentRunner
from app.auth import SESSION_COOKIE, SESSION_MAX_AGE, AuthError, TokenSigner, verify_google_credential
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import Database, new_id, normalize_symbol_key
from app.extractor import ExtractionError, GeminiHoldingExtractor, normalize_screenshot_bytes
from app.market_data import MarketDataService, _is_quotable_symbol
from app.portfolio_engine import (
    analyze_whatif_scenario,
    apply_completed_plan_as_interim_snapshots,
    compute_portfolio_overview,
)
from app.privacy import (
    extract_pdf_text,
    infer_account_classification,
    mask_account_number,
    parse_csv_statement,
    suggest_classification,
)
from app.prompts import (
    StreamingProposalSanitizer,
    build_advisor_prompt,
    build_statement_extraction_prompt,
    extract_proposals_from_response,
    extract_statement_json,
)
from app.proposals import (
    PortfolioProposalContext,
    build_proposal_registry,
    ensure_canonical_envelope,
)
from app.reminders import compute_review_status, generate_review_ics
from app.tz import resolve_request_tz, today_in_tz, today_iso_in_tz
from toolbox_core.agent_runner import ToolboxAgentRunner, format_recovery_transcript
from toolbox_core.auth import healthz_response, install_origin_csrf_middleware
from toolbox_core.bootstrap import register_bootstrap_routes
from toolbox_core.bridges import BridgeHub, verify_internal_bridge_request
from toolbox_core.config import touch_activity
from toolbox_core.csv_safe import sanitize_csv_row
from toolbox_core.overrides import load_custom_prompt
from toolbox_core.proposals import ProposalError, ProposalUndoExpiredError
from toolbox_core.ui import mount_app_static, mount_toolbox_ui, sw_response, toolbox_ui_head_tags

logger = logging.getLogger("portfolio_planner.main")

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_UPLOAD_BYTES = 25 * 1024 * 1024


# ── Pydantic Models ───────────────────────────────────────────────────────────


class GoogleAuthRequest(BaseModel):
    credential: str


class DevLoginRequest(BaseModel):
    email: str = ""


class AccountCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    institution: str = Field(default="", max_length=80)
    account_mask: str = Field(default="", max_length=24)
    account_type: str = Field(default="taxable_brokerage")
    tax_bucket: str = Field(default="taxable")
    is_auto_rebalancing: bool = False
    notes: str = Field(default="", max_length=500)


class AccountUpdateRequest(BaseModel):
    name: str | None = None
    institution: str | None = None
    account_mask: str | None = None
    account_type: str | None = None
    tax_bucket: str | None = None
    is_auto_rebalancing: bool | None = None
    notes: str | None = None
    archived: bool | None = None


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


class HoldingUpdateRequest(BaseModel):
    ticker: str | None = None
    name: str | None = None
    shares: float | None = None
    price_usd: float | None = None
    market_value_usd: float | None = None
    cost_basis_usd: float | None = None
    has_short_term_lots: bool | None = None
    is_cash: bool | None = None
    rebalance_policy: str | None = None
    daf_priority: bool | None = None
    notes: str | None = None


class SnapshotCreateRequest(BaseModel):
    as_of_date: str = ""
    source_type: str = "manual"
    reported_total_usd: float | None = None
    notes: str = ""
    holdings: list[HoldingPayload]


class TargetBucketPayload(BaseModel):
    id: str = ""
    parent_id: str | None = None
    slug: str = ""
    name: str = Field(..., min_length=1, max_length=80)
    target_pct: float = Field(ge=0.0, le=100.0)
    is_flyer_sleeve: bool = False
    preferred_tax_bucket: str = "any"
    proxy_tickers: list[str] = Field(default_factory=list)
    color: str = "#1c6b5e"


class TargetsReplaceRequest(BaseModel):
    buckets: list[TargetBucketPayload]


class OutsideAssetPayload(BaseModel):
    id: str = ""
    name: str = Field(..., min_length=1, max_length=100)
    category: str = "primary_residence"
    estimated_value_usd: float = Field(default=0.0, ge=0.0)
    debt_usd: float = Field(default=0.0, ge=0.0)
    annual_cashflow_usd: float | None = None
    notes: str = ""


class PolicyUpdateRequest(BaseModel):
    review_cadence: str | None = None
    last_reviewed_at: str | None = None
    drift_abs_threshold_pct: float | None = None
    drift_rel_threshold_pct: float | None = None
    max_flyer_sleeve_pct: float | None = None
    max_single_stock_pct: float | None = None
    max_sector_pct: float | None = None
    default_ltcg_rate_pct: float | None = None
    default_stcg_rate_pct: float | None = None
    min_trade_usd: float | None = None
    legacy_handling_mode: str | None = None
    whatif_basis: str | None = None
    current_age: int | None = Field(default=None, ge=1, le=120)
    annual_spending_usd: float | None = Field(default=None, ge=0.0)
    other_annual_income_usd: float | None = Field(default=None, ge=0.0)
    outside_assets: list[OutsideAssetPayload] | None = None
    ips_notes: str | None = None


class SplitItem(BaseModel):
    bucket_id: str
    weight_pct: float = Field(gt=0.0, le=100.0)


class ClassificationUpsertRequest(BaseModel):
    symbol_key: str = Field(..., min_length=1, max_length=80)
    display_name: str = ""
    asset_kind: str = "etf"
    splits: list[SplitItem]
    expense_ratio_pct: float | None = None
    sector: str = ""


class StagedImportUpdateRequest(BaseModel):
    parsed_payload: dict[str, Any] | None = None
    delete_raw_on_commit: bool | None = None


class StagedImportCommitRequest(BaseModel):
    parsed_payload: dict[str, Any] | None = None
    delete_raw_on_commit: bool | None = None


class StageRowsRequest(BaseModel):
    account_name: str = Field(default="Quick Paste Import", max_length=120)
    existing_account_id: str = ""
    institution: str = Field(default="", max_length=80)
    as_of_date: str = ""
    tax_bucket: str = "taxable"
    source_label: str = Field(default="Quick Paste", max_length=120)
    holdings: list[HoldingPayload] = Field(..., min_length=1)


class RebalanceActionCreateRequest(BaseModel):
    account_id: str | None = None
    account_name: str = ""
    institution: str = ""
    tax_bucket: str = "taxable"
    action: str = "buy"
    ticker: str
    target_ticker: str = ""
    bucket_id: str = ""
    bucket_name: str = ""
    amount_usd: float = Field(gt=0.0)
    est_shares: float | None = None
    est_price_usd: float | None = None
    rationale: str = ""
    tax_note: str = ""
    est_tax_usd: float = 0.0
    notes: str = ""


class RebalancePlanCreateRequest(BaseModel):
    title: str = ""
    mode: str = "manual"
    new_cash_usd: float = Field(default=0.0, ge=0.0)
    daf_gift_usd: float = Field(default=0.0, ge=0.0)
    cash_withdraw_usd: float = Field(default=0.0, ge=0.0)
    min_trade_usd: float | None = Field(default=None, ge=0.0)
    pricing_mode: str = "statement"
    empty: bool = True
    summary: dict[str, Any] | None = None
    actions: list[RebalanceActionCreateRequest] = Field(default_factory=list)


class RebalanceActionUpdateRequest(BaseModel):
    account_id: str | None = None
    is_completed: bool | None = None
    executed_amount_usd: float | None = Field(default=None, gt=0.0)
    est_price_usd: float | None = Field(default=None, gt=0.0)
    amount_usd: float | None = Field(default=None, gt=0.0)
    action: str | None = None
    notes: str | None = None
    rationale: str | None = None
    tax_note: str | None = None
    bucket_name: str | None = None
    ticker: str | None = None


class WhatIfAnalyzeRequest(BaseModel):
    ticker: str = Field(..., min_length=1, max_length=16)
    funding_source: str = "new_cash"
    target_account_id: str = ""
    trim_holding_id: str = ""
    sizing_mode: str = "pct_portfolio"
    sizing_value: float = Field(default=1.5, ge=0.0)
    pricing_mode: str = "statement"
    refresh_market: bool = True


class WhatIfSaveRequest(WhatIfAnalyzeRequest):
    id: str = ""
    name: str = ""
    notes: str = ""
    last_result: dict[str, Any] = Field(default_factory=dict)


class WhatIfPromoteRequest(BaseModel):
    plan_id: str = ""
    ticker: str
    funding_source: str = "new_cash"
    target_account_id: str = ""
    trim_holding_id: str = ""
    trade_usd: float = Field(gt=0.0)
    est_shares: float | None = None
    est_price_usd: float | None = None
    rationale: str = ""
    tax_note: str = ""
    est_funding_tax_usd: float = 0.0


class PortfolioClearRequest(BaseModel):
    scope: str = Field(pattern="^(sample|all)$")


class ChatStreamRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=40000)
    thread_id: str = ""
    pricing_mode: str = "statement"
    context: dict[str, Any] = Field(default_factory=dict)
    attachments: list[dict[str, str]] = Field(default_factory=list)


class BatchApplyProposalsRequest(BaseModel):
    proposal_ids: list[str] = Field(default_factory=list)


class DismissProposalsRequest(BaseModel):
    proposal_id: str = ""
    proposal_ids: list[str] = Field(default_factory=list)
    reason: str = ""


# ── Helpers ───────────────────────────────────────────────────────────────────


def _parse_bool_flag(raw: Any, *, default: bool = False) -> bool:
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


async def _parse_upload_request(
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
                if hasattr(val, "read"):
                    raw_filename = str(getattr(val, "filename", "") or "")
                    raw_mime = str(getattr(val, "content_type", "") or "")
                    if uploaded_file is None and (raw_filename or raw_mime or key in {"file", "image", "media"}):
                        raw_bytes = await val.read()
                        uploaded_file = (raw_bytes, raw_filename, raw_mime)
                else:
                    fields[str(key)] = str(val)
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
                        disp_name = (part.get_param("name", header="content-disposition") or "").strip()
                        part_filename = part.get_filename() or ""
                        payload = part.get_payload(decode=True) or b""
                        if part_filename or disp_name.lower() in {"file", "image", "media"}:
                            if uploaded_file is None:
                                uploaded_file = (payload, part_filename, part.get_content_type() or "")
                        elif disp_name:
                            fields[disp_name] = payload.decode("utf-8", errors="replace")
            else:
                parsed = parse_qs(raw_body.decode("utf-8", errors="replace"), keep_blank_values=True)
                for k, vals in parsed.items():
                    fields[k] = vals[0] if vals else ""
            return fields, uploaded_file

    raise HTTPException(
        status_code=415,
        detail="Unsupported Content-Type. Send multipart/form-data or application/json.",
    )


def _touch_activity(settings: Settings) -> None:
    touch_activity(settings.activity_touch_path, data_dir=settings.data_dir)


def _safe_filename(name: str) -> str:
    base = Path(name or "statement").name
    clean = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return clean[:100] or "statement"


def _delete_disk_file_safely(path_str: str, allowed_root: Path) -> bool:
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


def _sse(event_type: str, payload: dict[str, Any]) -> str:
    return f"event: {event_type}\ndata: {json.dumps(payload)}\n\n"


def _build_full_overview(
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


# ── App Factory ───────────────────────────────────────────────────────────────


def create_portfolio_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    signer = TokenSigner(cfg.app_secret_key)
    market = MarketDataService(db, tiingo_api_key=cfg.tiingo_api_key)
    proposal_registry = build_proposal_registry(undo_window_seconds=10.0)
    bridge_hub = BridgeHub("portfolio", settings=cfg)
    runner = PortfolioAgentRunner(cfg, proposal_registry=proposal_registry, bridge_hub=bridge_hub)
    extractor = GeminiHoldingExtractor(cfg)

    app = FastAPI(title="Portfolio Planner", version="0.1.0")
    app.state.settings = cfg
    app.state.db = db
    app.state.market = market
    app.state.proposal_registry = proposal_registry
    app.state.bridge_hub = bridge_hub
    app.state.runner = runner
    app.state.extractor = extractor

    mount_toolbox_ui(app)
    static_url = mount_app_static(app, STATIC_DIR)

    install_origin_csrf_middleware(app, get_allowed_origins=lambda: (cfg.portfolio_origin,))

    def get_current_user(request: Request) -> dict[str, Any]:
        token = request.cookies.get(SESSION_COOKIE)
        if not token:
            raise HTTPException(status_code=401, detail="Authentication required.")
        data = signer.verify_session(token)
        if not data:
            raise HTTPException(status_code=401, detail="Session expired. Please sign in again.")
        email = str(data.get("email") or "").strip().lower()
        live_role = cfg.role_for_email(email)
        if not live_role and not (cfg.dev_bypass_email and email == cfg.dev_bypass_email):
            raise HTTPException(status_code=403, detail="Access removed from allowlist.")
        role = live_role or str(data.get("role") or "admin")
        user = db.get_user(str(data["uid"]))
        if not user:
            raise HTTPException(status_code=401, detail="User record not found.")
        if user["role"] != role:
            db.update_user_role(user["id"], role)
            user["role"] = role
        _touch_activity(cfg)
        return user

    def _set_session_cookie(response: Response, user: dict[str, Any]) -> None:
        token = signer.sign_session(user["id"], user["email"], user["role"])
        response.set_cookie(
            key=SESSION_COOKIE,
            value=token,
            max_age=SESSION_MAX_AGE,
            httponly=True,
            secure=cfg.secure_cookies,
            samesite="lax",
            path="/",
        )

    def _public_boot_config() -> dict[str, Any]:
        return {
            "app_name": "Portfolio Planner",
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "wake_origin": cfg.wake_origin,
            "dev_bypass_enabled": bool(cfg.dev_bypass_email and not cfg.secure_cookies),
            "dev_bypass_email": cfg.dev_bypass_email if (cfg.dev_bypass_email and not cfg.secure_cookies) else "",
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
        }

    # ── Health & Static Frontend ──────────────────────────────────────────────

    @app.get("/healthz")
    def healthz() -> Response:
        return healthz_response(wake_origin=cfg.wake_origin)

    @app.get("/internal/context")
    def internal_portfolio_context(
        request: Request,
        email: str = Query(..., min_length=3, max_length=254),
    ) -> dict[str, Any]:
        """Read-only localhost summary bridge for sibling apps (e.g. Spending Tracker)."""
        verify_internal_bridge_request(request, cfg.internal_context_token)

        norm_email = email.strip().lower()
        user = db.get_user_by_email(norm_email)
        if not user:
            return {"found": False, "email": norm_email}

        overview = _build_full_overview(db, market, user["id"], pricing_mode="statement")
        policy = overview.get("policy") or {}
        all_holdings = overview.get("holdings") or []
        fi_cash_usd = round(
            sum(
                float(h.get("effective_value_usd") or 0.0)
                for h in all_holdings
                if h.get("is_cash")
                or h.get("asset_kind") in {"bond", "cash"}
                or any(
                    k in str(sp.get("bucket_name") or "").lower()
                    for sp in (h.get("splits") or [])
                    for k in ("bond", "treasur", "tips", "cash")
                )
            ),
            2,
        )
        outside_assets = policy.get("outside_assets") or []
        total_out_val = sum(float(a.get("estimated_value_usd") or 0.0) for a in outside_assets)
        total_out_debt = sum(float(a.get("debt_usd") or 0.0) for a in outside_assets)
        net_outside = round(max(0.0, total_out_val - total_out_debt), 2)
        total_investable = round(float(overview.get("total_value_usd") or 0.0), 2)
        as_of_dates = sorted(
            str(a.get("as_of_date") or "")
            for a in (overview.get("accounts") or [])
            if a.get("as_of_date")
        )
        return {
            "found": True,
            "email": norm_email,
            "as_of_date": as_of_dates[-1] if as_of_dates else "",
            "is_sample_portfolio": bool(overview.get("is_sample_portfolio")),
            "total_investable_usd": total_investable,
            "core_investable_usd": round(float(overview.get("core_value_usd") or total_investable), 2),
            "legacy_value_usd": round(float(overview.get("legacy_value_usd") or 0.0), 2),
            "legacy_pct_of_total": round(float(overview.get("legacy_pct_of_total") or 0.0), 2),
            "fixed_income_and_cash_usd": fi_cash_usd,
            "tax_buckets": [
                {
                    "key": tb.get("key", ""),
                    "label": tb.get("label", ""),
                    "value_usd": round(float(tb.get("value_usd") or 0.0), 2),
                    "pct": round(float(tb.get("pct") or 0.0), 2),
                }
                for tb in (overview.get("tax_buckets") or [])
            ],
            "leaf_allocations": [
                {
                    "slug": b.get("slug", ""),
                    "name": b.get("name", ""),
                    "actual_usd": round(float(b.get("actual_usd") or 0.0), 2),
                    "actual_pct": round(float(b.get("actual_pct") or 0.0), 2),
                    "target_pct": round(float(b.get("target_pct") or 0.0), 2),
                    "drift_pct": round(float(b.get("drift_pct") or 0.0), 2),
                }
                for b in (overview.get("leaf_allocations") or [])
            ],
            "accounts": [
                {
                    "name": a.get("name", ""),
                    "institution": a.get("institution", ""),
                    "tax_bucket": a.get("tax_bucket", ""),
                    "account_type": a.get("account_type", ""),
                    "total_value_usd": round(float(a.get("total_value_usd") or 0.0), 2),
                    "as_of_date": a.get("as_of_date", ""),
                    "is_auto_rebalancing": bool(a.get("is_auto_rebalancing")),
                }
                for a in (overview.get("accounts") or [])
            ],
            "life_context": {
                "current_age": policy.get("current_age"),
                "annual_spending_usd": policy.get("annual_spending_usd"),
                "other_annual_income_usd": round(float(policy.get("other_annual_income_usd") or 0.0), 2),
                "outside_assets": outside_assets,
                "net_outside_equity_usd": net_outside,
                "combined_net_worth_usd": round(total_investable + net_outside, 2),
                "ips_notes": policy.get("ips_notes") or "",
            },
        }

    @app.get("/favicon.ico")
    def favicon() -> Response:
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
            '<rect width="32" height="32" rx="8" fill="#1e663b"/>'
            '<text x="16" y="22" text-anchor="middle" fill="#ffffff" '
            'font-family="system-ui,sans-serif" font-size="18" font-weight="700">P</text>'
            "</svg>"
        )
        return Response(content=svg, media_type="image/svg+xml")

    @app.get("/manifest.json")
    def web_manifest() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "manifest.json",
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/sw.js")
    def service_worker() -> Response:
        return sw_response(
            "portfolio",
            app_static_dir=STATIC_DIR,
            extra_precache=[
                "/",
                "/manifest.json",
                static_url("icon.svg"),
                static_url("styles.css"),
                static_url("app.js"),
                static_url("charts.js"),
            ],
            extra_routes_js=(
                'self.__TOOLBOX_SW__.cacheableApiPaths = ['
                '"/api/portfolio/overview", '
                '"/api/rebalance/plans", '
                '"/api/whatif/scenarios"'
                "];"
            ),
        )

    @app.get("/", response_class=HTMLResponse)
    def index_page() -> HTMLResponse:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        ui_head = toolbox_ui_head_tags("portfolio", include_advisor=True, include_importmap=True)
        boot_json = json.dumps(_public_boot_config()).replace("</", "<\\/")
        rendered = (
            html.replace("<!-- TOOLBOX_UI_HEAD -->", ui_head)
            .replace('href="/static/styles.css"', f'href="{static_url("styles.css")}"')
            .replace('src="/static/app.js"', f'src="{static_url("app.js")}"')
            .replace('href="/static/icon.svg"', f'href="{static_url("icon.svg")}"')
            .replace("__BOOT_CONFIG_JSON__", boot_json)
        )
        return HTMLResponse(
            content=rendered,
            headers={"Cache-Control": "no-store"},
        )

    # ── Auth & Config ─────────────────────────────────────────────────────────

    @app.get("/api/public-config")
    @app.get("/api/config")
    def public_config() -> dict[str, Any]:
        return _public_boot_config()

    def _suite_for_user(user: dict[str, Any]) -> dict[str, Any]:
        return get_suite_apps_for_user(
            email=user["email"],
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="portfolio",
            base_domain=cfg.base_domain,
            user_role=str(user.get("role") or ""),
        )

    @app.post("/api/auth/google")
    def auth_google(body: GoogleAuthRequest, response: Response) -> dict[str, Any]:
        try:
            info = verify_google_credential(body.credential, cfg)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        user = db.upsert_user(
            email=info["email"],
            name=info["name"],
            picture=info["picture"],
            role=info["role"],
        )
        _set_session_cookie(response, user)
        _touch_activity(cfg)
        suite = _suite_for_user(user)
        return {
            "user": user,
            "suite": suite,
            "suite_apps": suite["suite_apps"],
            "wake_origin": suite["wake_origin"],
            "is_admin": suite["is_admin"],
        }

    @app.post("/api/auth/dev-login")
    def auth_dev_login(body: DevLoginRequest, response: Response) -> dict[str, Any]:
        if cfg.secure_cookies or not cfg.dev_bypass_email:
            raise HTTPException(status_code=404, detail="Dev login is disabled.")
        email = (body.email or cfg.dev_bypass_email).strip().lower()
        role = cfg.role_for_email(email) or "admin"
        user = db.upsert_user(email=email, name=email.split("@")[0].title(), picture="", role=role)
        _set_session_cookie(response, user)
        _touch_activity(cfg)
        suite = _suite_for_user(user)
        return {
            "user": user,
            "suite": suite,
            "suite_apps": suite["suite_apps"],
            "wake_origin": suite["wake_origin"],
            "is_admin": suite["is_admin"],
        }

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, bool]:
        response.delete_cookie(key=SESSION_COOKIE, path="/")
        return {"ok": True}

    def _bootstrap_extra(user: dict[str, Any]) -> dict[str, Any]:
        suite = _suite_for_user(user)
        return {
            "market_data_provider": market.primary_provider,
            "suite_apps": suite["suite_apps"],
            "wake_origin": suite["wake_origin"],
            "is_admin": suite["is_admin"],
        }

    register_bootstrap_routes(
        app,
        app_key="portfolio",
        get_current_user=get_current_user,
        capabilities={
            "advisor": True,
            "pwa": True,
            "feedback": True,
            "gemini_extract": bool(cfg.gemini_api_key),
            "market_data_provider": market.primary_provider,
        },
        suite_builder=_suite_for_user,
        extra_builder=_bootstrap_extra,
        also_auth_me=True,
        allowlist_file=cfg.allowlist_file,
        wake_origin=cfg.wake_origin,
        base_domain=cfg.base_domain,
    )

    @app.get("/api/market/treasury-curve")
    async def get_treasury_curve(
        force: bool = Query(default=False),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        _ = user
        curve = await asyncio.to_thread(market.get_treasury_yield_curve, force=force)
        return {"curve": curve}

    @app.get("/api/market/quote")
    async def lookup_market_quote(
        ticker: str = Query(..., min_length=1, max_length=16),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        """Lightweight single-ticker quote & metadata lookup for manual holding entry."""
        sym = re.sub(r"[^A-Za-z0-9.\-]", "", ticker.strip()).upper()
        if not sym or not _is_quotable_symbol(sym):
            return {
                "ticker": sym or ticker.strip().upper(),
                "available": False,
                "name": "",
                "price_usd": None,
                "currency": "USD",
                "sector": "",
                "quote_type": "",
                "quote_as_of": "",
                "source": app.state.market.primary_provider,
                "suggested_asset_kind": "other",
                "error": "Not a quotable ticker symbol.",
            }

        mkt = app.state.market
        cached = mkt.get_cached([sym])
        rec: dict[str, Any] = dict(cached.get(sym) or {})
        fetch_error = ""
        try:
            refreshed = await asyncio.to_thread(
                mkt.refresh_symbols,
                [sym],
                force=False,
                include_analytics=False,
            )
            if refreshed and sym in refreshed:
                rec = dict(refreshed[sym])
        except Exception as exc:
            logger.warning("Single-ticker quote lookup failed for %s: %s", sym, exc)
            fetch_error = str(exc)

        name = str(rec.get("name") or "").strip()
        price_usd = rec.get("quote_price")
        target_buckets = db.list_target_buckets(user["id"])
        sugg = suggest_classification(sym, name or sym, False, target_buckets)
        available = price_usd is not None or bool(name)
        return {
            "ticker": sym,
            "available": available,
            "name": name,
            "price_usd": price_usd,
            "currency": str(rec.get("currency") or "USD"),
            "sector": str(rec.get("sector") or ""),
            "quote_type": str(rec.get("quote_type") or ""),
            "quote_as_of": str(rec.get("quote_as_of") or ""),
            "source": mkt.primary_provider,
            "suggested_asset_kind": sugg["asset_kind"],
            "error": "" if available else (fetch_error or f"No market quote found for {sym}."),
        }

    # ── Portfolio Overview, Prices & Reminders ────────────────────────────────

    @app.get("/api/portfolio/overview")
    def portfolio_overview(
        request: Request,
        pricing_mode: str = Query(default="statement", pattern="^(statement|live)$"),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        ref_today = today_in_tz(resolve_request_tz(request))
        return _build_full_overview(db, market, user["id"], pricing_mode=pricing_mode, today=ref_today)

    @app.post("/api/portfolio/refresh-prices")
    async def refresh_prices(
        request: Request,
        include_analytics: bool = Query(default=True),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        latest = db.get_latest_snapshots_per_account(user["id"])
        symbols = sorted(
            {
                h["ticker"].upper()
                for entry in latest
                for h in entry["holdings"]
                if h.get("ticker") and not h.get("is_cash")
            }
        )
        if symbols:
            await asyncio.to_thread(market.refresh_symbols, symbols, force=True, include_analytics=include_analytics)
        ref_today = today_in_tz(resolve_request_tz(request))
        return _build_full_overview(db, market, user["id"], pricing_mode="live", today=ref_today)

    @app.post("/api/portfolio/mark-reviewed")
    def mark_reviewed(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        ref_today = today_in_tz(resolve_request_tz(request))
        policy = db.update_policy(user["id"], {"last_reviewed_at": ref_today.isoformat()})
        overview = _build_full_overview(db, market, user["id"], pricing_mode="statement", today=ref_today)
        return {"policy": policy, "review_status": overview["review_status"]}

    @app.get("/api/reminders/calendar.ics")
    def download_review_ics(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> Response:
        tz = resolve_request_tz(request)
        policy = db.get_policy(user["id"])
        ics_body = generate_review_ics(
            policy=policy,
            app_origin=cfg.portfolio_origin,
            user_email=user["email"],
            today=today_in_tz(tz),
            tz_name=tz,
        )
        return Response(
            content=ics_body,
            media_type="text/calendar; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="portfolio-review-reminder.ics"'},
        )

    @app.get("/api/export")
    def export_portfolio_data(
        request: Request,
        format: str = Query(default="json", pattern="^(json|csv)$"),
        pricing_mode: str = Query(default="statement", pattern="^(statement|live)$"),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> Response:
        """Authenticated, strictly user-scoped data portability export (JSON or holdings CSV)."""
        tz = resolve_request_tz(request)
        ref_today = today_in_tz(tz)
        overview = _build_full_overview(db, market, user["id"], pricing_mode=pricing_mode, today=ref_today)
        today = ref_today.isoformat()
        base_headers = {
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        }

        if format == "csv":
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(
                [
                    "account_name",
                    "institution",
                    "account_mask",
                    "tax_bucket",
                    "as_of_date",
                    "ticker",
                    "name",
                    "asset_kind",
                    "splits",
                    "rebalance_policy",
                    "daf_priority",
                    "is_cash",
                    "has_short_term_lots",
                    "shares",
                    "price_usd",
                    "market_value_usd",
                    "cost_basis_usd",
                    "unrealized_gain_usd",
                ]
            )
            acc_map = {a["id"]: a for a in (overview.get("accounts") or [])}
            for h in overview.get("holdings") or []:
                acc = acc_map.get(h.get("account_id"), {})
                splits_str = "; ".join(
                    f"{s.get('bucket_name', '')} {round(float(s.get('weight_pct') or 0), 2)}%"
                    for s in (h.get("splits") or [])
                )
                writer.writerow(
                    sanitize_csv_row(
                        [
                            h.get("account_name") or acc.get("name", ""),
                            h.get("institution") or acc.get("institution", ""),
                            acc.get("account_mask", ""),
                            h.get("tax_bucket") or acc.get("tax_bucket", ""),
                            acc.get("as_of_date", ""),
                            h.get("ticker", ""),
                            h.get("name", ""),
                            h.get("asset_kind", ""),
                            splits_str,
                            h.get("rebalance_policy", "normal"),
                            bool(h.get("daf_priority")),
                            bool(h.get("is_cash")),
                            bool(h.get("has_short_term_lots")),
                            "" if h.get("shares") is None else h.get("shares"),
                            "" if h.get("effective_price_usd") is None else h.get("effective_price_usd"),
                            h.get("effective_value_usd", h.get("market_value_usd", "")),
                            "" if h.get("cost_basis_usd") is None else h.get("cost_basis_usd"),
                            "" if h.get("unrealized_gain_usd") is None else h.get("unrealized_gain_usd"),
                        ]
                    )
                )
            return Response(
                content=buf.getvalue(),
                media_type="text/csv; charset=utf-8",
                headers={
                    **base_headers,
                    "Content-Disposition": f'attachment; filename="portfolio-export-{today}.csv"',
                },
            )

        # Sanitize snapshots & accounts so internal disk paths are never leaked in exports
        sanitized_snapshots = []
        for snap in db.list_snapshots(user["id"]):
            clean_snap = {k: v for k, v in snap.items() if k != "raw_file_path"}
            sanitized_snapshots.append(clean_snap)

        sanitized_accounts = []
        for acc in overview.get("accounts") or []:
            clean_acc = dict(acc)
            if isinstance(clean_acc.get("latest_snapshot"), dict):
                clean_acc["latest_snapshot"] = {
                    k: v for k, v in clean_acc["latest_snapshot"].items() if k != "raw_file_path"
                }
            sanitized_accounts.append(clean_acc)

        envelope = {
            "schema_version": 1,
            "app": "portfolio",
            "exported_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "user": {"id": user["id"], "email": user["email"]},
            "data": {
                "pricing_mode": pricing_mode,
                "total_value_usd": overview.get("total_value_usd"),
                "core_value_usd": overview.get("core_value_usd"),
                "legacy_value_usd": overview.get("legacy_value_usd"),
                "policy": overview.get("policy"),
                "target_buckets": overview.get("target_buckets"),
                "classifications": overview.get("classifications"),
                "accounts": sanitized_accounts,
                "snapshots": sanitized_snapshots,
                "rebalance_plans": db.list_rebalance_plans(user["id"]),
                "whatif_scenarios": db.list_whatif_scenarios(user["id"]),
            },
        }
        return Response(
            content=json.dumps(envelope, indent=2),
            media_type="application/json; charset=utf-8",
            headers={
                **base_headers,
                "Content-Disposition": f'attachment; filename="portfolio-export-{today}.json"',
            },
        )

    # ── Accounts, Snapshots & Holdings ────────────────────────────────────────

    @app.post("/api/accounts")
    def create_account(body: AccountCreateRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        acc = db.create_account(
            user["id"],
            name=body.name,
            institution=body.institution,
            account_mask=mask_account_number(body.account_mask) if body.account_mask else "",
            account_type=body.account_type,
            tax_bucket=body.tax_bucket,
            is_auto_rebalancing=body.is_auto_rebalancing,
            notes=body.notes,
        )
        return {"account": acc}

    @app.patch("/api/accounts/{account_id}")
    def update_account(
        account_id: str,
        body: AccountUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        patch = body.model_dump(exclude_none=True)
        if "account_mask" in patch and patch["account_mask"]:
            patch["account_mask"] = mask_account_number(patch["account_mask"])
        acc = db.update_account(user["id"], account_id, patch)
        if not acc:
            raise HTTPException(status_code=404, detail="Account not found.")
        return {"account": acc}

    @app.delete("/api/accounts/{account_id}")
    def delete_account(account_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        snaps = db.list_snapshots(user["id"], account_id=account_id)
        for s in snaps:
            if s.get("raw_file_path"):
                _delete_disk_file_safely(s["raw_file_path"], cfg.user_statements_dir(user["id"]))
        ok = db.delete_account(user["id"], account_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Account not found.")
        return {"ok": True}

    @app.post("/api/accounts/{account_id}/snapshots")
    def create_snapshot(
        request: Request,
        account_id: str,
        body: SnapshotCreateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        as_of = (
            body.as_of_date[:10]
            if re.match(r"^\d{4}-\d{2}-\d{2}", body.as_of_date or "")
            else today_iso_in_tz(resolve_request_tz(request))
        )
        try:
            snap = db.create_snapshot(
                user["id"],
                account_id=account_id,
                as_of_date=as_of,
                holdings=[h.model_dump() for h in body.holdings],
                source_type=body.source_type,
                reported_total_usd=body.reported_total_usd,
                notes=body.notes,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"snapshot": snap}

    @app.get("/api/snapshots")
    def list_snapshots(
        account_id: str | None = None,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        return {"snapshots": db.list_snapshots(user["id"], account_id=account_id)}

    @app.get("/api/snapshots/{snapshot_id}")
    def get_snapshot(snapshot_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        snap = db.get_snapshot(user["id"], snapshot_id)
        if not snap:
            raise HTTPException(status_code=404, detail="Snapshot not found.")
        return {"snapshot": snap}

    @app.delete("/api/snapshots/{snapshot_id}")
    def delete_snapshot(snapshot_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        raw_path = db.delete_snapshot(user["id"], snapshot_id)
        if raw_path is None:
            raise HTTPException(status_code=404, detail="Snapshot not found.")
        if raw_path:
            _delete_disk_file_safely(raw_path, cfg.user_statements_dir(user["id"]))
        return {"ok": True}

    @app.post("/api/snapshots/{snapshot_id}/purge-raw-file")
    def purge_snapshot_raw_file(snapshot_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        raw_path = db.clear_snapshot_raw_file(user["id"], snapshot_id)
        if raw_path is None:
            raise HTTPException(status_code=404, detail="Snapshot not found.")
        deleted = _delete_disk_file_safely(raw_path, cfg.user_statements_dir(user["id"]))
        return {"ok": True, "file_deleted": deleted}

    @app.post("/api/snapshots/{snapshot_id}/holdings")
    def add_holding(
        snapshot_id: str,
        body: HoldingPayload,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        try:
            holding = db.add_holding_to_snapshot(user["id"], snapshot_id, body.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"holding": holding}

    @app.patch("/api/holdings/{holding_id}")
    def update_holding(
        holding_id: str,
        body: HoldingUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        h = db.update_holding(user["id"], holding_id, body.model_dump(exclude_none=True))
        if not h:
            raise HTTPException(status_code=404, detail="Holding not found.")
        return {"holding": h}

    @app.delete("/api/holdings/{holding_id}")
    def delete_holding(holding_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_holding(user["id"], holding_id):
            raise HTTPException(status_code=404, detail="Holding not found.")
        return {"ok": True}

    def _check_usage_limits(user: dict[str, Any], *, auth_mode: str) -> None:
        if auth_mode != "api_key":
            return
        limits = cfg.effective_limits()
        user_usage = db.monthly_usage(user["id"])
        app_usage = db.monthly_usage(None)
        if user["role"] != "admin":
            if (
                limits["member_monthly_token_limit"] > 0
                and user_usage["total_tokens"] >= limits["member_monthly_token_limit"]
            ):
                raise HTTPException(status_code=429, detail="Monthly AI token limit reached.")
            if (
                limits["member_monthly_usd_limit"] > 0
                and user_usage["total_cost_usd"] >= limits["member_monthly_usd_limit"]
            ):
                raise HTTPException(status_code=429, detail="Monthly AI spend limit reached.")
        if (
            limits["app_monthly_token_limit"] > 0
            and app_usage["total_tokens"] >= limits["app_monthly_token_limit"]
        ):
            raise HTTPException(status_code=429, detail="Monthly app AI token limit reached.")
        if (
            limits["app_monthly_usd_limit"] > 0
            and app_usage["total_cost_usd"] >= limits["app_monthly_usd_limit"]
        ):
            raise HTTPException(status_code=429, detail="Monthly app AI spend limit reached.")

    @app.post("/api/holdings/extract-screenshot")
    async def extract_holding_screenshot(
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        """Extract holding row(s) from pasted text and/or a brokerage screenshot/PDF via Gemini Helium."""
        _check_usage_limits(user, auth_mode="api_key")

        fields, uploaded_file = await _parse_upload_request(request, allow_json=True)
        clean_text = (fields.get("text") or "").strip()
        stage = _parse_bool_flag(fields.get("stage"), default=False)
        mode = (fields.get("mode") or "table").strip().lower()
        existing_account_id = (fields.get("existing_account_id") or "").strip()

        img_bytes: bytes | None = None
        mime_type = ""
        orig_name = "pasted_text"

        if uploaded_file is not None:
            raw_bytes, raw_filename, raw_content_type = uploaded_file
            if raw_bytes or not clean_text:
                orig_name = _safe_filename(raw_filename or "screenshot.png")
                try:
                    img_bytes, mime_type = normalize_screenshot_bytes(
                        raw_bytes,
                        filename=orig_name,
                        content_type=raw_content_type,
                    )
                except ExtractionError as exc:
                    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        if not img_bytes and not clean_text:
            raise HTTPException(
                status_code=400,
                detail="Provide pasted holding text or a brokerage screenshot/PDF to extract.",
            )

        norm_mode = "single" if mode == "single" else "table"
        extract_kwargs: dict[str, Any] = {
            "raw_bytes": img_bytes,
            "mime_type": mime_type,
            "mode": norm_mode,
        }
        if clean_text:
            extract_kwargs["text"] = clean_text

        t0 = time.monotonic()
        try:
            res = await asyncio.to_thread(app.state.extractor.extract, **extract_kwargs)
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        elapsed = time.monotonic() - t0

        extracted = res.get("extracted") or {}
        model_used = str(res.get("model") or "gemini-helium")
        usage = res.get("usage") or {}
        db.log_usage(
            user_id=user["id"],
            email=user["email"],
            user_role=user["role"],
            auth_mode="gemini_api",
            workflow="screenshot_extract",
            model=model_used,
            usage=usage,
            duration_seconds=elapsed,
        )

        target_buckets = db.list_target_buckets(user["id"])
        holdings = list(extracted.get("holdings") or [])
        for h in holdings:
            sugg = suggest_classification(
                str(h.get("ticker") or ""),
                str(h.get("name") or ""),
                bool(h.get("is_cash")),
                target_buckets,
            )
            h["suggested_asset_kind"] = sugg["asset_kind"]
            h["suggested_splits"] = sugg["splits"]

        out: dict[str, Any] = {
            "extracted": extracted,
            "model": model_used,
        }

        if stage:
            if not holdings:
                raise HTTPException(
                    status_code=422,
                    detail="No portfolio holdings could be detected in this screenshot.",
                )
            existing_acc = None
            clean_acc_id = (existing_account_id or "").strip()
            if clean_acc_id and clean_acc_id != "__new__":
                existing_acc = db.get_account(user["id"], clean_acc_id)
                if not existing_acc:
                    raise HTTPException(status_code=404, detail="Selected account not found.")

            acc_name = (
                existing_acc["name"]
                if existing_acc
                else (extracted.get("account_name") or "Screenshot Import")
            )
            institution = (
                existing_acc["institution"]
                if existing_acc
                else (extracted.get("institution") or "")
            )
            account_mask = (
                existing_acc["account_mask"]
                if existing_acc
                else (extracted.get("account_mask") or "")
            )
            inferred_type, inferred_tb = infer_account_classification(acc_name, institution)
            acc_entry: dict[str, Any] = {
                "existing_account_id": existing_acc["id"] if existing_acc else "__new__",
                "account_name": acc_name,
                "institution": institution,
                "account_mask": account_mask,
                "account_type": existing_acc["account_type"] if existing_acc else inferred_type,
                "tax_bucket": existing_acc["tax_bucket"] if existing_acc else inferred_tb,
                "is_auto_rebalancing": bool(existing_acc["is_auto_rebalancing"]) if existing_acc else False,
                "as_of_date": extracted.get("as_of_date") or today_iso_in_tz(resolve_request_tz(request)),
                "reported_total_usd": round(sum(float(h.get("market_value_usd") or 0.0) for h in holdings), 2),
                "holdings": holdings,
                "include_in_import": True,
            }
            staged = db.create_staged_import(
                user["id"],
                filename=f"Screenshot: {orig_name}",
                source_type="screenshot",
                raw_file_path="",
                scrubbed_preview="",
                pii_redactions={},
                status="ready",
                parsed_payload={
                    "parser_mode": "gemini_helium_screenshot",
                    "reconciliation_notes": extracted.get("notes")
                    or f"Extracted {len(holdings)} holding(s) from screenshot via {model_used}. Verify numbers before committing.",
                    "accounts": [acc_entry],
                },
                delete_raw_on_commit=True,
            )
            out["import"] = staged

        return out

    # ── Privacy-First Statement Upload & Staged Review Pipeline ───────────────

    @app.get("/api/imports")
    def list_imports(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return {"imports": db.list_staged_imports(user["id"])}

    @app.post("/api/imports/stage-rows")
    def stage_quick_paste_rows(
        request: Request,
        body: StageRowsRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        """Stage deterministically parsed pasted rows into the Review & Confirm import flow."""
        existing_acc = None
        clean_acc_id = (body.existing_account_id or "").strip()
        if clean_acc_id and clean_acc_id != "__new__":
            existing_acc = db.get_account(user["id"], clean_acc_id)
            if not existing_acc:
                raise HTTPException(status_code=404, detail="Selected account not found.")

        target_buckets = db.list_target_buckets(user["id"])
        staged_holdings: list[dict[str, Any]] = []
        for item in body.holdings:
            h = item.model_dump()
            h["ticker"] = re.sub(r"[^A-Za-z0-9.\-]", "", str(h.get("ticker") or "").strip()).upper()[:16]
            sugg = suggest_classification(h["ticker"], h["name"], bool(h.get("is_cash")), target_buckets)
            h["suggested_asset_kind"] = sugg["asset_kind"]
            h["suggested_splits"] = sugg["splits"]
            staged_holdings.append(h)

        acc_name = existing_acc["name"] if existing_acc else (body.account_name.strip() or "Quick Paste Import")
        institution = existing_acc["institution"] if existing_acc else body.institution.strip()
        inferred_type, inferred_tb = infer_account_classification(acc_name, institution)
        tax_bucket = existing_acc["tax_bucket"] if existing_acc else (
            body.tax_bucket if body.tax_bucket in {"taxable", "tax_deferred", "tax_free"} else inferred_tb
        )
        as_of = (
            body.as_of_date[:10]
            if re.match(r"^\d{4}-\d{2}-\d{2}", body.as_of_date or "")
            else today_iso_in_tz(resolve_request_tz(request))
        )
        total_val = round(sum(float(h.get("market_value_usd") or 0.0) for h in staged_holdings), 2)

        staged = db.create_staged_import(
            user["id"],
            filename=f"{body.source_label.strip() or 'Quick Paste'} ({len(staged_holdings)} rows)",
            source_type="quick_paste",
            raw_file_path="",
            scrubbed_preview="",
            pii_redactions={},
            status="ready",
            parsed_payload={
                "parser_mode": "quick_paste_local",
                "reconciliation_notes": f"Parsed {len(staged_holdings)} pasted holding row(s) locally without sending data to an AI model.",
                "accounts": [
                    {
                        "existing_account_id": existing_acc["id"] if existing_acc else "__new__",
                        "account_name": acc_name,
                        "institution": institution,
                        "account_mask": existing_acc["account_mask"] if existing_acc else "",
                        "account_type": existing_acc["account_type"] if existing_acc else inferred_type,
                        "tax_bucket": tax_bucket,
                        "is_auto_rebalancing": bool(existing_acc["is_auto_rebalancing"]) if existing_acc else False,
                        "as_of_date": as_of,
                        "reported_total_usd": total_val,
                        "holdings": staged_holdings,
                        "include_in_import": True,
                    }
                ],
            },
            delete_raw_on_commit=True,
        )
        return {"import": staged}

    @app.get("/api/imports/{import_id}")
    def get_import(import_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        imp = db.get_staged_import(user["id"], import_id)
        if not imp:
            raise HTTPException(status_code=404, detail="Staged import not found.")
        _check_usage_limits(user, auth_mode=runner.auth_mode_for_role(user["role"]))
        return {"import": imp}

    @app.post("/api/imports/upload")
    async def upload_statement(
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        fields, uploaded_file = await _parse_upload_request(request, allow_json=False)
        delete_raw_on_commit = _parse_bool_flag(fields.get("delete_raw_on_commit"), default=True)
        if uploaded_file is None:
            raise HTTPException(status_code=400, detail="Uploaded file is required.")
        raw_bytes, raw_filename, _raw_mime = uploaded_file
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Uploaded file is empty.")
        if len(raw_bytes) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Statement file exceeds 25 MB limit.")

        orig_name = _safe_filename(raw_filename or "statement")
        ext = Path(orig_name).suffix.lower()
        stmt_dir = cfg.user_statements_dir(user["id"])
        stored_name = f"{new_id('raw')}_{orig_name}"
        stored_path = stmt_dir / stored_name
        stored_path.write_bytes(raw_bytes)
        os.chmod(stored_path, 0o600)

        target_buckets = db.list_target_buckets(user["id"])

        # 1. Local deterministic CSV parsing (never touches LLM!)
        if ext == ".csv":
            try:
                parsed = parse_csv_statement(raw_bytes, filename=orig_name)
                # Attach auto-suggested classifications to each holding for review
                for acct in parsed["accounts"]:
                    for h in acct["holdings"]:
                        sugg = suggest_classification(h["ticker"], h["name"], h["is_cash"], target_buckets)
                        h["suggested_asset_kind"] = sugg["asset_kind"]
                        h["suggested_splits"] = sugg["splits"]
                staged = db.create_staged_import(
                    user["id"],
                    filename=orig_name,
                    source_type="csv",
                    raw_file_path=str(stored_path),
                    scrubbed_preview=parsed["scrubbed_preview"],
                    pii_redactions=parsed["pii_redactions"],
                    status="ready",
                    parsed_payload={
                        "parser_mode": "local_csv",
                        "reconciliation_notes": "Parsed locally in Python without sending statement data to an AI model.",
                        "accounts": parsed["accounts"],
                    },
                    delete_raw_on_commit=delete_raw_on_commit,
                )
                return {"import": staged}
            except ValueError as exc:
                staged = db.create_staged_import(
                    user["id"],
                    filename=orig_name,
                    source_type="csv",
                    raw_file_path=str(stored_path),
                    status="error",
                    error_message=str(exc),
                    delete_raw_on_commit=delete_raw_on_commit,
                )
                return {"import": staged}

        # 2. Digital PDF: extract text & scrub PII locally first!
        if ext == ".pdf":
            pdf_info = await asyncio.to_thread(extract_pdf_text, stored_path)
            scrubbed_text = pdf_info["scrubbed_text"]
            scrubbed_path = stmt_dir / f"{stored_path.stem}_scrubbed.txt"
            if not pdf_info["is_scanned"] and scrubbed_text:
                scrubbed_path.write_text(scrubbed_text, encoding="utf-8")
                os.chmod(scrubbed_path, 0o600)
            staged = db.create_staged_import(
                user["id"],
                filename=orig_name,
                source_type="pdf",
                raw_file_path=str(stored_path),
                scrubbed_preview=scrubbed_text[:3000],
                pii_redactions=pdf_info["pii_redactions"],
                status="pending_ai",
                parsed_payload={
                    "parser_mode": "pdf_scanned" if pdf_info["is_scanned"] else "pdf_scrubbed_text",
                    "page_count": pdf_info["page_count"],
                    "is_scanned": pdf_info["is_scanned"],
                    "scrubbed_text_path": str(scrubbed_path) if (not pdf_info["is_scanned"] and scrubbed_text) else "",
                    "accounts": [],
                },
                delete_raw_on_commit=delete_raw_on_commit,
            )
            return {"import": staged}

        # 3. Screenshot / image statement (PNG, JPG, WEBP, HEIC)
        if ext in {".png", ".jpg", ".jpeg", ".webp", ".heic", ".heif"}:
            staged = db.create_staged_import(
                user["id"],
                filename=orig_name,
                source_type="screenshot",
                raw_file_path=str(stored_path),
                status="pending_ai",
                parsed_payload={
                    "parser_mode": "image_vision",
                    "is_scanned": True,
                    "accounts": [],
                },
                delete_raw_on_commit=delete_raw_on_commit,
            )
            return {"import": staged}

        _delete_disk_file_safely(str(stored_path), stmt_dir)
        raise HTTPException(
            status_code=400,
            detail="Unsupported statement format. Upload a brokerage CSV, PDF, or screenshot image (PNG/JPG/WEBP/HEIC).",
        )

    @app.post("/api/imports/{import_id}/parse-with-ai")
    async def parse_import_with_ai(
        import_id: str,
        allow_raw_image: bool = Query(default=False),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        imp = db.get_staged_import(user["id"], import_id)
        if not imp:
            raise HTTPException(status_code=404, detail="Staged import not found.")
        _check_usage_limits(user, auth_mode=runner.auth_mode_for_role(user["role"]))

        if imp["status"] in {"committed", "discarded"}:
            raise HTTPException(status_code=409, detail="This import is already closed.")
        payload = imp.get("parsed_payload") or {}
        is_scanned = bool(payload.get("is_scanned"))
        if is_scanned and not allow_raw_image:
            raise HTTPException(
                status_code=400,
                detail="This statement is a scanned PDF or image that cannot be text-scrubbed locally. Confirm 'allow_raw_image=true' to send the image to sandboxed agy.",
            )

        ws_dir = cfg.user_workspace_dir(user["id"]) / "statement_parse" / import_id
        ws_dir.mkdir(parents=True, exist_ok=True)

        if not is_scanned and payload.get("scrubbed_text_path") and Path(payload["scrubbed_text_path"]).is_file():
            input_rel = "statement_scrubbed.txt"
            (ws_dir / input_rel).write_text(
                Path(payload["scrubbed_text_path"]).read_text(encoding="utf-8"), encoding="utf-8"
            )
        else:
            raw_path = Path(imp.get("raw_file_path") or "")
            if not raw_path.is_file():
                raise HTTPException(status_code=400, detail="Original statement file is no longer available on disk.")
            input_rel = f"statement{raw_path.suffix.lower()}"
            (ws_dir / input_rel).write_bytes(raw_path.read_bytes())

        prompt = build_statement_extraction_prompt(
            filename=imp["filename"],
            input_relpath=input_rel,
            is_image_or_scanned=is_scanned,
            existing_accounts=db.list_accounts(user["id"]),
        )
        model = cfg.resolve_auto_model(user["role"], workflow="statement_parse")
        if not db.update_staged_import(user["id"], import_id, {"status": "parsing", "error_message": ""}):
            (ws_dir / input_rel).unlink(missing_ok=True)
            raise HTTPException(status_code=409, detail="This import is already closed.")

        final_text = ""
        final_error = ""
        usage: dict[str, Any] = {}
        duration = 0.0
        async for ev in runner.run_turn(
            scope_key=f"parse:{user['id']}",
            turn_id=new_id("p"),
            user_id=user["id"],
            user_role=user["role"],
            workspace_dir=ws_dir,
            prompt=prompt,
            model=model,
        ):
            if ev["type"] == "error":
                final_error = ev["error"]
            elif ev["type"] == "result":
                final_text = ev.get("response") or ""
                final_error = ev.get("error") or ""
                usage = ev.get("usage") or {}
                duration = float(ev.get("duration_seconds") or 0.0)

        # Clean temporary workspace copy immediately
        for child in ws_dir.glob("*"):
            if child.is_file():
                child.unlink(missing_ok=True)

        db.log_usage(
            user_id=user["id"],
            email=user["email"],
            user_role=user["role"],
            auth_mode=runner.auth_mode_for_role(user["role"]),
            workflow="statement_parse",
            model=model,
            usage=usage,
            duration_seconds=duration,
        )

        if final_error:
            updated = db.update_staged_import(
                user["id"], import_id, {"status": "error", "error_message": final_error}
            )
            return {"import": updated}

        try:
            extracted = extract_statement_json(final_text)
            target_buckets = db.list_target_buckets(user["id"])
            for acct in extracted.get("accounts", []):
                acct["account_mask"] = mask_account_number(acct.get("account_mask", ""))
                if not acct.get("tax_bucket"):
                    atype, tb = infer_account_classification(acct.get("account_name", ""))
                    acct["account_type"] = acct.get("account_type") or atype
                    acct["tax_bucket"] = tb
                for h in acct.get("holdings", []):
                    sugg = suggest_classification(
                        h.get("ticker", ""), h.get("name", ""), bool(h.get("is_cash")), target_buckets
                    )
                    h["suggested_asset_kind"] = sugg["asset_kind"]
                    h["suggested_splits"] = sugg["splits"]
            extracted["parser_mode"] = payload.get("parser_mode", "pdf_scrubbed_text")
            updated = db.update_staged_import(
                user["id"],
                import_id,
                {"status": "ready", "error_message": "", "parsed_payload": extracted},
            )
            return {"import": updated}
        except Exception as exc:
            updated = db.update_staged_import(
                user["id"],
                import_id,
                {"status": "error", "error_message": f"Failed to parse extracted JSON: {exc}"},
            )
            return {"import": updated}

    @app.patch("/api/imports/{import_id}")
    def update_staged_import(
        import_id: str,
        body: StagedImportUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        updated = db.update_staged_import(user["id"], import_id, body.model_dump(exclude_none=True))
        if not updated:
            raise HTTPException(status_code=404, detail="Staged import not found.")
        return {"import": updated}

    @app.post("/api/imports/{import_id}/commit")
    def commit_staged_import(
        request: Request,
        import_id: str,
        body: StagedImportCommitRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        # Serialize the state check with all account, snapshot and classification writes.
        with db.transaction():
            imp, created_snapshots, delete_raw = _commit_ready_import(request, import_id, body, user)

        # Delete raw & scrubbed files if requested
        stmt_dir = cfg.user_statements_dir(user["id"])
        scrubbed_file = str((imp.get("parsed_payload") or {}).get("scrubbed_text_path") or "")
        if scrubbed_file:
            _delete_disk_file_safely(scrubbed_file, stmt_dir)
        raw_purged = False
        if delete_raw and imp.get("raw_file_path"):
            raw_purged = _delete_disk_file_safely(imp["raw_file_path"], stmt_dir)

        return {
            "snapshots": created_snapshots,
            "raw_file_purged": raw_purged,
        }

    def _commit_ready_import(
        request: Request, import_id: str, body: StagedImportCommitRequest, user: dict[str, Any]
    ) -> tuple[dict[str, Any], list[dict[str, Any]], bool]:
        imp = db.get_staged_import(user["id"], import_id)
        if not imp:
            raise HTTPException(status_code=404, detail="Staged import not found.")
        if imp["status"] != "ready":
            raise HTTPException(status_code=409, detail=f"Cannot commit an import in state {imp['status']}.")
        _check_usage_limits(user, auth_mode=runner.auth_mode_for_role(user["role"]))
        payload = body.parsed_payload if body.parsed_payload is not None else imp.get("parsed_payload") or {}
        accounts_data = [a for a in (payload.get("accounts") or []) if a.get("include_in_import", True)]
        if not accounts_data:
            raise HTTPException(status_code=400, detail="No included accounts or holdings to commit.")

        delete_raw = imp["delete_raw_on_commit"] if body.delete_raw_on_commit is None else body.delete_raw_on_commit
        existing_accounts = db.list_accounts(user["id"])
        existing_cls = db.list_classifications(user["id"])
        target_buckets = db.list_target_buckets(user["id"])

        created_snapshots: list[dict[str, Any]] = []
        raw_path_to_keep = "" if delete_raw else (imp.get("raw_file_path") or "")

        for acct_in in accounts_data:
            # Match to explicit account_id, or match by name/mask, or create a new account
            target_acc = None
            req_acc_id = str(acct_in.get("existing_account_id") or "").strip()
            if req_acc_id and req_acc_id != "__new__":
                target_acc = next((a for a in existing_accounts if a["id"] == req_acc_id), None)
            if not target_acc and req_acc_id != "__new__":
                in_mask = mask_account_number(acct_in.get("account_mask") or "")
                in_name = str(acct_in.get("account_name") or "").strip().lower()
                for a in existing_accounts:
                    if in_mask and a["account_mask"] and a["account_mask"] == in_mask:
                        target_acc = a
                        break
                    if in_name and a["name"].strip().lower() == in_name:
                        target_acc = a
                        break
            if not target_acc:
                in_name = str(acct_in.get("account_name") or "Imported Account").strip()
                in_type, in_tb = infer_account_classification(in_name, str(acct_in.get("account_type") or ""))
                target_acc = db.create_account(
                    user["id"],
                    name=in_name,
                    institution=str(acct_in.get("institution") or "").strip(),
                    account_mask=mask_account_number(acct_in.get("account_mask") or ""),
                    account_type=str(acct_in.get("account_type") or in_type),
                    tax_bucket=str(acct_in.get("tax_bucket") or in_tb),
                    is_auto_rebalancing=bool(acct_in.get("is_auto_rebalancing")),
                )
                existing_accounts.append(target_acc)

            holdings_in = acct_in.get("holdings") or []
            snap = db.create_snapshot(
                user["id"],
                account_id=target_acc["id"],
                as_of_date=str(acct_in.get("as_of_date") or today_iso_in_tz(resolve_request_tz(request)))[:10],
                holdings=holdings_in,
                source_type=imp["source_type"],
                source_filename=imp["filename"],
                raw_file_path=raw_path_to_keep,
                reported_total_usd=acct_in.get("reported_total_usd"),
                notes=str(payload.get("reconciliation_notes") or ""),
            )
            created_snapshots.append(snap)

            # Persist any user-edited or suggested classifications if not already saved by user
            for h in holdings_in:
                sym_key = normalize_symbol_key(h.get("ticker"), h.get("name", ""))
                splits = h.get("suggested_splits")
                if sym_key not in existing_cls and splits:
                    db.upsert_classification(
                        user["id"],
                        symbol_key=sym_key,
                        display_name=str(h.get("name") or sym_key),
                        asset_kind=str(h.get("suggested_asset_kind") or "etf"),
                        splits=splits,
                        source="auto",
                    )
                    existing_cls[sym_key] = {"symbol_key": sym_key}
                elif sym_key not in existing_cls and target_buckets:
                    sugg = suggest_classification(
                        h.get("ticker", ""), h.get("name", ""), bool(h.get("is_cash")), target_buckets
                    )
                    if sugg["splits"]:
                        db.upsert_classification(
                            user["id"],
                            symbol_key=sym_key,
                            display_name=str(h.get("name") or sym_key),
                            asset_kind=sugg["asset_kind"],
                            splits=sugg["splits"],
                            source="auto",
                        )
                        existing_cls[sym_key] = {"symbol_key": sym_key}

        db.update_staged_import(
            user["id"],
            import_id,
            {
                "status": "committed",
                "parsed_payload": {**payload, "committed_snapshot_ids": [snap["id"] for snap in created_snapshots]},
                "delete_raw_on_commit": delete_raw,
                "raw_file_path": "" if delete_raw else imp.get("raw_file_path", ""),
            },
        )
        return imp, created_snapshots, delete_raw

    @app.post("/api/imports/{import_id}/discard")
    def discard_staged_import(import_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        with db.transaction():
            imp = db.get_staged_import(user["id"], import_id)
            if not imp:
                raise HTTPException(status_code=404, detail="Staged import not found.")
            if imp["status"] == "committed":
                raise HTTPException(status_code=409, detail="This import has already been committed.")
            _check_usage_limits(user, auth_mode=runner.auth_mode_for_role(user["role"]))
            db.update_staged_import(user["id"], import_id, {"status": "discarded", "raw_file_path": ""})
        stmt_dir = cfg.user_statements_dir(user["id"])
        if imp.get("raw_file_path"):
            _delete_disk_file_safely(imp["raw_file_path"], stmt_dir)
        scrubbed_file = str((imp.get("parsed_payload") or {}).get("scrubbed_text_path") or "")
        if scrubbed_file:
            _delete_disk_file_safely(scrubbed_file, stmt_dir)
        return {"ok": True}

    # ── Targets, Policy & Classifications ─────────────────────────────────────

    @app.put("/api/targets")
    def replace_targets(body: TargetsReplaceRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        if not body.buckets:
            raise HTTPException(status_code=400, detail="At least one target bucket is required.")
        buckets = db.replace_target_buckets(user["id"], [b.model_dump() for b in body.buckets])
        return {"target_buckets": buckets}

    @app.patch("/api/policy")
    def update_policy(body: PolicyUpdateRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        policy = db.update_policy(user["id"], body.model_dump(exclude_unset=True))
        return {"policy": policy}

    @app.put("/api/classifications")
    def upsert_classification(
        body: ClassificationUpsertRequest, user: dict[str, Any] = Depends(get_current_user)
    ) -> dict[str, Any]:
        total_w = sum(s.weight_pct for s in body.splits)
        if total_w <= 0:
            raise HTTPException(status_code=400, detail="Look-through split weights must be positive.")
        cls = db.upsert_classification(
            user["id"],
            symbol_key=body.symbol_key,
            display_name=body.display_name,
            asset_kind=body.asset_kind,
            splits=[s.model_dump() for s in body.splits],
            expense_ratio_pct=body.expense_ratio_pct,
            sector=body.sector,
            source="user",
        )
        return {"classification": cls}

    # ── Execution Checklist Plans ─────────────────────────────────────────────

    @app.post("/api/rebalance/plans")
    def create_rebalance_plan(
        request: Request,
        body: RebalancePlanCreateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        today_s = today_iso_in_tz(resolve_request_tz(request))
        title = body.title.strip() or f"{today_s} — Action Checklist"
        resolved_actions: list[dict[str, Any]] = []
        for act in body.actions or []:
            item = act.model_dump()
            acc_id = str(item.get("account_id") or "").strip()
            if acc_id:
                acc = db.get_account(user["id"], acc_id)
                if acc:
                    item["account_id"] = acc["id"]
                    if not item.get("account_name"):
                        item["account_name"] = acc["name"]
                    if not item.get("institution"):
                        item["institution"] = acc["institution"]
                    item["tax_bucket"] = acc["tax_bucket"]
                else:
                    item["account_id"] = None
            resolved_actions.append(item)
        summary = (
            dict(body.summary)
            if isinstance(body.summary, dict)
            else {
                "notes": (
                    ["Created as an empty checklist."]
                    if not resolved_actions
                    else [f"Created checklist with {len(resolved_actions)} item(s)."]
                )
            }
        )
        saved = db.create_rebalance_plan(
            user["id"],
            title=title,
            mode=body.mode or "manual",
            new_cash_usd=body.new_cash_usd,
            daf_gift_usd=body.daf_gift_usd,
            cash_withdraw_usd=body.cash_withdraw_usd,
            min_trade_usd=float(body.min_trade_usd or 0.0),
            pricing_mode=body.pricing_mode,
            summary=summary,
            actions=resolved_actions,
        )
        return {"plan": saved}

    @app.get("/api/rebalance/plans")
    def list_rebalance_plans(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return {"plans": db.list_rebalance_plans(user["id"])}

    @app.post("/api/rebalance/plans/{plan_id}/actions")
    def add_rebalance_action(
        plan_id: str,
        body: RebalanceActionCreateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        try:
            act = db.add_action_to_plan(user["id"], plan_id, body.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"action": act}

    @app.patch("/api/rebalance/actions/{action_id}")
    def update_rebalance_action(
        action_id: str,
        body: RebalanceActionUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        patch = body.model_dump(exclude_none=True)
        for key in ("est_price_usd", "executed_amount_usd"):
            if key in body.model_fields_set:
                patch[key] = getattr(body, key)
        acc_id = patch.pop("account_id", None)
        if acc_id:
            acc = db.get_account(user["id"], str(acc_id))
            if acc:
                patch["account_id"] = acc["id"]
                patch["account_name"] = acc["name"]
                patch["institution"] = acc["institution"]
                patch["tax_bucket"] = acc["tax_bucket"]
        try:
            act = db.update_rebalance_action(user["id"], action_id, patch)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if not act:
            raise HTTPException(status_code=404, detail="Action item not found.")
        return {"action": act}

    @app.delete("/api/rebalance/actions/{action_id}")
    def delete_rebalance_action(
        action_id: str,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, bool]:
        if not db.delete_rebalance_action(user["id"], action_id):
            raise HTTPException(status_code=404, detail="Action item not found.")
        return {"ok": True}

    @app.post("/api/rebalance/plans/{plan_id}/apply-interim")
    def apply_plan_interim(
        request: Request, plan_id: str, user: dict[str, Any] = Depends(get_current_user)
    ) -> dict[str, Any]:
        try:
            snaps = apply_completed_plan_as_interim_snapshots(
                db, user["id"], plan_id, today=today_in_tz(resolve_request_tz(request))
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"snapshots": snaps}

    @app.delete("/api/rebalance/plans/{plan_id}")
    def delete_rebalance_plan(plan_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_rebalance_plan(user["id"], plan_id):
            raise HTTPException(status_code=404, detail="Rebalance plan not found.")
        return {"ok": True}

    # ── What-If / Flyer Sizing Lab ────────────────────────────────────────────

    @app.post("/api/whatif/analyze")
    async def whatif_analyze(
        body: WhatIfAnalyzeRequest, user: dict[str, Any] = Depends(get_current_user)
    ) -> dict[str, Any]:
        overview = _build_full_overview(db, market, user["id"], pricing_mode=body.pricing_mode)
        cand_sym = body.ticker.strip().upper()
        held_syms = [h["ticker"].upper() for h in overview["holdings"] if h.get("ticker") and not h.get("is_cash")]
        all_syms = sorted(set(held_syms) | {cand_sym})
        if body.refresh_market:
            cache = await asyncio.to_thread(market.refresh_symbols, all_syms, force=False, include_analytics=True)
        else:
            cache = market.get_cached(all_syms)
        try:
            result = analyze_whatif_scenario(
                overview=overview,
                target_buckets=overview["target_buckets"],
                policy=overview["policy"],
                market_cache=cache,
                ticker=cand_sym,
                funding_source=body.funding_source,
                target_account_id=body.target_account_id,
                trim_holding_id=body.trim_holding_id,
                sizing_mode=body.sizing_mode,
                sizing_value=body.sizing_value,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"result": result}

    @app.get("/api/whatif/scenarios")
    def list_whatif(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return {"scenarios": db.list_whatif_scenarios(user["id"])}

    @app.post("/api/whatif/scenarios")
    def save_whatif(body: WhatIfSaveRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        saved = db.save_whatif_scenario(user["id"], body.model_dump())
        return {"scenario": saved}

    @app.delete("/api/whatif/scenarios/{scenario_id}")
    def delete_whatif(scenario_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_whatif_scenario(user["id"], scenario_id):
            raise HTTPException(status_code=404, detail="Scenario not found.")
        return {"ok": True}

    @app.post("/api/whatif/promote-to-plan")
    def promote_whatif_to_plan(
        request: Request, body: WhatIfPromoteRequest, user: dict[str, Any] = Depends(get_current_user)
    ) -> dict[str, Any]:
        plans = db.list_rebalance_plans(user["id"])
        target_plan = None
        if body.plan_id:
            target_plan = next((p for p in plans if p["id"] == body.plan_id), None)
        if not target_plan:
            target_plan = next((p for p in plans if p["status"] == "active"), None)
        if not target_plan:
            target_plan = db.create_rebalance_plan(
                user["id"],
                title=f"{today_iso_in_tz(resolve_request_tz(request))} — Action Checklist",
                mode="full_tax_aware",
                new_cash_usd=body.trade_usd if body.funding_source == "new_cash" else 0.0,
                min_trade_usd=250.0,
                pricing_mode="statement",
                summary={"notes": ["Created from What-If Lab."]},
                actions=[],
            )

        acc = db.get_account(user["id"], body.target_account_id) if body.target_account_id else None
        created_actions: list[dict[str, Any]] = []

        # Optional trim sell leg first if funding by trimming an existing holding
        if body.funding_source == "trim_holding" and body.trim_holding_id:
            overview = _build_full_overview(db, market, user["id"], pricing_mode="statement")
            trim_h = next((h for h in overview["holdings"] if h["id"] == body.trim_holding_id), None)
            if trim_h:
                created_actions.append(
                    db.add_action_to_plan(
                        user["id"],
                        target_plan["id"],
                        {
                            "account_id": trim_h["account_id"],
                            "account_name": trim_h["account_name"],
                            "institution": trim_h["institution"],
                            "tax_bucket": trim_h["tax_bucket"],
                            "action": "sell",
                            "ticker": trim_h["ticker"] or trim_h["name"],
                            "target_ticker": body.ticker.upper(),
                            "amount_usd": body.trade_usd,
                            "est_price_usd": trim_h.get("effective_price_usd"),
                            "est_shares": round(body.trade_usd / trim_h["effective_price_usd"], 4)
                            if trim_h.get("effective_price_usd")
                            else None,
                            "rationale": f"Trim {trim_h['ticker'] or trim_h['name']} to fund {body.ticker.upper()} flyer.",
                            "tax_note": body.tax_note or "Verify tax lots before selling.",
                            "est_tax_usd": body.est_funding_tax_usd,
                        },
                    )
                )

        flyer_buckets = [b for b in db.list_target_buckets(user["id"]) if b.get("is_flyer_sleeve")]
        fb = flyer_buckets[0] if flyer_buckets else None
        created_actions.append(
            db.add_action_to_plan(
                user["id"],
                target_plan["id"],
                {
                    "account_id": acc["id"] if acc else None,
                    "account_name": acc["name"] if acc else "Brokerage Account",
                    "institution": acc["institution"] if acc else "Brokerage",
                    "tax_bucket": acc["tax_bucket"] if acc else "taxable",
                    "action": "buy",
                    "ticker": body.ticker.upper(),
                    "bucket_id": fb["id"] if fb else "",
                    "bucket_name": fb["name"] if fb else "Flyers",
                    "amount_usd": body.trade_usd,
                    "est_shares": body.est_shares,
                    "est_price_usd": body.est_price_usd,
                    "rationale": body.rationale or f"What-If Lab flyer position in {body.ticker.upper()}.",
                    "tax_note": body.tax_note or "New flyer position.",
                    "est_tax_usd": 0.0,
                },
            )
        )
        return {"plan": db.get_rebalance_plan(user["id"], target_plan["id"]), "added_actions": created_actions}

    # ── AI Advisor Chat & 1-Click Proposals ───────────────────────────────────

    @app.get("/api/chat/threads")
    def list_chat_threads(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return {"threads": db.list_chat_threads(user["id"])}

    @app.get("/api/chat/thread")
    def get_chat_thread(
        thread_id: str = Query(default=""),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        thread = db.get_chat_thread(user["id"], thread_id) if thread_id else None
        if not thread:
            thread = db.get_or_create_default_thread(user["id"])
        messages = db.list_chat_messages(user["id"], thread["id"])
        threads = db.list_chat_threads(user["id"])
        return {
            "thread": thread,
            "threads": threads,
            "messages": messages,
            "is_running": runner.is_running(f"chat:{user['id']}"),
            "default_model": cfg.resolve_auto_model(user["role"], workflow="chat"),
        }

    @app.post("/api/chat/reset")
    def reset_chat(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        thread = db.reset_chat_thread(user["id"])
        return {"thread": thread, "threads": db.list_chat_threads(user["id"]), "messages": []}

    @app.delete("/api/chat/threads/{thread_id}")
    def delete_chat_thread(thread_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        if not db.delete_chat_thread(user["id"], thread_id):
            raise HTTPException(status_code=404, detail="Thread not found.")
        next_thread = db.get_or_create_default_thread(user["id"])
        return {
            "ok": True,
            "thread": next_thread,
            "threads": db.list_chat_threads(user["id"]),
            "messages": db.list_chat_messages(user["id"], next_thread["id"]),
        }

    @app.post("/api/chat/cancel")
    async def cancel_chat(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        cancelled = await runner.cancel(f"chat:{user['id']}")
        return {"cancelled": cancelled}

    @app.post("/api/chat/attachments")
    async def upload_chat_attachment(
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        _fields, uploaded_file = await _parse_upload_request(request, allow_json=False)
        if uploaded_file is None:
            raise HTTPException(status_code=400, detail="Attachment file is required.")
        raw_bytes, raw_filename, _raw_mime = uploaded_file
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Attachment is empty.")
        if len(raw_bytes) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Attachment exceeds 25 MB limit.")

        orig_name = _safe_filename(raw_filename or "attachment.png")
        ext = Path(orig_name).suffix.lower()
        allowed_exts = {".png", ".jpg", ".jpeg", ".webp", ".heic", ".heif", ".txt", ".md", ".pdf", ".csv"}
        if ext not in allowed_exts:
            raise HTTPException(status_code=400, detail=f"Unsupported attachment type: {ext}")

        ws_dir = cfg.user_workspace_dir(user["id"]) / "advisor"
        att_dir = ws_dir / "attachments"
        att_dir.mkdir(parents=True, exist_ok=True)
        att_id = new_id("att")
        out_name = f"{att_id}_{orig_name}"
        out_path = att_dir / out_name

        # Convert HEIC/HEIF images to PNG so agy/vision reads them reliably
        if ext in {".heic", ".heif"}:
            import io

            import pillow_heif
            from PIL import Image, ImageOps

            pillow_heif.register_heif_opener()
            with Image.open(io.BytesIO(raw_bytes)) as img:
                img = ImageOps.exif_transpose(img).convert("RGB")
                out_name = f"{att_id}_{Path(orig_name).stem}.png"
                out_path = att_dir / out_name
                img.save(out_path, format="PNG")
        else:
            out_path.write_bytes(raw_bytes)
        os.chmod(out_path, 0o600)
        return {
            "attachment": {
                "id": att_id,
                "filename": orig_name,
                "relpath": f"attachments/{out_name}",
            }
        }

    @app.post("/api/chat/stream")
    async def stream_chat(body: ChatStreamRequest, user: dict[str, Any] = Depends(get_current_user)):
        # Enforce optional monthly member/app token & USD limits
        _check_usage_limits(user, auth_mode=runner.auth_mode_for_role(user["role"]))

        ws_dir = cfg.user_workspace_dir(user["id"]) / "advisor"
        ws_dir.mkdir(parents=True, exist_ok=True)
        # Validate attachment relpaths strictly stay inside ws_dir/attachments
        valid_attachments: list[dict[str, str]] = []
        att_root = (ws_dir / "attachments").resolve()
        for att in body.attachments or []:
            rel = str(att.get("relpath") or "").strip()
            if not rel:
                continue
            try:
                candidate = (ws_dir / rel).resolve()
                candidate.relative_to(att_root)
                if candidate.is_file():
                    valid_attachments.append(
                        {"filename": str(att.get("filename") or candidate.name), "relpath": rel}
                    )
            except (OSError, ValueError):
                continue

        thread = db.get_chat_thread(user["id"], body.thread_id) if body.thread_id else None
        if not thread:
            thread = db.get_or_create_default_thread(user["id"])
        display_msg = body.message
        if valid_attachments:
            att_names = ", ".join(a["filename"] for a in valid_attachments)
            display_msg = f"{body.message}\n\n_(Attached: {att_names})_"
        user_msg = db.add_chat_message(
            user["id"],
            thread["id"],
            role="user",
            content=display_msg,
            context=body.context,
        )
        overview = _build_full_overview(db, market, user["id"], pricing_mode=body.pricing_mode)
        plans = db.list_rebalance_plans(user["id"])
        sel_plan_id = str((body.context or {}).get("selected_plan_id") or "").strip()
        active_plan = next((p for p in plans if p["id"] == sel_plan_id), None) if sel_plan_id else None
        if not active_plan:
            active_plan = next((p for p in plans if p["status"] == "active"), plans[0] if plans else None)
        treasury_curve = await asyncio.to_thread(market.get_treasury_yield_curve)

        prompt = build_advisor_prompt(
            user_message=body.message,
            overview=overview,
            policy=overview["policy"],
            target_buckets=overview["target_buckets"],
            active_plan=active_plan,
            client_context=body.context,
            attachments=valid_attachments,
            treasury_curve=treasury_curve,
            custom_prompt=load_custom_prompt(cfg.data_dir),
        )
        model = cfg.resolve_auto_model(user["role"], workflow="chat")
        # Drop an up-to-date sanitized portfolio JSON summary inside /workspace for Python verification scripts
        (ws_dir / "portfolio_state.json").write_text(
            json.dumps(
                {
                    "total_value_usd": overview["total_value_usd"],
                    "pricing_mode": overview["pricing_mode"],
                    "allocations": overview["leaf_allocations"],
                    "tax_buckets": overview["tax_buckets"],
                    "guardrails": overview["guardrails"],
                    "policy": overview["policy"],
                    "treasury_yield_curve": treasury_curve,
                    "active_checklist": active_plan,
                    "saved_checklists": [
                        {"id": p["id"], "title": p["title"], "status": p["status"], "action_count": len(p.get("actions") or [])}
                        for p in plans
                    ],
                    "accounts": [
                        {
                            "id": a["id"],
                            "name": a["name"],
                            "institution": a["institution"],
                            "tax_bucket": a["tax_bucket"],
                            "is_auto_rebalancing": a.get("is_auto_rebalancing", False),
                            "total_value_usd": a["total_value_usd"],
                        }
                        for a in overview["accounts"]
                    ],
                    "holdings": [
                        {
                            "account_name": h["account_name"],
                            "tax_bucket": h["tax_bucket"],
                            "ticker": h["ticker"],
                            "name": h["name"],
                            "asset_kind": h.get("asset_kind", ""),
                            "rebalance_policy": h.get("rebalance_policy", "normal"),
                            "daf_priority": h.get("daf_priority", False),
                            "shares": h["shares"],
                            "value_usd": h["effective_value_usd"],
                            "cost_basis_usd": h["cost_basis_usd"],
                            "unrealized_gain_usd": h["unrealized_gain_usd"],
                            "has_short_term_lots": h["has_short_term_lots"],
                            "splits": h["splits"],
                        }
                        for h in overview["holdings"]
                    ],
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        runner.prepare_workspace(
            ws_dir,
            user_role=user["role"],
            active_tab=str((body.context or {}).get("active_tab") or ""),
        )

        async def _event_gen():
            yield _sse("user_message", {"message": user_msg})
            steps: list[dict[str, Any]] = []
            chunks: list[str] = []
            sanitizer = StreamingProposalSanitizer("portfolio-proposal")
            conv_id = thread.get("agy_conversation_id") or ""
            active_model = model
            final_text = ""
            pre_parsed_proposals: list[dict[str, Any]] = []
            error_text = ""
            usage: dict[str, Any] = {}
            duration = 0.0

            def _build_recovery_prompt() -> str:
                prior = [
                    m for m in db.list_chat_messages(user["id"], thread["id"])
                    if m.get("id") != user_msg.get("id")
                ]
                transcript = format_recovery_transcript(prior)
                return f"{transcript}\n\n{prompt}" if transcript else prompt

            run_kwargs: dict[str, Any] = {
                "scope_key": f"chat:{user['id']}",
                "turn_id": new_id("c"),
                "user_id": user["id"],
                "user_role": user["role"],
                "workspace_dir": ws_dir,
                "prompt": prompt,
                "conversation_id": conv_id,
                "model": model,
                "active_tab": str((body.context or {}).get("active_tab") or ""),
            }
            if isinstance(runner, ToolboxAgentRunner):
                run_kwargs["fallback_prompt"] = _build_recovery_prompt

            async for ev in runner.run_turn(**run_kwargs):
                kind = ev["type"]
                if kind == "init":
                    if ev.get("conversation_id"):
                        conv_id = ev["conversation_id"]
                        db.update_thread_conversation_id(user["id"], thread["id"], conv_id)
                    if ev.get("model"):
                        active_model = str(ev["model"])
                    yield _sse("init", ev)
                elif kind == "delta":
                    chunks.append(ev["text"])
                    safe_delta, prop_ev = sanitizer.feed_chunk(ev["text"])
                    if safe_delta:
                        yield _sse("delta", {"text": safe_delta})
                    if prop_ev:
                        yield _sse("proposal_building", prop_ev)
                elif kind == "proposal_building":
                    yield _sse("proposal_building", {"titles": list(ev.get("titles") or [])})
                elif kind == "step":
                    steps.append(ev["step"])
                    yield _sse("step", {"step": ev["step"]})
                elif kind == "error":
                    error_text = ev["error"]
                    yield _sse("error", {"error": error_text})
                elif kind == "result":
                    if ev.get("conversation_id"):
                        conv_id = ev["conversation_id"]
                        db.update_thread_conversation_id(user["id"], thread["id"], conv_id)
                    if ev.get("model"):
                        active_model = str(ev["model"])
                    final_text = ev.get("response") or "".join(chunks)
                    if isinstance(ev.get("proposals"), list) and ev["proposals"]:
                        pre_parsed_proposals = list(ev["proposals"])
                    error_text = ev.get("error") or error_text
                    usage = ev.get("usage") or {}
                    duration = float(ev.get("duration_seconds") or 0.0)

            db.log_usage(
                user_id=user["id"],
                email=user["email"],
                user_role=user["role"],
                auth_mode=runner.auth_mode_for_role(user["role"]),
                workflow="chat",
                model=active_model,
                usage=usage,
                duration_seconds=duration,
            )

            if error_text and not final_text:
                yield _sse("error", {"error": error_text})
                return

            tail = sanitizer.flush_chunk()
            if tail:
                yield _sse("delta", {"text": tail})

            clean_md, parsed_proposals = extract_proposals_from_response(final_text)
            if not parsed_proposals and pre_parsed_proposals:
                parsed_proposals = [ensure_canonical_envelope(p) for p in pre_parsed_proposals]
            asst_msg = db.add_chat_message(
                user["id"],
                thread["id"],
                role="assistant",
                content=clean_md or final_text,
                steps=steps,
                context={"model": active_model, "duration_seconds": duration},
            )
            saved_proposals = []
            for p in parsed_proposals:
                saved_proposals.append(
                    db.create_chat_proposal(
                        user["id"],
                        thread_id=thread["id"],
                        message_id=asst_msg["id"],
                        proposal_type=p.get("action") or p.get("proposal_type", ""),
                        title=p["title"],
                        summary=p["summary"],
                        payload=p["payload"],
                        meta=p.get("meta") if isinstance(p.get("meta"), dict) else {},
                    )
                )
            asst_msg["proposals"] = saved_proposals
            yield _sse("done", {"message": asst_msg, "model": active_model, "duration_seconds": duration})

        return StreamingResponse(
            _event_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def _proposal_ctx(request: Request, user_id: str, summary: str = "") -> PortfolioProposalContext:
        return PortfolioProposalContext(
            user_id=user_id,
            db=db,
            today_iso=today_iso_in_tz(resolve_request_tz(request)),
            proposal_summary=summary,
        )

    @app.post("/api/chat/proposals/{proposal_id}/apply")
    def apply_chat_proposal(
        request: Request, proposal_id: str, user: dict[str, Any] = Depends(get_current_user)
    ) -> dict[str, Any]:
        prop = db.get_chat_proposal(user["id"], proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        if prop["status"] == "applied":
            return {"ok": True, "proposal": prop, "already_applied": True}

        envelope = ensure_canonical_envelope(prop)
        ctx = _proposal_ctx(request, user["id"], summary=str(prop.get("summary") or ""))
        try:
            res = proposal_registry.apply_one(envelope, context=ctx, raise_on_error=True)
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        updated_prop = db.update_chat_proposal_envelope(user["id"], proposal_id, res["proposal"])
        assert updated_prop is not None
        return {
            "ok": True,
            "proposal": updated_prop,
            "result": dict(res.get("data") or {}),
            "summary": res.get("summary", ""),
            "undoable": bool(res.get("undoable")),
            "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
            "refresh_hints": list(res.get("refresh_hints") or []),
        }

    @app.post("/api/chat/proposals/batch-apply")
    @app.post("/api/advisor/proposals/batch-apply")
    def batch_apply_chat_proposals(
        request: Request,
        body: BatchApplyProposalsRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        targets: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw_pid in body.proposal_ids:
            pid = str(raw_pid or "").strip()
            if not pid or pid in seen:
                continue
            seen.add(pid)
            prop = db.get_chat_proposal(user["id"], pid)
            if prop:
                targets.append(ensure_canonical_envelope(prop))
        if not targets:
            raise HTTPException(status_code=400, detail="No proposals provided to apply.")

        ctx = _proposal_ctx(request, user["id"])
        batch_res = proposal_registry.apply_batch(targets, context=ctx)
        persisted_applied: list[dict[str, Any]] = []
        for prop_env in batch_res.get("applied") or []:
            saved = db.update_chat_proposal_envelope(user["id"], str(prop_env["id"]), prop_env)
            persisted_applied.append(saved or prop_env)
        for prop_env in batch_res.get("failed") or []:
            if isinstance(prop_env, dict) and prop_env.get("id"):
                db.update_chat_proposal_envelope(user["id"], str(prop_env["id"]), prop_env)
        batch_res["applied"] = persisted_applied
        return batch_res

    @app.post("/api/chat/proposals/{proposal_id}/undo")
    @app.post("/api/advisor/proposals/{proposal_id}/undo")
    def undo_chat_proposal(
        request: Request,
        proposal_id: str,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        prop = db.get_chat_proposal(user["id"], proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        envelope = ensure_canonical_envelope(prop)
        ctx = _proposal_ctx(request, user["id"])
        try:
            res = proposal_registry.undo_applied(envelope, context=ctx)
        except ProposalUndoExpiredError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        updated_prop = db.update_chat_proposal_envelope(user["id"], proposal_id, res["proposal"])
        assert updated_prop is not None
        return {
            "ok": True,
            "proposal": updated_prop,
            "summary": res.get("summary", ""),
            "refresh_hints": list(res.get("refresh_hints") or []),
            "data": dict(res.get("data") or {}),
        }

    @app.post("/api/chat/proposals/dismiss")
    @app.post("/api/advisor/proposals/dismiss")
    def batch_dismiss_chat_proposals(
        body: DismissProposalsRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        ids = [str(pid).strip() for pid in body.proposal_ids if str(pid).strip()]
        if body.proposal_id.strip():
            ids.insert(0, body.proposal_id.strip())
        ids = list(dict.fromkeys(ids))
        if not ids:
            raise HTTPException(status_code=400, detail="No proposal_id provided to dismiss.")
        dismissed: list[dict[str, Any]] = []
        for pid in ids:
            prop = db.get_chat_proposal(user["id"], pid)
            if not prop or prop.get("status") != "pending":
                continue
            res = proposal_registry.dismiss_one(ensure_canonical_envelope(prop), reason=body.reason)
            updated = db.update_chat_proposal_envelope(user["id"], pid, res["proposal"])
            dismissed.append(updated or res["proposal"])
        return {"ok": True, "dismissed": dismissed, "count": len(dismissed)}

    @app.post("/api/chat/proposals/{proposal_id}/dismiss")
    def dismiss_chat_proposal(proposal_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        prop = db.get_chat_proposal(user["id"], proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        res = proposal_registry.dismiss_one(ensure_canonical_envelope(prop))
        updated = db.update_chat_proposal_envelope(user["id"], proposal_id, res["proposal"])
        if not updated:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        return {"ok": True, "proposal": updated}

    # ── Optional Sample Portfolio Loader (great for trying out the UI!) ───────

    @app.post("/api/demo/seed")
    def seed_sample_portfolio(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        if db.list_accounts(user["id"]):
            raise HTTPException(status_code=400, detail="Sample portfolio can only be loaded into an empty workspace.")

        acc_tax = db.create_account(
            user["id"],
            name="Fidelity Individual Brokerage",
            institution="Fidelity",
            account_mask="****4821",
            account_type="taxable_brokerage",
            tax_bucket="taxable",
            is_sample=True,
        )
        acc_roth = db.create_account(
            user["id"],
            name="Fidelity Roth IRA",
            institution="Fidelity",
            account_mask="****9034",
            account_type="roth_ira",
            tax_bucket="tax_free",
            is_sample=True,
        )
        acc_401k = db.create_account(
            user["id"],
            name="Employer 401(k)",
            institution="Vanguard",
            account_mask="****1172",
            account_type="401k",
            tax_bucket="tax_deferred",
            is_sample=True,
        )

        # Older snapshot so timeline chart immediately comes alive!
        db.create_snapshot(
            user["id"],
            account_id=acc_tax["id"],
            as_of_date="2025-12-31",
            source_type="manual",
            is_sample=True,
            holdings=[
                {"ticker": "VTI", "name": "Vanguard Total Stock Market ETF", "shares": 420, "price_usd": 280.0, "market_value_usd": 117600.0, "cost_basis_usd": 84000.0},
                {"ticker": "VXUS", "name": "Vanguard Total International Stock ETF", "shares": 420, "price_usd": 60.0, "market_value_usd": 25200.0, "cost_basis_usd": 24000.0},
                {"ticker": "SPAXX", "name": "Fidelity Government Money Market", "shares": 16000, "price_usd": 1.0, "market_value_usd": 16000.0, "cost_basis_usd": 16000.0, "is_cash": True},
            ],
        )
        db.create_snapshot(
            user["id"],
            account_id=acc_roth["id"],
            as_of_date="2025-12-31",
            source_type="manual",
            is_sample=True,
            holdings=[
                {"ticker": "QQQ", "name": "Invesco QQQ Trust", "shares": 95, "price_usd": 500.0, "market_value_usd": 47500.0, "cost_basis_usd": 31000.0},
                {"ticker": "NVDA", "name": "NVIDIA Corp", "shares": 50, "price_usd": 130.0, "market_value_usd": 6500.0, "cost_basis_usd": 3800.0},
            ],
        )
        db.create_snapshot(
            user["id"],
            account_id=acc_401k["id"],
            as_of_date="2025-12-31",
            source_type="manual",
            is_sample=True,
            holdings=[
                {"ticker": "VFIFX", "name": "Vanguard Target Retirement 2050", "shares": 1300, "price_usd": 52.0, "market_value_usd": 67600.0},
                {"ticker": "BND", "name": "Vanguard Total Bond Market ETF", "shares": 320, "price_usd": 72.0, "market_value_usd": 23040.0},
            ],
        )

        # Latest drifted snapshot (US Equities drifted overweight, Intl underweight!)
        db.create_snapshot(
            user["id"],
            account_id=acc_tax["id"],
            as_of_date="2026-11-30",
            source_type="manual",
            is_sample=True,
            holdings=[
                {"ticker": "VTI", "name": "Vanguard Total Stock Market ETF", "shares": 420, "price_usd": 325.0, "market_value_usd": 136500.0, "cost_basis_usd": 84000.0},
                {"ticker": "VXUS", "name": "Vanguard Total International Stock ETF", "shares": 420, "price_usd": 62.0, "market_value_usd": 26040.0, "cost_basis_usd": 24000.0},
                {"ticker": "SPAXX", "name": "Fidelity Government Money Market", "shares": 24000, "price_usd": 1.0, "market_value_usd": 24000.0, "cost_basis_usd": 24000.0, "is_cash": True},
            ],
        )
        db.create_snapshot(
            user["id"],
            account_id=acc_roth["id"],
            as_of_date="2026-11-30",
            source_type="manual",
            is_sample=True,
            holdings=[
                {"ticker": "QQQ", "name": "Invesco QQQ Trust", "shares": 95, "price_usd": 565.0, "market_value_usd": 53675.0, "cost_basis_usd": 31000.0},
                {"ticker": "NVDA", "name": "NVIDIA Corp", "shares": 50, "price_usd": 148.0, "market_value_usd": 7400.0, "cost_basis_usd": 3800.0},
            ],
        )
        db.create_snapshot(
            user["id"],
            account_id=acc_401k["id"],
            as_of_date="2026-11-30",
            source_type="manual",
            is_sample=True,
            holdings=[
                {"ticker": "VFIFX", "name": "Vanguard Target Retirement 2050", "shares": 1300, "price_usd": 56.5, "market_value_usd": 73450.0},
                {"ticker": "BND", "name": "Vanguard Total Bond Market ETF", "shares": 320, "price_usd": 73.5, "market_value_usd": 23520.0},
            ],
        )
        return {"overview": _build_full_overview(db, market, user["id"], pricing_mode="statement")}

    @app.post("/api/portfolio/clear")
    def clear_portfolio_data(
        body: PortfolioClearRequest, user: dict[str, Any] = Depends(get_current_user)
    ) -> dict[str, Any]:
        if body.scope == "all":
            stmt_dir = cfg.user_statements_dir(user["id"])
            for snap in db.list_snapshots(user["id"]):
                if snap.get("raw_file_path"):
                    _delete_disk_file_safely(snap["raw_file_path"], stmt_dir)
            for imp in db.list_staged_imports(user["id"], limit=-1):
                if imp.get("raw_file_path"):
                    _delete_disk_file_safely(imp["raw_file_path"], stmt_dir)

        counts = db.clear_user_portfolio_data(user["id"], only_sample=body.scope == "sample")
        return {
            "deleted": counts,
            "overview": _build_full_overview(db, market, user["id"], pricing_mode="statement"),
        }

    return app
