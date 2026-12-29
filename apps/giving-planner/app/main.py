from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import os
import re
import shutil
import time
import uuid
from collections.abc import AsyncIterator
from datetime import date, timedelta
from email.parser import BytesParser
from email.policy import default as email_default_policy
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
    Response,
)
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.agent_runner import GivingAgentRunner
from app.analytics import compute_overview
from app.auth import (
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    AuthError,
    TokenSigner,
    verify_google_credential,
)
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import Database, format_ein, normalize_ein, normalize_org_key
from app.extractor import (
    GEMINI_MODEL,
    MAX_EXTRACT_BYTES,
    ExtractionError,
    extract_donation_receipt,
    extract_org_profile,
    extract_pdf_text_local,
)
from app.parsers import parse_giving_csv
from app.portfolio_bridge import build_bridge_hub, fetch_portfolio_context
from app.prompts import (
    build_advisor_prompt,
    export_advisor_workspace,
)
from app.proposals import GivingProposalContext, build_proposal_registry
from app.propublica import ProPublicaError, fetch_org_990, search_nonprofits
from toolbox_core.agent_runner import (
    ToolboxAgentRunner,
    format_recovery_transcript,
    format_sse_event,
)
from toolbox_core.auth import healthz_response, install_origin_csrf_middleware
from toolbox_core.bootstrap import build_bootstrap_payload, register_bootstrap_routes
from toolbox_core.bridges import verify_internal_bridge_request
from toolbox_core.config import touch_activity
from toolbox_core.csv_safe import sanitize_csv_row
from toolbox_core.proposals import ProposalError, ProposalUndoExpiredError, normalize_proposal
from toolbox_core.ui import (
    manifest_response,
    mount_app_static,
    mount_toolbox_ui,
    sw_response,
    toolbox_ui_head_tags,
)

logger = logging.getLogger("giving_planner.main")
STATIC_DIR = Path(__file__).resolve().parent / "static"
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
ALLOWED_ORG_DOC_EXTENSIONS: frozenset[str] = frozenset(
    {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".txt", ".csv"}
)

_GIVING_SW_ROUTES_JS = r"""
self.__TOOLBOX_SW__.cacheableApiPaths = [
  "/api/bootstrap",
  "/api/me",
  "/api/overview",
  "/api/orgs",
  "/api/grants",
  "/api/contributions",
  "/api/causes",
  "/api/slates"
];
self.__TOOLBOX_SW__.offlineHeader = "X-Giving-Offline-Cache";
self.__TOOLBOX_SW__.offlineMessage = "Server asleep or offline; cached giving data unavailable.";
self.__TOOLBOX_SW__.extraFetchHandler = function givingExtraFetch(event, helpers) {
  const req = event.request;
  if (req.method !== "GET") return false;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return false;
  const path = url.pathname;
  const cfg = helpers.cfg;

  if (path.startsWith("/orgs/")) {
    event.respondWith(
      (async function handleOrgRoute() {
        const cache = await caches.open(cfg.shellCache);
        try {
          const resp = await helpers.fetchWithTimeout(req, cfg.shellTimeoutMs);
          if (!helpers.isOriginUnavailable(resp) && resp.status === 200) {
            cache.put("/", resp.clone());
            return resp;
          }
        } catch {
          // Offline or sleeping behind Wake Portal
        }
        const cached = (await cache.match("/")) || (await cache.match(req));
        if (cached) return cached;
        return fetch(req);
      })()
    );
    return true;
  }

  if (path.startsWith("/api/orgs/") && path.split("/").length === 4) {
    event.respondWith(
      (async function handleOrgApi() {
        const cache = await caches.open(cfg.dataCache);
        try {
          const resp = await helpers.fetchWithTimeout(req, cfg.apiTimeoutMs);
          if (!helpers.isOriginUnavailable(resp) && resp.status === 200) {
            cache.put(req, resp.clone());
            return resp;
          }
          if (resp && (resp.status === 401 || resp.status === 403 || resp.status === 404)) {
            return resp;
          }
        } catch {
          // Offline or sleeping behind Wake Portal
        }
        const cached = await cache.match(req);
        if (cached) {
          const headers = new Headers(cached.headers);
          headers.set(cfg.offlineHeader, "1");
          return new Response(cached.body, {
            status: cached.status,
            statusText: cached.statusText,
            headers: headers,
          });
        }
        return new Response(
          JSON.stringify({ detail: cfg.offlineMessage, offline: true }),
          {
            status: 503,
            headers: {
              "Content-Type": "application/json",
              [cfg.offlineHeader]: "miss",
            },
          }
        );
      })()
    );
    return true;
  }

  return false;
};
""".strip()


def _parse_bool_flag(raw: Any, default: bool = True) -> bool:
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


async def _parse_form_and_files(
    request: Request,
) -> tuple[dict[str, str], list[tuple[str, str, bytes, str]]]:
    """Parse multipart/form-data, x-www-form-urlencoded, or JSON without requiring python-multipart."""
    content_type = (request.headers.get("content-type") or "").lower()
    fields: dict[str, str] = {}
    files: list[tuple[str, str, bytes, str]] = []

    if "application/json" in content_type or not content_type:
        raw_body = await request.body()
        if not raw_body.strip():
            return fields, files
        try:
            obj = json.loads(raw_body.decode("utf-8"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON request body.") from exc
        if not isinstance(obj, dict):
            raise HTTPException(status_code=400, detail="Request body must be a JSON object.")
        for k, v in obj.items():
            if v is not None:
                fields[str(k)] = v if isinstance(v, str) else json.dumps(v)
        return fields, files

    if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        try:
            form = await request.form()
            for key, val in form.multi_items():
                if hasattr(val, "read"):
                    raw_bytes = await val.read()
                    fname = str(getattr(val, "filename", "") or "")
                    ctype = str(getattr(val, "content_type", "") or "")
                    files.append((str(key), fname, raw_bytes, ctype))
                else:
                    fields[str(key)] = str(val)
            return fields, files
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
                    disp_name = str(part.get_param("name", header="content-disposition") or "").strip()
                    part_filename = part.get_filename() or ""
                    payload = part.get_payload(decode=True) or b""
                    if part_filename or disp_name in {"file", "files", "image", "media"}:
                        ctype = part.get_content_type() or ""
                        files.append((disp_name or "file", part_filename, payload, ctype))
                    elif disp_name:
                        fields[disp_name] = payload.decode("utf-8", errors="replace")
            return fields, files

        parsed = parse_qs(raw_body.decode("utf-8", errors="replace"), keep_blank_values=True)
        for k, vals in parsed.items():
            fields[str(k)] = vals[0] if vals else ""
        return fields, files

    raise HTTPException(
        status_code=415,
        detail="Unsupported Content-Type. Send multipart/form-data, form-urlencoded, or application/json.",
    )


# ── Pydantic Request Schemas ─────────────────────────────────────────────────


class GoogleAuthRequest(BaseModel):
    credential: str


class SettingsUpdateRequest(BaseModel):
    daf_provider: str | None = None
    annual_giving_target_usd: float | None = None
    target_pct_of_portfolio: float | None = None
    review_cadence_months: int | None = None
    marginal_fed_state_rate_pct: float | None = None
    ltcg_rate_pct: float | None = None
    thesis_notes: str | None = None


class CauseCreateRequest(BaseModel):
    name: str
    target_pct: float = 0.0
    color: str = "#4a6318"
    description: str = ""
    slug: str = ""


class CauseUpdateRequest(BaseModel):
    name: str | None = None
    target_pct: float | None = None
    color: str | None = None
    description: str | None = None
    sort_order: int | None = None


class OrgCreateRequest(BaseModel):
    name: str
    ein: str = ""
    cause_bucket_id: str | None = None
    status: str = "active"
    verdict: str = "unreviewed"
    city: str = ""
    state: str = ""
    website: str = ""
    summary_notes: str = ""


class OrgUpdateRequest(BaseModel):
    name: str | None = None
    ein: str | None = None
    cause_bucket_id: str | None = None
    status: str | None = None
    verdict: str | None = None
    city: str | None = None
    state: str | None = None
    website: str | None = None
    summary_notes: str | None = None
    last_reviewed_at: str | None = None


class OrgEnrichRequest(BaseModel):
    ein: str = ""
    force_refresh: bool = False


class OrgAuditRequest(BaseModel):
    verdict: str = "keep"
    reviewed_at: str = ""
    score_evidence: int | None = None
    score_cost_effectiveness: int | None = None
    score_room_for_funding: int | None = None
    score_transparency: int | None = None
    score_alignment: int | None = None
    external_ratings: dict[str, Any] | None = None
    rationale_md: str = ""


class GrantCreateRequest(BaseModel):
    org_id: str | None = None
    org_name: str = ""
    ein: str = ""
    cause_bucket_id: str | None = None
    grant_date: str
    paid_date: str = ""
    amount_usd: float
    channel: str = "daf"
    status: str = "approved"
    designation: str = ""
    is_recurring: bool = False
    memo: str = ""


class GrantUpdateRequest(BaseModel):
    org_id: str | None = None
    grant_date: str | None = None
    paid_date: str | None = None
    amount_usd: float | None = None
    channel: str | None = None
    status: str | None = None
    designation: str | None = None
    is_recurring: bool | None = None
    memo: str | None = None


class ContributionCreateRequest(BaseModel):
    contrib_date: str
    fmv_usd: float
    asset_kind: str = "stock"
    asset_source: str = ""
    symbol: str = ""
    asset_description: str = ""
    shares: float | None = None
    cost_basis_usd: float | None = None
    status: str = "complete"
    memo: str = ""


class ContributionUpdateRequest(BaseModel):
    contrib_date: str | None = None
    date_estimated: bool | None = None
    asset_kind: str | None = None
    symbol: str | None = None
    asset_description: str | None = None
    shares: float | None = None
    fmv_usd: float | None = None
    cost_basis_usd: float | None = None
    status: str | None = None
    memo: str | None = None


class DafCheckpointRequest(BaseModel):
    as_of_date: str
    balance_usd: float
    notes: str = ""
    holdings: list[dict[str, Any]] | None = None


class SlateItemInput(BaseModel):
    org_id: str
    amount_usd: float
    designation: str = ""
    rationale: str = ""


class SlateUpsertRequest(BaseModel):
    title: str
    target_budget_usd: float = 0.0
    notes: str = ""
    items: list[SlateItemInput] = []


class SlateExecuteRequest(BaseModel):
    grant_date: str = ""
    channel: str = "daf"
    item_ids: list[str] | None = None


class AdvisorThreadCreateRequest(BaseModel):
    title: str = "New Giving Audit"


class AdvisorMessageRequest(BaseModel):
    message: str
    timeframe: str = "12m"
    year: int | None = None
    channel: str = "all"
    custom_from: str = ""
    custom_to: str = ""
    client_context: dict[str, Any] | None = None


class ApplyProposalPayload(BaseModel):
    proposal_id: str = ""
    id: str = ""
    action: str = ""
    proposal_type: str = ""
    title: str = ""
    summary: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


class BatchApplyProposalsPayload(BaseModel):
    proposal_ids: list[str] = Field(default_factory=list)
    proposals: list[dict[str, Any]] = Field(default_factory=list)


class DismissProposalsPayload(BaseModel):
    proposal_id: str = ""
    proposal_ids: list[str] = Field(default_factory=list)
    reason: str = ""


def _touch_activity(settings: Settings) -> None:
    touch_activity(settings.activity_touch_path, data_dir=settings.data_dir)


def _estimate_cost_usd(usage: dict[str, int], model: str) -> float:
    inp = int(usage.get("input_tokens") or 0)
    out = int(usage.get("output_tokens") or 0)
    cached = int(usage.get("cached_tokens") or 0)
    uncached = max(0, inp - cached)
    low_m = (model or "").lower()
    if "neon" in low_m or "pro" in low_m:
        return round((uncached * 1.25 + cached * 0.3125 + out * 10.0) / 1_000_000.0, 5)
    return round((uncached * 0.30 + cached * 0.075 + out * 2.50) / 1_000_000.0, 5)


def create_giving_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    signer = TokenSigner(cfg.app_secret_key)
    proposal_registry = build_proposal_registry()
    bridge_hub = build_bridge_hub(cfg)
    runner = GivingAgentRunner(cfg, proposal_registry=proposal_registry, bridge_hub=bridge_hub)
    applied_proposals_cache: dict[tuple[str, str], dict[str, Any]] = {}

    app = FastAPI(title="Giving Planner", docs_url=None, redoc_url=None)
    app.state.settings = cfg
    app.state.db = db
    app.state.runner = runner
    app.state.proposal_registry = proposal_registry
    app.state.bridge_hub = bridge_hub

    install_origin_csrf_middleware(app, get_allowed_origins=(cfg.giving_origin,))
    mount_toolbox_ui(app)
    static_url = mount_app_static(app, STATIC_DIR)

    def _public_boot_config() -> dict[str, Any]:
        return {
            "app_key": "giving",
            "app_name": "Giving Planner",
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "dev_bypass_enabled": bool(not cfg.secure_cookies and cfg.dev_bypass_email),
            "wake_origin": cfg.wake_origin,
            "base_domain": cfg.base_domain,
            "has_wake_hub": bool(cfg.wake_origin),
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
        }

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

    def _suite_for_user(user: dict[str, Any]) -> dict[str, Any]:
        return get_suite_apps_for_user(
            email=user["email"],
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="giving",
            base_domain=cfg.base_domain,
            user_role=str(user.get("role") or ""),
        )

    def get_current_user(request: Request) -> dict[str, Any]:
        token = request.cookies.get(SESSION_COOKIE, "")
        if not token:
            raise HTTPException(status_code=401, detail="Not authenticated.")
        data = signer.verify_session(token)
        if not data:
            raise HTTPException(status_code=401, detail="Session expired or invalid.")
        user = db.get_user(str(data["uid"]))
        if not user:
            raise HTTPException(status_code=401, detail="User not found.")
        # Enforce live-reloading allowlist on every request (except active local HTTP dev bypass match)
        if not cfg.secure_cookies and cfg.dev_bypass_email and user["email"] == cfg.dev_bypass_email:
            role = "admin"
        else:
            role = cfg.role_for_email(user["email"])
            if not role:
                raise HTTPException(status_code=403, detail="Account is no longer on the allowlist.")
        if role != user.get("role"):
            user = db.upsert_user(
                email=user["email"],
                name=user.get("name", ""),
                picture=user.get("picture", ""),
                role=role,
            )
        _touch_activity(cfg)
        return user

    def _build_user_overview(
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

    def _check_usage_limits(user: dict[str, Any], *, auth_mode: str) -> None:
        if auth_mode != "api_key":
            return
        limits = cfg.effective_limits()
        u_usage = db.get_monthly_usage(user["id"])
        a_usage = db.get_monthly_usage(None)
        if user["role"] != "admin":
            if limits["member_monthly_token_limit"] > 0 and u_usage["total_tokens"] >= limits["member_monthly_token_limit"]:
                raise HTTPException(status_code=429, detail="Monthly member AI token limit reached.")
            if limits["member_monthly_usd_limit"] > 0 and u_usage["total_cost_usd"] >= limits["member_monthly_usd_limit"]:
                raise HTTPException(status_code=429, detail="Monthly member AI budget limit reached.")
        if limits["app_monthly_token_limit"] > 0 and a_usage["total_tokens"] >= limits["app_monthly_token_limit"]:
            raise HTTPException(status_code=429, detail="Monthly app AI token limit reached.")
        if limits["app_monthly_usd_limit"] > 0 and a_usage["total_cost_usd"] >= limits["app_monthly_usd_limit"]:
            raise HTTPException(status_code=429, detail="Monthly app AI budget limit reached.")

    # ── Static, Health & PWA Shell ───────────────────────────────────────────

    @app.get("/healthz")
    def healthz() -> Response:
        return healthz_response(wake_origin=cfg.wake_origin)

    @app.get("/favicon.ico")
    def favicon() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "icon.svg",
            media_type="image/svg+xml",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/manifest.json")
    def manifest() -> Response:
        return manifest_response(STATIC_DIR / "manifest.json", static_url)

    @app.get("/sw.js")
    def service_worker() -> Response:
        return sw_response(
            "giving",
            app_static_dir=STATIC_DIR,
            extra_precache=[
                "/",
                "/manifest.json",
                static_url("icon.svg"),
                static_url("styles.css"),
                static_url("charts.js"),
                static_url("app.js"),
            ],
            extra_routes_js=_GIVING_SW_ROUTES_JS,
        )

    @app.get("/", response_class=HTMLResponse)
    @app.get("/orgs/{org_id}", response_class=HTMLResponse)
    def index_page(org_id: str = "") -> HTMLResponse:
        _ = org_id
        html_src = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        head_tags = toolbox_ui_head_tags("giving", include_advisor=True, include_importmap=True)
        boot_json = json.dumps(_public_boot_config()).replace("</", "<\\/")
        rendered = (
            html_src.replace("<!-- TOOLBOX_UI_HEAD -->", head_tags)
            .replace('href="/static/styles.css"', f'href="{static_url("styles.css")}"')
            .replace('src="/static/app.js"', f'src="{static_url("app.js")}"')
            .replace('"/static/icon.svg"', f'"{static_url("icon.svg")}"')
            .replace("__BOOT_CONFIG_JSON__", boot_json)
        )
        return HTMLResponse(content=rendered, headers={"Cache-Control": "no-store"})

    # ── Internal Bridge (for future lightweight Tax app) ─────────────────────

    @app.get("/internal/context")
    def internal_giving_context(
        request: Request,
        email: str = Query(..., min_length=3, max_length=254),
        tax_year: int | None = Query(default=None),
    ) -> dict[str, Any]:
        """Read-only localhost charitable giving summary bridge for sibling or local apps."""
        verify_internal_bridge_request(request, cfg.internal_context_token)

        norm_email = email.strip().lower()
        user = db.get_user_by_email(norm_email)
        if not user:
            return {"found": False, "email": norm_email}

        yr = tax_year or date.today().year
        ov, _ = _build_user_overview(
            user,
            timeframe="full_year",
            year=yr,
            channel="all",
            include_portfolio=False,
        )
        kpis = ov["kpis"]
        return {
            "found": True,
            "email": norm_email,
            "tax_year": yr,
            "is_sample_data": ov["is_sample_data"],
            "daf_contributions_fmv_usd": kpis["total_contributed_usd"],
            "daf_stock_contributions_fmv_usd": kpis["stock_contributed_usd"],
            "daf_cash_contributions_fmv_usd": kpis["cash_contributed_usd"],
            "direct_charitable_grants_usd": kpis["direct_granted_usd"],
            "total_deductible_giving_usd": round(
                float(kpis["total_contributed_usd"]) + float(kpis["direct_granted_usd"]), 2
            ),
            "daf_grants_distributed_usd": kpis["daf_granted_usd"],
            "avoided_capital_gains_usd": kpis["avoided_gain_usd"],
            "daf_balance_usd": kpis["daf_balance_usd"],
            "daf_balance_as_of": kpis["daf_balance_as_of"],
        }

    # ── Auth & Session ───────────────────────────────────────────────────────

    @app.get("/api/public-config")
    @app.get("/api/config")
    def public_config() -> dict[str, Any]:
        return _public_boot_config()

    def _user_capabilities(_user: dict[str, Any]) -> dict[str, Any]:
        return {
            "advisor": True,
            "propublica_990": True,
            "gemini_extract": bool(cfg.gemini_api_key),
            "portfolio_bridge": bool(cfg.portfolio_bridge_url and cfg.portfolio_bridge_token),
        }

    def _user_bootstrap_extra(user: dict[str, Any]) -> dict[str, Any]:
        return {
            "settings": db.get_user_settings(user["id"]),
            "usage": db.get_monthly_usage(user["id"]),
            "limits": cfg.effective_limits(),
        }

    def _bootstrap_for_user(user: dict[str, Any]) -> dict[str, Any]:
        return build_bootstrap_payload(
            "giving",
            user["email"],
            is_admin=(str(user.get("role") or "") == "admin"),
            user_name=str(user.get("name") or ""),
            user_role=str(user.get("role") or "member"),
            user_extra={"id": user["id"], "picture": user.get("picture", "")},
            suite=_suite_for_user(user),
            capabilities=_user_capabilities(user),
            extra=_user_bootstrap_extra(user),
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
        return _bootstrap_for_user(user)

    @app.post("/api/auth/dev-login")
    def auth_dev_login(response: Response) -> dict[str, Any]:
        if cfg.secure_cookies or not cfg.dev_bypass_email:
            raise HTTPException(status_code=403, detail="Local dev bypass login is disabled.")
        user = db.upsert_user(
            email=cfg.dev_bypass_email,
            name="Local Developer",
            picture="",
            role="admin",
        )
        _set_session_cookie(response, user)
        _touch_activity(cfg)
        return _bootstrap_for_user(user)

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, bool]:
        response.delete_cookie(key=SESSION_COOKIE, path="/")
        return {"ok": True}

    register_bootstrap_routes(
        app,
        app_key="giving",
        get_current_user=get_current_user,
        capabilities=_user_capabilities,
        extra_builder=_user_bootstrap_extra,
        suite_builder=_suite_for_user,
        also_auth_me=True,
        allowlist_file=cfg.allowlist_file,
        wake_origin=cfg.wake_origin,
        base_domain=cfg.base_domain,
    )

    # ── Overview, Settings, Sample & Export ──────────────────────────────────

    @app.get("/api/overview")
    def api_overview(
        timeframe: str = Query(default="12m"),
        year: int | None = Query(default=None),
        channel: str = Query(default="all"),
        custom_from: str = Query(default=""),
        custom_to: str = Query(default=""),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        ov, _ = _build_user_overview(
            user,
            timeframe=timeframe,
            year=year,
            channel=channel,
            custom_from=custom_from,
            custom_to=custom_to,
        )
        ov["settings"] = db.get_user_settings(user["id"])
        ov["causes"] = db.list_causes(user["id"])
        ov["checkpoints"] = db.list_daf_checkpoints(user["id"])[:10]
        ov["slates"] = db.list_slates(user["id"])
        ov["import_batches"] = db.list_import_batches(user["id"], limit=15)
        return ov

    @app.patch("/api/settings")
    def api_update_settings(
        body: SettingsUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        return db.update_user_settings(user["id"], body.model_dump(exclude_none=True))

    @app.post("/api/sample/seed")
    def api_seed_sample(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return db.seed_sample_data(user["id"])

    @app.post("/api/sample/clear")
    async def api_clear_sample(
        request: Request,
        force: bool = Query(default=False),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        eff_force = bool(force)
        if not eff_force:
            ctype = (request.headers.get("content-type") or "").lower()
            if "application/json" in ctype:
                raw_body = await request.body()
                if raw_body:
                    try:
                        parsed = json.loads(raw_body.decode("utf-8"))
                        if isinstance(parsed, dict) and parsed.get("force") is True:
                            eff_force = True
                    except (ValueError, UnicodeDecodeError):
                        pass

        user_settings = db.get_user_settings(user["id"])
        if not eff_force and not user_settings.get("is_sample_data") and db.has_user_data(user["id"]):
            raise HTTPException(
                status_code=409,
                detail="Workspace contains non-sample giving data. Pass force=true to clear all workspace data.",
            )

        db.clear_all_user_data(user["id"])
        docs_dir = cfg.user_org_docs_dir(user["id"])
        if docs_dir.is_dir():
            for entry in docs_dir.iterdir():
                try:
                    if entry.is_dir() and not entry.is_symlink():
                        shutil.rmtree(entry, ignore_errors=True)
                    else:
                        entry.unlink(missing_ok=True)
                except OSError:
                    pass
        return {"cleared": True}

    @app.get("/api/export")
    def api_export(
        format: str = Query(default="json"),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> Response:
        fmt = format.strip().lower()
        base_headers = {
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        }
        if fmt == "csv":
            grants = db.list_grants(user["id"])
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(
                ["grant_date", "org_name", "ein", "cause", "amount_usd", "channel", "status", "designation", "memo"]
            )
            for g in grants:
                w.writerow(
                    sanitize_csv_row(
                        [
                            g["grant_date"],
                            g["org_name"],
                            g.get("org_ein_formatted", ""),
                            g.get("cause_name") or "",
                            f"{float(g['amount_usd']):.2f}",
                            g["channel"],
                            g["status"],
                            g.get("designation", ""),
                            g.get("memo", ""),
                        ]
                    )
                )
            return Response(
                content=buf.getvalue(),
                media_type="text/csv; charset=utf-8",
                headers={
                    **base_headers,
                    "Content-Disposition": 'attachment; filename="giving-grants-export.csv"',
                },
            )
        payload = db.export_all_user_data(user["id"])
        return JSONResponse(
            content=payload,
            headers={
                **base_headers,
                "Content-Disposition": 'attachment; filename="giving-planner-export.json"',
            },
        )

    # ── Causes ───────────────────────────────────────────────────────────────

    @app.get("/api/causes")
    def api_list_causes(user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
        return db.list_causes(user["id"])

    @app.post("/api/causes", status_code=201)
    def api_create_cause(
        body: CauseCreateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        try:
            return db.create_cause(user["id"], **body.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch("/api/causes/{cause_id}")
    def api_update_cause(
        cause_id: str,
        body: CauseUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        updated = db.update_cause(user["id"], cause_id, body.model_dump(exclude_none=True))
        if not updated:
            raise HTTPException(status_code=404, detail="Cause bucket not found.")
        return updated

    @app.delete("/api/causes/{cause_id}")
    def api_delete_cause(
        cause_id: str,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, bool]:
        if not db.delete_cause(user["id"], cause_id):
            raise HTTPException(status_code=404, detail="Cause bucket not found.")
        return {"deleted": True}

    # ── Organizations, ProPublica 990 Enrichment, Audits & Docs ──────────────

    @app.get("/api/orgs")
    def api_list_orgs(user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
        ov, _ = _build_user_overview(user, timeframe="12m", include_portfolio=False)
        return ov["organizations"]

    @app.post("/api/orgs", status_code=201)
    def api_create_org(
        body: OrgCreateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        try:
            org, created = db.find_or_create_org(user["id"], **body.model_dump())
            return {**org, "created": created}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/orgs/extract")
    async def api_extract_org(
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        _check_usage_limits(user, auth_mode="api_key")
        fields, uploaded_files = await _parse_form_and_files(request)
        clean_text = (fields.get("text") or "").strip()[:16000]
        lookup_propublica = _parse_bool_flag(fields.get("lookup_propublica"), default=True)
        raw: bytes | None = None
        mime_type = ""
        filename = ""
        if uploaded_files:
            _, filename, raw_bytes, mime_type = uploaded_files[0]
            if len(raw_bytes) > MAX_EXTRACT_BYTES:
                raise HTTPException(status_code=413, detail="File exceeds 12 MiB limit.")
            if not raw_bytes:
                if not clean_text:
                    raise HTTPException(status_code=400, detail="Uploaded file is empty.")
            else:
                raw = raw_bytes

        if raw is None and not clean_text:
            raise HTTPException(
                status_code=400,
                detail="Provide a charity name, URL, blurb, or screenshot/PDF to extract.",
            )

        causes = db.list_causes(user["id"])
        usage: dict[str, int] = {}
        try:
            extracted = await asyncio.to_thread(
                extract_org_profile,
                cfg,
                raw,
                text=clean_text,
                mime_type=mime_type,
                filename=filename,
                causes=causes,
                usage_out=usage,
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        if usage.get("input_tokens") or usage.get("output_tokens"):
            db.record_usage(
                user["id"],
                model=GEMINI_MODEL,
                auth_mode="api_key",
                input_tokens=int(usage.get("input_tokens") or 0),
                output_tokens=int(usage.get("output_tokens") or 0),
                cached_tokens=int(usage.get("cached_tokens") or 0),
                cost_usd=_estimate_cost_usd(usage, GEMINI_MODEL),
            )

        propublica_info: dict[str, Any] | None = None
        if lookup_propublica:
            target_ein = normalize_ein(extracted.get("ein"))
            candidates: list[dict[str, Any]] = []
            try:
                if not target_ein and len(extracted.get("name") or "") >= 2:
                    candidates = await asyncio.to_thread(search_nonprofits, extracted["name"], limit=5)
                    if candidates:
                        ckey = normalize_org_key(extracted["name"])
                        exact = [c for c in candidates if normalize_org_key(c["name"]) == ckey]
                        if exact:
                            target_ein = exact[0]["ein"]
                        elif len(candidates) == 1:
                            target_ein = candidates[0]["ein"]

                if target_ein:
                    res = await asyncio.to_thread(fetch_org_990, target_ein)
                    org_meta = res.get("org_meta") or {}
                    filings = res.get("filings") or []
                    extracted["ein"] = res["ein"]
                    extracted["ein_formatted"] = format_ein(res["ein"])
                    if not extracted["name"] and org_meta.get("name"):
                        extracted["name"] = str(org_meta["name"])[:160]
                    propublica_info = {
                        "matched": True,
                        "ein": res["ein"],
                        "ein_formatted": format_ein(res["ein"]),
                        "org_meta": org_meta,
                        "filings_count": len(filings),
                        "latest_990": filings[0] if filings else None,
                    }
                elif candidates:
                    propublica_info = {
                        "matched": False,
                        "candidates": candidates,
                    }
            except ProPublicaError as exc:
                logger.debug("Optional ProPublica enrichment skipped during org extract: %s", exc)

        return {**extracted, "propublica": propublica_info}

    @app.get("/api/orgs/{org_id}")
    def api_get_org(org_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        org = db.get_org(user["id"], org_id)
        if not org:
            raise HTTPException(status_code=404, detail="Organization not found.")
        org["grants"] = db.list_grants(user["id"], org_id=org_id)
        return org

    @app.patch("/api/orgs/{org_id}")
    def api_update_org(
        org_id: str,
        body: OrgUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        payload = body.model_dump(exclude_unset=True)
        updated = db.update_org(user["id"], org_id, payload)
        if not updated:
            raise HTTPException(status_code=404, detail="Organization not found.")
        return updated

    @app.delete("/api/orgs/{org_id}")
    def api_delete_org(org_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_org(user["id"], org_id):
            raise HTTPException(status_code=404, detail="Organization not found.")
        return {"deleted": True}

    @app.get("/api/propublica/search")
    def api_propublica_search(
        q: str = Query(..., min_length=2, max_length=120),
        state: str = Query(default="", max_length=2),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        try:
            results = search_nonprofits(q, state=state, limit=12)
            return {"query": q, "results": results}
        except ProPublicaError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.post("/api/orgs/{org_id}/enrich-990")
    def api_enrich_org_990(
        org_id: str,
        body: OrgEnrichRequest | None = None,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        org = db.get_org(user["id"], org_id)
        if not org:
            raise HTTPException(status_code=404, detail="Organization not found.")
        req = body or OrgEnrichRequest()
        target_ein = normalize_ein(req.ein) or normalize_ein(org.get("ein"))
        candidates: list[dict[str, Any]] = []

        if not target_ein:
            try:
                candidates = search_nonprofits(org["name"], limit=8)
            except ProPublicaError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            if not candidates:
                raise HTTPException(
                    status_code=404,
                    detail=f"No ProPublica matches found for '{org['name']}'. Search manually or enter its 9-digit EIN.",
                )
            # Pick exact canonical match if available, otherwise top high-confidence match if unambiguous
            org_ckey = normalize_org_key(org["name"])
            exact = [c for c in candidates if normalize_org_key(c["name"]) == org_ckey]
            if exact:
                target_ein = exact[0]["ein"]
            elif len(candidates) == 1:
                target_ein = candidates[0]["ein"]
            else:
                return {
                    "matched": False,
                    "needs_selection": True,
                    "org": org,
                    "candidates": candidates,
                }

        # Check 7-day SQLite cache unless force_refresh or EIN changed
        if (
            not req.force_refresh
            and org.get("ein") == target_ein
            and org.get("propublica_synced_at")
            and org.get("filings_990")
        ):
            try:
                synced_dt = date.fromisoformat(org["propublica_synced_at"][:10])
                if date.today() - synced_dt < timedelta(days=7):
                    return {"matched": True, "cached": True, "org": org}
            except ValueError:
                pass

        try:
            res = fetch_org_990(target_ein)
        except ProPublicaError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        updated = db.save_org_propublica(
            user["id"],
            org_id,
            ein=res["ein"],
            org_meta=res["org_meta"],
            filings=res["filings"],
        )
        return {"matched": True, "cached": False, "org": updated}

    @app.post("/api/orgs/enrich-missing")
    def api_enrich_missing_orgs(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        orgs = db.list_orgs(user["id"])
        targets = [o for o in orgs if o.get("status") != "sunset" and not o.get("filings_990")]
        enriched: list[str] = []
        needs_review: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []

        for idx, org in enumerate(targets[:15]):
            if idx > 0:
                time.sleep(0.25)
            ein = normalize_ein(org.get("ein"))
            try:
                if not ein:
                    cands = search_nonprofits(org["name"], limit=5)
                    if not cands:
                        needs_review.append({"org_id": org["id"], "name": org["name"], "reason": "No ProPublica match"})
                        continue
                    ckey = normalize_org_key(org["name"])
                    exact = [c for c in cands if normalize_org_key(c["name"]) == ckey]
                    if exact:
                        ein = exact[0]["ein"]
                    elif len(cands) == 1:
                        ein = cands[0]["ein"]
                    else:
                        needs_review.append(
                            {
                                "org_id": org["id"],
                                "name": org["name"],
                                "reason": f"{len(cands)} matches — pick EIN in org detail",
                                "candidates": cands[:4],
                            }
                        )
                        continue
                res = fetch_org_990(ein)
                db.save_org_propublica(
                    user["id"],
                    org["id"],
                    ein=res["ein"],
                    org_meta=res["org_meta"],
                    filings=res["filings"],
                )
                enriched.append(org["name"])
            except ProPublicaError as exc:
                errors.append({"org_id": org["id"], "name": org["name"], "error": str(exc)})

        return {
            "checked": len(targets[:15]),
            "enriched": enriched,
            "needs_review": needs_review,
            "errors": errors,
        }

    @app.post("/api/orgs/{org_id}/audits", status_code=201)
    def api_add_org_audit(
        org_id: str,
        body: OrgAuditRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        updated = db.add_org_audit(user["id"], org_id, **body.model_dump(), created_by="user")
        if not updated:
            raise HTTPException(status_code=404, detail="Organization not found.")
        return updated

    @app.post("/api/orgs/{org_id}/documents", status_code=201)
    async def api_upload_org_doc(
        org_id: str,
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        org = db.get_org(user["id"], org_id)
        if not org:
            raise HTTPException(status_code=404, detail="Organization not found.")
        fields, uploaded_files = await _parse_form_and_files(request)
        doc_kind = fields.get("doc_kind") or "impact_report"
        if not uploaded_files:
            raise HTTPException(status_code=400, detail="Uploaded document is required.")
        _, raw_fname, raw, raw_mime = uploaded_files[0]
        if not raw:
            raise HTTPException(status_code=400, detail="Uploaded document is empty.")
        if len(raw) > 20 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Document exceeds 20 MiB limit.")

        orig_name = Path(raw_fname or "report.pdf").name
        ext = Path(orig_name).suffix.lower()
        if ext not in ALLOWED_ORG_DOC_EXTENSIONS:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Unsupported document file extension '{ext or 'none'}'. "
                    f"Allowed types: {', '.join(sorted(ALLOWED_ORG_DOC_EXTENSIONS))}."
                ),
            )
        safe_name = _SAFE_FILENAME_RE.sub("_", orig_name)[:120] or f"report{ext}"
        docs_dir = cfg.user_org_docs_dir(user["id"])
        stored = docs_dir / f"{uuid.uuid4().hex[:8]}_{safe_name}"
        stored.write_bytes(raw)
        os.chmod(stored, 0o600)

        mime = (raw_mime or "application/pdf").split(";")[0].strip().lower()
        if mime == "application/pdf" or ext == ".pdf":
            extracted = extract_pdf_text_local(raw)
        elif mime.startswith("text/") or ext in {".txt", ".csv"}:
            extracted = raw.decode("utf-8", errors="replace")[:100_000]
        else:
            extracted = ""

        doc = db.add_org_document(
            user["id"],
            org_id,
            filename=orig_name,
            stored_path=str(stored),
            mime_type=mime,
            extracted_text=extracted,
            doc_kind=doc_kind,
        )
        return {
            "id": doc["id"],
            "filename": doc["filename"],
            "doc_kind": doc["doc_kind"],
            "text_length": len(doc["extracted_text"]),
            "uploaded_at": doc["uploaded_at"],
        }

    @app.delete("/api/orgs/{org_id}/documents/{doc_id}")
    def api_delete_org_doc(
        org_id: str,
        doc_id: str,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, bool]:
        deleted = db.delete_org_document(user["id"], doc_id, org_id=org_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Document not found.")
        try:
            Path(deleted["stored_path"]).unlink(missing_ok=True)
        except OSError:
            pass
        return {"deleted": True}

    # ── CSV Import (Multi-file Schwab Grants / Contributions / Positions / Brokerage) ──

    def _parse_column_map(raw_map: str) -> dict[str, str] | None:
        if not raw_map.strip():
            return None
        try:
            obj = json.loads(raw_map)
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="Invalid column_map JSON.") from exc

    @app.post("/api/import/preview")
    async def api_import_preview(
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        fields, uploaded_files = await _parse_form_and_files(request)
        if not uploaded_files:
            raise HTTPException(status_code=400, detail="Provide at least one CSV file to preview.")
        cmap = _parse_column_map(fields.get("column_map") or "")
        existing_g_fps = db.existing_grant_fingerprints(user["id"])
        existing_c_fps = db.existing_contribution_fingerprints(user["id"])
        existing_orgs = db.list_orgs(user["id"])
        known_eins = {o["ein"] for o in existing_orgs if o.get("ein")}
        known_keys = {o["canonical_key"] for o in existing_orgs}

        previews: list[dict[str, Any]] = []
        for _, raw_fname, raw, _ in uploaded_files[:10]:
            fname = raw_fname or "upload.csv"
            if not raw:
                continue
            text = raw.decode("utf-8-sig", errors="replace")
            try:
                parsed = parse_giving_csv(text, filename=fname, column_map=cmap)
            except ValueError as exc:
                previews.append({"filename": fname, "error": str(exc)})
                continue

            new_grants = [g for g in parsed["grants"] if g["fingerprint"] not in existing_g_fps]
            dup_grants = len(parsed["grants"]) - len(new_grants)

            backfill_preview = 0
            new_contribs = []
            dup_contribs = 0
            est_pool = [c for c in db.list_contributions(user["id"]) if c.get("date_estimated")]
            used_est_ids: set[str] = set()
            for c in parsed["contributions"]:
                if (
                    parsed["detected_format"] == "schwab_brokerage_daf_transfers"
                    and c.get("symbol")
                    and c.get("shares")
                    and not c.get("date_estimated")
                ):
                    sym_u = str(c["symbol"]).upper()
                    sh_f = float(c["shares"])
                    fmv_f = float(c.get("fmv_usd") or 0.0)
                    cands = [
                        e
                        for e in est_pool
                        if e["id"] not in used_est_ids
                        and str(e.get("symbol") or "").upper() == sym_u
                        and e.get("shares") is not None
                        and abs(float(e["shares"]) - sh_f) < 0.001
                    ]
                    if cands:
                        cands.sort(key=lambda e: abs(float(e["fmv_usd"]) - fmv_f))
                        used_est_ids.add(cands[0]["id"])
                        backfill_preview += 1
                        continue
                    if db.has_dated_contribution(
                        user["id"], contrib_date=c["contrib_date"], symbol=sym_u, shares=sh_f
                    ):
                        dup_contribs += 1
                        continue
                if c["fingerprint"] in existing_c_fps:
                    dup_contribs += 1
                else:
                    new_contribs.append(c)

            discovered_orgs: list[str] = []
            seen_new = set()
            for g in new_grants:
                ein = g.get("ein") or ""
                ck = g["canonical_key"]
                if (ein and ein in known_eins) or ck in known_keys or ck in seen_new:
                    continue
                seen_new.add(ck)
                discovered_orgs.append(g["org_name"])

            previews.append(
                {
                    "filename": fname,
                    "detected_format": parsed["detected_format"],
                    "needs_mapping": parsed.get("needs_mapping", False),
                    "headers": parsed.get("headers", []),
                    "as_of_date": parsed.get("as_of_date", ""),
                    "rows_total": parsed["rows_total"],
                    "rows_skipped": parsed["rows_skipped"],
                    "new_grants_count": len(new_grants),
                    "duplicate_grants_count": dup_grants,
                    "new_contributions_count": len(new_contribs),
                    "duplicate_contributions_count": dup_contribs,
                    "backfill_dates_count": backfill_preview,
                    "estimated_date_count": parsed.get("estimated_date_count", 0),
                    "discovered_orgs": discovered_orgs[:25],
                    "checkpoint": parsed.get("checkpoint"),
                    "sample_grants": new_grants[:5],
                    "sample_contributions": new_contribs[:5],
                    "warnings": parsed.get("warnings", []),
                }
            )
        return {"files": previews}

    @app.post("/api/import/commit")
    async def api_import_commit(
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        fields, uploaded_files = await _parse_form_and_files(request)
        if not uploaded_files:
            raise HTTPException(status_code=400, detail="Provide at least one CSV file to import.")
        cmap = _parse_column_map(fields.get("column_map") or "")
        uid = user["id"]
        # Clear sample flag once real data is imported
        if db.get_user_settings(uid).get("is_sample_data"):
            db.update_user_settings(uid, {"is_sample_data": False})

        existing_g_fps = db.existing_grant_fingerprints(uid)
        existing_c_fps = db.existing_contribution_fingerprints(uid)
        results: list[dict[str, Any]] = []
        created_org_ids: list[str] = []

        for _, raw_fname, raw, _ in uploaded_files[:10]:
            fname = raw_fname or "upload.csv"
            if not raw:
                continue
            text = raw.decode("utf-8-sig", errors="replace")
            try:
                parsed = parse_giving_csv(text, filename=fname, column_map=cmap)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"{fname}: {exc}") from exc

            if parsed.get("needs_mapping"):
                raise HTTPException(
                    status_code=400,
                    detail=f"{fname}: unrecognized CSV dialect — provide column mapping in preview first.",
                )

            g_ins = g_dup = c_ins = c_dup = backfilled = 0
            ckpt_saved = False

            batch = db.record_import_batch(
                uid,
                filename=fname,
                detected_format=parsed["detected_format"],
                rows_total=parsed["rows_total"],
                rows_inserted=0,
                rows_duplicate=0,
                rows_skipped=parsed["rows_skipped"],
                summary={},
            )

            for g in parsed["grants"]:
                fp = g["fingerprint"]
                if fp in existing_g_fps:
                    g_dup += 1
                    continue
                org, was_new = db.find_or_create_org(uid, name=g["org_name"], ein=g.get("ein", ""))
                if was_new:
                    created_org_ids.append(org["id"])
                db.create_grant(
                    uid,
                    org_id=org["id"],
                    grant_date=g["grant_date"],
                    paid_date=g.get("paid_date", ""),
                    amount_usd=g["amount_usd"],
                    channel=g.get("channel", "daf"),
                    status=g.get("status", "approved"),
                    designation=g.get("designation", ""),
                    external_ref=g.get("external_ref", ""),
                    fingerprint=fp,
                    memo=g.get("memo", ""),
                    raw_org_name=g["org_name"],
                    import_batch_id=batch["id"],
                )
                existing_g_fps.add(fp)
                g_ins += 1

            for c in parsed["contributions"]:
                # If this is a Schwab Brokerage transfer with real date, try backfilling an estimated 01/01/2001 DAF row first
                if (
                    parsed["detected_format"] == "schwab_brokerage_daf_transfers"
                    and c.get("symbol")
                    and c.get("shares")
                    and not c.get("date_estimated")
                ):
                    matched_id = db.backfill_estimated_contribution_date(
                        uid,
                        symbol=c["symbol"],
                        shares=float(c["shares"]),
                        real_date=c["contrib_date"],
                        fmv_hint=float(c["fmv_usd"]) if c.get("fmv_usd") else None,
                    )
                    if matched_id:
                        backfilled += 1
                        continue
                    if db.has_dated_contribution(
                        uid,
                        contrib_date=c["contrib_date"],
                        symbol=c["symbol"],
                        shares=float(c["shares"]),
                    ):
                        c_dup += 1
                        continue
                if c.get("backfill_only") or float(c.get("fmv_usd") or 0.0) <= 0:
                    continue
                fp = c["fingerprint"]
                if fp in existing_c_fps:
                    c_dup += 1
                    continue
                db.create_contribution(
                    uid,
                    contrib_date=c["contrib_date"],
                    raw_date=c.get("raw_date", c["contrib_date"]),
                    date_estimated=bool(c.get("date_estimated")),
                    asset_kind=c.get("asset_kind", "stock"),
                    asset_source=c.get("asset_source", ""),
                    symbol=c.get("symbol", ""),
                    asset_description=c.get("asset_description", ""),
                    shares=c.get("shares"),
                    fmv_usd=c["fmv_usd"],
                    cost_basis_usd=c.get("cost_basis_usd"),
                    status=c.get("status", "complete"),
                    external_ref=c.get("external_ref", ""),
                    fingerprint=fp,
                    memo=c.get("memo", ""),
                    import_batch_id=batch["id"],
                )
                existing_c_fps.add(fp)
                c_ins += 1

            ckpt = parsed.get("checkpoint")
            if ckpt:
                db.upsert_daf_checkpoint(
                    uid,
                    as_of_date=ckpt["as_of_date"],
                    balance_usd=ckpt["balance_usd"],
                    source="csv",
                    holdings=ckpt.get("holdings"),
                    notes=ckpt.get("notes", ""),
                )
                ckpt_saved = True

            # Update batch record counts
            with db._conn() as conn:
                conn.execute(
                    "UPDATE import_batches SET rows_inserted = ?, rows_duplicate = ?, summary_json = ? WHERE id = ?",
                    (
                        g_ins + c_ins + (1 if ckpt_saved else 0),
                        g_dup + c_dup,
                        json.dumps(
                            {
                                "grants_inserted": g_ins,
                                "grants_duplicate": g_dup,
                                "contributions_inserted": c_ins,
                                "contributions_duplicate": c_dup,
                                "dates_backfilled": backfilled,
                                "checkpoint_saved": ckpt_saved,
                            }
                        ),
                        batch["id"],
                    ),
                )

            results.append(
                {
                    "filename": fname,
                    "detected_format": parsed["detected_format"],
                    "grants_inserted": g_ins,
                    "grants_duplicate": g_dup,
                    "contributions_inserted": c_ins,
                    "contributions_duplicate": c_dup,
                    "dates_backfilled": backfilled,
                    "checkpoint_saved": ckpt_saved,
                    "warnings": parsed.get("warnings", []),
                }
            )

        return {"files": results, "created_org_ids": created_org_ids}

    @app.post("/api/extract-receipt")
    async def api_extract_receipt(
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        _check_usage_limits(user, auth_mode="api_key")
        fields, uploaded_files = await _parse_form_and_files(request)
        clean_text = (fields.get("text") or "").strip()[:16000]
        entry_kind = (fields.get("entry_kind") or "").strip().lower()
        raw: bytes | None = None
        mime_type = ""
        filename = ""
        if uploaded_files:
            _, filename, raw_bytes, mime_type = uploaded_files[0]
            if len(raw_bytes) > MAX_EXTRACT_BYTES:
                raise HTTPException(status_code=413, detail="File exceeds 12 MiB limit.")
            if not raw_bytes:
                if not clean_text:
                    raise HTTPException(status_code=400, detail="Uploaded file is empty.")
            else:
                raw = raw_bytes

        if raw is None and not clean_text:
            raise HTTPException(
                status_code=400,
                detail="Provide receipt text or upload an image/PDF to extract.",
            )

        usage: dict[str, int] = {}
        try:
            extracted = await asyncio.to_thread(
                extract_donation_receipt,
                cfg,
                raw,
                text=clean_text,
                mime_type=mime_type,
                filename=filename,
                default_entry_kind=entry_kind,
                usage_out=usage,
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        if usage.get("input_tokens") or usage.get("output_tokens"):
            db.record_usage(
                user["id"],
                model=GEMINI_MODEL,
                auth_mode="api_key",
                input_tokens=int(usage.get("input_tokens") or 0),
                output_tokens=int(usage.get("output_tokens") or 0),
                cached_tokens=int(usage.get("cached_tokens") or 0),
                cost_usd=_estimate_cost_usd(usage, GEMINI_MODEL),
            )
        return extracted

    # ── Grants, Contributions & DAF Checkpoints CRUD ─────────────────────────

    @app.get("/api/grants")
    def api_list_grants(
        date_from: str = Query(default=""),
        date_to: str = Query(default=""),
        channel: str = Query(default="all"),
        org_id: str = Query(default=""),
        cause_id: str = Query(default=""),
        search: str = Query(default=""),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> list[dict[str, Any]]:
        return db.list_grants(
            user["id"],
            date_from=date_from,
            date_to=date_to,
            channel=channel,
            org_id=org_id,
            cause_id=cause_id,
            search=search,
        )

    @app.post("/api/grants", status_code=201)
    def api_create_grant(
        body: GrantCreateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        oid = body.org_id
        if not oid:
            if not body.org_name.strip():
                raise HTTPException(status_code=400, detail="Either org_id or org_name is required.")
            org, _ = db.find_or_create_org(
                uid, name=body.org_name, ein=body.ein, cause_bucket_id=body.cause_bucket_id
            )
            oid = org["id"]
        elif not db.get_org(uid, oid):
            raise HTTPException(status_code=404, detail="Organization not found.")
        return db.create_grant(
            uid,
            org_id=oid,
            grant_date=body.grant_date,
            paid_date=body.paid_date,
            amount_usd=body.amount_usd,
            channel=body.channel,
            status=body.status,
            designation=body.designation,
            is_recurring=body.is_recurring,
            memo=body.memo,
            raw_org_name=body.org_name,
        )

    @app.patch("/api/grants/{grant_id}")
    def api_update_grant(
        grant_id: str,
        body: GrantUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        updated = db.update_grant(user["id"], grant_id, body.model_dump(exclude_none=True))
        if not updated:
            raise HTTPException(status_code=404, detail="Grant not found.")
        return updated

    @app.delete("/api/grants/{grant_id}")
    def api_delete_grant(grant_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_grant(user["id"], grant_id):
            raise HTTPException(status_code=404, detail="Grant not found.")
        return {"deleted": True}

    @app.get("/api/contributions")
    def api_list_contributions(
        date_from: str = Query(default=""),
        date_to: str = Query(default=""),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> list[dict[str, Any]]:
        return db.list_contributions(user["id"], date_from=date_from, date_to=date_to)

    @app.post("/api/contributions", status_code=201)
    def api_create_contribution(
        body: ContributionCreateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        return db.create_contribution(user["id"], **body.model_dump())

    @app.patch("/api/contributions/{contrib_id}")
    def api_update_contribution(
        contrib_id: str,
        body: ContributionUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        updated = db.update_contribution(user["id"], contrib_id, body.model_dump(exclude_unset=True))
        if not updated:
            raise HTTPException(status_code=404, detail="Contribution not found.")
        return updated

    @app.delete("/api/contributions/{contrib_id}")
    def api_delete_contribution(
        contrib_id: str, user: dict[str, Any] = Depends(get_current_user)
    ) -> dict[str, bool]:
        if not db.delete_contribution(user["id"], contrib_id):
            raise HTTPException(status_code=404, detail="Contribution not found.")
        return {"deleted": True}

    @app.get("/api/daf-checkpoints")
    def api_list_checkpoints(user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
        return db.list_daf_checkpoints(user["id"])

    @app.post("/api/daf-checkpoints", status_code=201)
    def api_upsert_checkpoint(
        body: DafCheckpointRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        return db.upsert_daf_checkpoint(
            user["id"],
            as_of_date=body.as_of_date,
            balance_usd=body.balance_usd,
            source="manual",
            holdings=body.holdings,
            notes=body.notes,
        )

    @app.delete("/api/daf-checkpoints/{checkpoint_id}")
    def api_delete_checkpoint(
        checkpoint_id: str, user: dict[str, Any] = Depends(get_current_user)
    ) -> dict[str, bool]:
        if not db.delete_daf_checkpoint(user["id"], checkpoint_id):
            raise HTTPException(status_code=404, detail="DAF checkpoint not found.")
        return {"deleted": True}

    # ── Grant Slates ─────────────────────────────────────────────────────────

    @app.get("/api/slates")
    def api_list_slates(user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
        return db.list_slates(user["id"])

    @app.post("/api/slates", status_code=201)
    def api_create_slate(
        body: SlateUpsertRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        return db.create_or_replace_slate(
            user["id"],
            title=body.title,
            target_budget_usd=body.target_budget_usd,
            notes=body.notes,
            items=[it.model_dump() for it in body.items],
        )

    @app.put("/api/slates/{slate_id}")
    def api_update_slate(
        slate_id: str,
        body: SlateUpsertRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        try:
            return db.create_or_replace_slate(
                user["id"],
                slate_id=slate_id,
                title=body.title,
                target_budget_usd=body.target_budget_usd,
                notes=body.notes,
                items=[it.model_dump() for it in body.items],
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/api/slates/{slate_id}")
    def api_delete_slate(slate_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_slate(user["id"], slate_id):
            raise HTTPException(status_code=404, detail="Grant slate not found.")
        return {"deleted": True}

    @app.post("/api/slates/{slate_id}/execute")
    def api_execute_slate(
        slate_id: str,
        body: SlateExecuteRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        try:
            return db.execute_slate(
                user["id"],
                slate_id,
                grant_date=body.grant_date,
                channel=body.channel,
                item_ids=body.item_ids,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # ── AI Giving Advisor (Shared ToolboxAgentRunner + Canonical Proposals v1) ──

    def _remember_proposal(user_id: str, proposal: dict[str, Any]) -> None:
        pid = str(proposal.get("id") or "")
        if not pid:
            return
        stored = dict(proposal)
        stored.setdefault("proposal_type", stored.get("action", ""))
        db.replace_proposal(user_id, pid, stored)
        applied_proposals_cache[(user_id, pid)] = stored
        if len(applied_proposals_cache) > 400:
            oldest_key = next(iter(applied_proposals_cache))
            applied_proposals_cache.pop(oldest_key, None)

    def _load_proposal_for_user(user_id: str, proposal_id: str) -> dict[str, Any] | None:
        pid = (proposal_id or "").strip()
        if not pid:
            return None
        found = db.find_proposal(user_id, pid)
        if found is not None:
            return dict(found[1])
        cached = applied_proposals_cache.get((user_id, pid))
        return dict(cached) if cached is not None else None

    @app.get("/api/advisor/threads")
    def api_list_threads(user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
        return db.list_advisor_threads(user["id"])

    @app.post("/api/advisor/threads", status_code=201)
    def api_create_thread(
        body: AdvisorThreadCreateRequest | None = None,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        req = body or AdvisorThreadCreateRequest()
        return db.create_advisor_thread(user["id"], title=req.title)

    @app.get("/api/advisor/threads/{thread_id}")
    def api_get_thread(thread_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        thread = db.get_advisor_thread(user["id"], thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail="Advisor thread not found.")
        return thread

    @app.delete("/api/advisor/threads/{thread_id}")
    def api_delete_thread(thread_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_advisor_thread(user["id"], thread_id):
            raise HTTPException(status_code=404, detail="Advisor thread not found.")
        return {"deleted": True}

    @app.post("/api/advisor/cancel")
    async def api_advisor_cancel(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        cancelled = await runner.cancel(user["id"])
        return {"cancelled": cancelled}

    @app.post("/api/advisor/proposals/{proposal_id}/apply")
    def api_apply_proposal(
        proposal_id: str, user: dict[str, Any] = Depends(get_current_user)
    ) -> dict[str, Any]:
        stored = _load_proposal_for_user(user["id"], proposal_id)
        if stored is None:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        if stored.get("status") == "applied":
            note = str((stored.get("meta") or {}).get("result_summary") or stored.get("result_note") or "Already applied.")
            return {"ok": True, "already_applied": True, "note": note, "summary": note, "proposal": stored}
        ctx = GivingProposalContext(user_id=user["id"], db=db)
        try:
            res = proposal_registry.apply_one(stored, context=ctx, raise_on_error=True)
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        applied_prop = res["proposal"]
        note = str(res.get("summary") or "")
        applied_prop["result_note"] = note
        _remember_proposal(user["id"], applied_prop)
        return {
            "ok": True,
            "note": note,
            "summary": note,
            "proposal": applied_prop,
            "undoable": bool(res.get("undoable")),
            "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
            "refresh_hints": list(res.get("refresh_hints") or []),
            "data": dict(res.get("data") or {}),
        }

    @app.post("/api/advisor/apply-proposal")
    def api_apply_proposal_envelope(
        body: ApplyProposalPayload,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        lookup_id = (body.proposal_id or body.id or "").strip()
        stored = _load_proposal_for_user(user["id"], lookup_id) if lookup_id else None
        if stored is not None:
            envelope = stored
        else:
            raw: dict[str, Any] = {
                "action": (body.action or body.proposal_type).strip(),
                "payload": body.payload or {},
            }
            if lookup_id:
                raw["id"] = lookup_id
            if body.title.strip():
                raw["title"] = body.title.strip()
            if body.summary.strip():
                raw["summary"] = body.summary.strip()
            try:
                envelope = normalize_proposal(raw)
            except ProposalError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        ctx = GivingProposalContext(user_id=user["id"], db=db)
        try:
            res = proposal_registry.apply_one(envelope, context=ctx, raise_on_error=True)
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        applied_prop = res["proposal"]
        note = str(res.get("summary") or "")
        applied_prop["result_note"] = note
        _remember_proposal(user["id"], applied_prop)
        return {
            "ok": True,
            "note": note,
            "summary": note,
            "proposal": applied_prop,
            "undoable": bool(res.get("undoable")),
            "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
            "refresh_hints": list(res.get("refresh_hints") or []),
            "data": dict(res.get("data") or {}),
        }

    @app.post("/api/advisor/proposals/batch-apply")
    def api_batch_apply_proposals(
        body: BatchApplyProposalsPayload,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        targets: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for pid in body.proposal_ids:
            clean_pid = str(pid or "").strip()
            if not clean_pid or clean_pid in seen_ids:
                continue
            found = _load_proposal_for_user(user["id"], clean_pid)
            if found is not None:
                targets.append(found)
                seen_ids.add(clean_pid)
        for raw_prop in body.proposals:
            if not isinstance(raw_prop, dict):
                continue
            pid = str(raw_prop.get("id") or "").strip()
            if pid and pid in seen_ids:
                continue
            stored = _load_proposal_for_user(user["id"], pid) if pid else None
            targets.append(stored if stored is not None else raw_prop)
            if pid:
                seen_ids.add(pid)
        if not targets:
            raise HTTPException(status_code=400, detail="No proposals provided to apply.")

        ctx = GivingProposalContext(user_id=user["id"], db=db)
        batch_res = proposal_registry.apply_batch(targets, context=ctx)
        for prop in batch_res.get("applied") or []:
            _remember_proposal(user["id"], prop)
        for prop in batch_res.get("failed") or []:
            if isinstance(prop, dict) and prop.get("id"):
                _remember_proposal(user["id"], prop)
        return batch_res

    @app.post("/api/advisor/proposals/dismiss")
    def api_dismiss_proposals_batch(
        body: DismissProposalsPayload,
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
            stored = _load_proposal_for_user(user["id"], pid)
            if stored is None or stored.get("status") != "pending":
                continue
            res = proposal_registry.dismiss_one(stored, reason=body.reason)
            updated = res["proposal"]
            _remember_proposal(user["id"], updated)
            dismissed.append(updated)
        return {"ok": True, "dismissed": dismissed, "count": len(dismissed)}

    @app.post("/api/advisor/proposals/{proposal_id}/dismiss")
    def api_dismiss_proposal(
        proposal_id: str, user: dict[str, Any] = Depends(get_current_user)
    ) -> dict[str, Any]:
        stored = _load_proposal_for_user(user["id"], proposal_id)
        if stored is None:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        if stored.get("status") == "dismissed":
            return {"ok": True, "proposal": stored}
        try:
            res = proposal_registry.dismiss_one(stored)
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        updated = res["proposal"]
        _remember_proposal(user["id"], updated)
        return {"ok": True, "proposal": updated}

    @app.post("/api/advisor/proposals/{proposal_id}/undo")
    def api_undo_proposal(
        proposal_id: str, user: dict[str, Any] = Depends(get_current_user)
    ) -> dict[str, Any]:
        stored = _load_proposal_for_user(user["id"], proposal_id)
        if stored is None:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        ctx = GivingProposalContext(user_id=user["id"], db=db)
        try:
            res = proposal_registry.undo_applied(stored, context=ctx)
        except ProposalUndoExpiredError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        updated = res["proposal"]
        _remember_proposal(user["id"], updated)
        return {
            "ok": True,
            "proposal": updated,
            "summary": res.get("summary", ""),
            "refresh_hints": list(res.get("refresh_hints") or []),
            "data": dict(res.get("data") or {}),
        }

    @app.post("/api/advisor/threads/{thread_id}/messages")
    async def api_send_advisor_message(
        thread_id: str,
        body: AdvisorMessageRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> StreamingResponse:
        uid = user["id"]
        thread = db.get_advisor_thread(uid, thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail="Advisor thread not found.")
        user_msg = body.message.strip()
        if not user_msg:
            raise HTTPException(status_code=400, detail="Message cannot be empty.")

        # Enforce monthly token/USD limits for non-admin API-key users (or global app caps)
        auth_mode = runner.auth_mode_for_role(user["role"])
        _check_usage_limits(user, auth_mode=auth_mode)

        # Auto-title new thread from first user prompt
        if not thread.get("messages"):
            auto_title = " ".join(user_msg.split())[:68]
            db.update_advisor_thread(uid, thread_id, title=auto_title)
        db.add_advisor_message(thread_id, role="user", content=user_msg)

        ov, p_ctx = _build_user_overview(
            user,
            timeframe=body.timeframe,
            year=body.year,
            channel=body.channel,
            custom_from=body.custom_from,
            custom_to=body.custom_to,
        )
        causes = db.list_causes(uid)
        user_settings = db.get_user_settings(uid)
        ws_dir = cfg.user_workspace_dir(uid)
        export_advisor_workspace(
            workspace_dir=ws_dir,
            overview=ov,
            grants=db.list_grants(uid),
            contributions=db.list_contributions(uid),
            orgs=ov["organizations"],
            causes=causes,
            slates=db.list_slates(uid),
            settings=user_settings,
            org_docs=db.list_org_documents_for_user(uid),
            portfolio_context=p_ctx,
        )

        # ToolboxAgentRunner automatically injects data/custom_prompt.md & toolbox-feedback
        prompt = build_advisor_prompt(
            user_message=user_msg,
            overview=ov,
            causes=causes,
            settings=user_settings,
            portfolio_context=p_ctx,
            client_context=body.client_context,
        )
        model, effort = cfg.effective_models_for_role(user["role"])
        turn_id = uuid.uuid4().hex[:10]
        active_tab = str((body.client_context or {}).get("active_tab") or "")
        bridges_manifest = bridge_hub.manifest_summary({"portfolio": p_ctx} if p_ctx else None)

        prior_msgs = list(thread.get("messages") or [])

        def _build_recovery_prompt() -> str:
            transcript = format_recovery_transcript(prior_msgs)
            return f"{transcript}\n\n{prompt}" if transcript else prompt

        async def _stream() -> AsyncIterator[str]:
            try:
                stream_kwargs: dict[str, Any] = {
                    "prompt": prompt,
                    "scope_id": uid,
                    "turn_id": turn_id,
                    "user_id": uid,
                    "user_role": user["role"],
                    "workspace_dir": ws_dir,
                    "conversation_id": thread.get("conversation_id") or "",
                    "model": model,
                    "effort": effort,
                    "active_tab": active_tab,
                    "bridges_status": bridges_manifest,
                }
                if isinstance(runner, ToolboxAgentRunner):
                    stream_kwargs["fallback_prompt"] = _build_recovery_prompt
                async for ev in runner.stream_turn(**stream_kwargs):
                    if ev.get("type") == "done":
                        raw_props = list(ev.get("proposals") or [])
                        valid_props: list[dict[str, Any]] = []
                        for p in raw_props:
                            action = str(p.get("action") or "").strip()
                            if proposal_registry.has(action):
                                item = dict(p)
                                item["proposal_type"] = action
                                valid_props.append(item)
                        cleaned_md = str(ev.get("clean_text") or "")
                        usage = ev.get("usage") or {}
                        resolved_m = str(ev.get("model") or model)
                        cost = _estimate_cost_usd(usage, resolved_m)
                        if ev.get("conversation_id"):
                            db.update_advisor_thread(uid, thread_id, conversation_id=str(ev["conversation_id"]))
                        saved_msg = db.add_advisor_message(
                            thread_id,
                            role="assistant",
                            content=cleaned_md,
                            model=resolved_m,
                            effort=effort,
                            tool_steps=list(ev.get("steps") or []),
                            proposals=valid_props,
                            input_tokens=int(usage.get("input_tokens") or 0),
                            output_tokens=int(usage.get("output_tokens") or 0),
                            cached_tokens=int(usage.get("cached_tokens") or 0),
                            cost_usd=cost,
                        )
                        db.record_usage(
                            uid,
                            model=resolved_m,
                            auth_mode=str(ev.get("auth_mode") or auth_mode),
                            input_tokens=int(usage.get("input_tokens") or 0),
                            output_tokens=int(usage.get("output_tokens") or 0),
                            cached_tokens=int(usage.get("cached_tokens") or 0),
                            cost_usd=cost,
                        )
                        yield format_sse_event({**ev, "proposals": saved_msg["proposals"], "message": saved_msg})
                    else:
                        yield format_sse_event(ev)
            except asyncio.CancelledError:
                await runner.cancel(uid)
                raise
            except Exception as exc:
                yield format_sse_event({"type": "error", "error": str(exc), "message": str(exc)})

        return StreamingResponse(
            _stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app
