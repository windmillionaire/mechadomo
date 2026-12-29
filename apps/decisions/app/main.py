from __future__ import annotations

import json
import logging
import re
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.agent_runner import DecisionsAgentRunner
from app.analytics import (
    build_calibration_summary,
    compute_pairwise_weights,
    evaluate_decision,
    render_decision_markdown,
)
from app.auth import AuthError, TokenSigner, verify_google_credential
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import (
    DEFAULT_MODE,
    VALID_MODES,
    VALID_PARKED_KINDS,
    VALID_REVERSIBILITY,
    DecisionsDB,
    max_step_for_mode,
    new_id,
    utc_now_iso,
)
from app.guided import (
    GUIDED_STEPS,
    GuidedAdvisor,
    ai_context_bundle,
    apply_check_answer,
    check_key,
    detect_intransitive_cycles,
    find_decisive_calls,
    find_priority_tensions,
    infer_full_comparisons,
    step_fingerprint,
)
from app.priorities_gen import GeminiPriorityGenerator
from app.prompts import StreamingProposalSanitizer, build_advisor_prompt, extract_proposals_from_response
from app.proposals import DecisionsProposalContext, build_proposal_registry
from app.templates_catalog import DECISION_TEMPLATES, TEMPLATES_BY_KEY
from app.tz import resolve_request_tz, today_iso_in_tz, validate_tz
from toolbox_core.agent_runner import (
    ToolboxAgentRunner,
    format_recovery_transcript,
    format_sse_event,
)
from toolbox_core.auth import healthz_response, install_origin_csrf_middleware, is_dev_bypass_allowed
from toolbox_core.bootstrap import build_bootstrap_payload, register_bootstrap_routes
from toolbox_core.config import touch_activity
from toolbox_core.gemini_extract import register_extract_endpoint
from toolbox_core.overrides import load_custom_prompt
from toolbox_core.proposals import ProposalError, ProposalUndoExpiredError, normalize_proposal
from toolbox_core.ui import (
    manifest_response,
    mount_app_static,
    mount_toolbox_ui,
    sw_response,
    toolbox_ui_head_tags,
)

logger = logging.getLogger("decisions.main")

STATIC_DIR = Path(__file__).resolve().parent / "static"
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

DECISION_EXTRACT_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "title": {"type": "STRING"},
        "mode": {"type": "STRING"},
        "reversibility": {"type": "STRING"},
        "core_question": {"type": "STRING"},
        "deadline": {"type": "STRING"},
        "good_enough_bar": {"type": "STRING"},
        "brain_dump": {"type": "STRING"},
        "options": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "title": {"type": "STRING"},
                    "summary": {"type": "STRING"},
                },
                "required": ["title"],
            },
        },
        "criteria": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "name": {"type": "STRING"},
                    "weight": {"type": "INTEGER"},
                    "is_dealbreaker": {"type": "BOOLEAN"},
                },
                "required": ["name"],
            },
        },
        "parked": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "kind": {"type": "STRING"},
                    "text": {"type": "STRING"},
                },
                "required": ["text"],
            },
        },
    },
    "required": ["title"],
}

DECISION_EXTRACT_SYSTEM_PROMPT = (
    "You extract a calm, structured decision draft from pasted notes, emails, job offers, quotes, "
    "screenshots, or PDFs. Return concise JSON matching the schema.\n"
    "- title: crisp question or decision title (<= 120 chars).\n"
    "- mode: 'guided' (default), 'quick' (simple reversible choice), or 'deep' (high-stakes irreversible choice).\n"
    "- reversibility: 'two_way' (easy to undo), 'costly' (costly to undo), or 'one_way' (hard to undo).\n"
    "- core_question: single clarifying question.\n"
    "- deadline: short deadline text if mentioned, else empty string.\n"
    "- good_enough_bar: concise criterion for a good-enough outcome if inferable.\n"
    "- brain_dump: concise, factual summary of context/numbers/constraints from the source.\n"
    "- options: 2-5 concrete options mentioned or clearly implied.\n"
    "- criteria: 2-5 single-pole positive priorities (higher=better, never 'X vs Y'), weight 1-5.\n"
    "- parked: worries, open unknowns, or constraints mentioned (kind: 'worry', 'unknown', or 'constraint')."
)


def _postprocess_extracted_decision(raw: dict[str, Any]) -> dict[str, Any]:
    title = " ".join(str(raw.get("title") or "").split())[:160] or "Untitled decision"
    raw_mode = str(raw.get("mode") or DEFAULT_MODE).strip().lower()
    mode = raw_mode if raw_mode in VALID_MODES else DEFAULT_MODE
    raw_rev = str(raw.get("reversibility") or "two_way").strip().lower()
    reversibility = raw_rev if raw_rev in VALID_REVERSIBILITY else "two_way"

    options: list[dict[str, str]] = []
    for item in raw.get("options") or []:
        if isinstance(item, str) and item.strip():
            options.append({"title": item.strip()[:200], "summary": ""})
        elif isinstance(item, dict) and str(item.get("title") or "").strip():
            options.append(
                {
                    "title": str(item["title"]).strip()[:200],
                    "summary": str(item.get("summary") or "").strip()[:300],
                }
            )

    criteria: list[dict[str, Any]] = []
    for item in raw.get("criteria") or []:
        if isinstance(item, str) and item.strip():
            criteria.append({"name": item.strip()[:120], "weight": 3, "is_dealbreaker": False})
        elif isinstance(item, dict) and str(item.get("name") or "").strip():
            try:
                w = max(1, min(5, int(item.get("weight") or 3)))
            except (TypeError, ValueError):
                w = 3
            criteria.append(
                {
                    "name": str(item["name"]).strip()[:120],
                    "weight": w,
                    "is_dealbreaker": bool(item.get("is_dealbreaker")),
                }
            )

    parked: list[dict[str, str]] = []
    for item in raw.get("parked") or []:
        if isinstance(item, str) and item.strip():
            parked.append({"kind": "worry", "text": item.strip()[:300]})
        elif isinstance(item, dict) and str(item.get("text") or "").strip():
            k = str(item.get("kind") or "worry").strip().lower()
            parked.append(
                {
                    "kind": k if k in VALID_PARKED_KINDS else "worry",
                    "text": str(item["text"]).strip()[:300],
                }
            )

    return {
        "title": title,
        "mode": mode,
        "reversibility": reversibility,
        "core_question": str(raw.get("core_question") or "").strip()[:400],
        "deadline": str(raw.get("deadline") or "").strip()[:80],
        "good_enough_bar": str(raw.get("good_enough_bar") or "").strip()[:400],
        "brain_dump": str(raw.get("brain_dump") or "").strip()[:6000],
        "options": options[:6],
        "criteria": criteria[:6],
        "parked": parked[:6],
    }


class GoogleAuthRequest(BaseModel):
    credential: str = Field(min_length=10)


class ProfilePatchRequest(BaseModel):
    timezone: str | None = None
    default_mode: str | None = None
    notes: str | None = None


class DecisionCreateRequest(BaseModel):
    title: str = ""
    mode: str = ""
    template_key: str = ""
    brain_dump: str = ""
    core_question: str = ""
    reversibility: str = "two_way"
    deadline: str = ""
    good_enough_bar: str = ""
    out_of_scope: str = ""
    options: list[dict[str, Any]] = Field(default_factory=list)
    criteria: list[dict[str, Any]] = Field(default_factory=list)
    parked: list[dict[str, Any]] = Field(default_factory=list)


class DecisionPatchRequest(BaseModel):
    title: str | None = None
    mode: str | None = None
    status: str | None = None
    current_step: int | None = None
    brain_dump: str | None = None
    core_question: str | None = None
    reversibility: str | None = None
    deadline: str | None = None
    good_enough_bar: str | None = None
    out_of_scope: str | None = None
    stress_test: dict[str, Any] | None = None
    chosen_option_id: str | None = None
    decision_reason: str | None = None
    first_step: str | None = None
    first_step_done: bool | None = None
    pivot_trigger: str | None = None
    confidence: int | None = None
    revisit_date: str | None = None


class OptionCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=2000)
    summary: str = ""
    pros: list[str] = Field(default_factory=list)
    cons: list[str] = Field(default_factory=list)


class OptionPatchRequest(BaseModel):
    title: str | None = None
    summary: str | None = None
    pros: list[str] | None = None
    cons: list[str] | None = None
    status: str | None = None
    gut_reaction: str | None = None
    gut_note: str | None = None


class CriterionCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=400)
    description: str = ""
    weight: int = 3
    is_dealbreaker: bool = False


class CriterionPatchRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    weight: int | None = None
    is_dealbreaker: bool | None = None
    clear_scores: bool = False


class PairwiseWeightsRequest(BaseModel):
    comparisons: list[dict[str, str]] = Field(default_factory=list)


class GeneratePrioritiesRequest(BaseModel):
    count: int = Field(default=5, ge=2, le=6)


class GenerateOptionsRequest(BaseModel):
    count: int = Field(default=4, ge=2, le=5)


class GenerateScoresRequest(BaseModel):
    only_missing: bool = False


class GenerateCommitDraftRequest(BaseModel):
    chosen_option_id: str = ""


class GuideRequest(BaseModel):
    step: str = Field(min_length=1, max_length=20)
    refresh: bool = False


class GuidedFrameRequest(BaseModel):
    answers: dict[str, str] = Field(default_factory=dict)


class GuidedRankRequest(BaseModel):
    answers: list[dict[str, str]] = Field(default_factory=list)


class GuidedCheckRequest(BaseModel):
    option_a: str = Field(min_length=1)
    option_b: str = Field(min_length=1)
    criterion_id: str = Field(min_length=1)
    answer: str = Field(pattern="^(a|b|same)$")


class ScoreUpsertRequest(BaseModel):
    option_id: str = Field(min_length=1)
    criterion_id: str = Field(min_length=1)
    score: int = 3
    dealbreaker_failed: bool = False
    note: str = ""


class ParkedCreateRequest(BaseModel):
    text: str = Field(min_length=1, max_length=400)
    kind: str = "worry"


class ParkedPatchRequest(BaseModel):
    resolved: bool | None = None
    text: str | None = None
    kind: str | None = None


class CommitDecisionRequest(BaseModel):
    chosen_option_id: str = ""
    decision_reason: str = ""
    first_step: str = ""
    pivot_trigger: str = ""
    confidence: int | None = None
    revisit_date: str = ""


class OutcomeCreateRequest(BaseModel):
    outcome_rating: str = Field(min_length=1)
    worry_happened: str = Field(min_length=1)
    takeaway: str = ""


class AdvisorThreadCreateRequest(BaseModel):
    title: str = "AI Adviser"
    decision_id: str = ""


class AdvisorChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    decision_id: str = ""
    today: str = ""
    model: str = "auto"
    active_tab: str = ""


class BatchApplyProposalsRequest(BaseModel):
    proposal_ids: list[str] = Field(default_factory=list)


class DismissProposalsRequest(BaseModel):
    proposal_id: str = ""
    proposal_ids: list[str] = Field(default_factory=list)
    reason: str = ""


def _sse_event(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _validate_date(raw: str | None, fallback: str = "") -> str:
    val = (raw or "").strip()[:10]
    if val and DATE_RE.match(val):
        try:
            date.fromisoformat(val)
            return val
        except ValueError:
            pass
    return fallback


def _touch_activity(settings: Settings) -> None:
    touch_activity(settings.activity_touch_path, data_dir=settings.data_dir)


def _check_usage_limits(db: DecisionsDB, cfg: Settings, user: dict[str, Any], auth_mode: str) -> None:
    if auth_mode != "api_key":
        return
    limits = cfg.effective_limits()
    member_tok = int(limits.get("member_monthly_token_limit") or 0)
    member_usd = float(limits.get("member_monthly_usd_limit") or 0.0)
    app_tok = int(limits.get("app_monthly_token_limit") or 0)
    app_usd = float(limits.get("app_monthly_usd_limit") or 0.0)
    if member_tok > 0 or member_usd > 0:
        user_usage = db.monthly_usage(user["id"])
        if member_tok > 0 and user_usage["total_tokens"] >= member_tok:
            raise HTTPException(status_code=429, detail="Monthly AI Adviser token budget reached for your account.")
        if member_usd > 0 and user_usage["total_usd"] >= member_usd:
            raise HTTPException(status_code=429, detail="Monthly AI Adviser spend budget reached for your account.")
    if app_tok > 0 or app_usd > 0:
        app_usage = db.monthly_usage(None)
        if app_tok > 0 and app_usage["total_tokens"] >= app_tok:
            raise HTTPException(status_code=429, detail="Monthly AI Adviser token budget reached for this app.")
        if app_usd > 0 and app_usage["total_usd"] >= app_usd:
            raise HTTPException(status_code=429, detail="Monthly AI Adviser spend budget reached for this app.")


def _bundle_response(bundle: dict[str, Any]) -> dict[str, Any]:
    return {
        "decision": bundle,
        "analysis": evaluate_decision(bundle),
    }


def _export_user_workspace(
    db: DecisionsDB,
    cfg: Settings,
    user_id: str,
    today_str: str,
    active_decision_id: str = "",
) -> tuple[Path, dict[str, Any] | None, dict[str, Any] | None, dict[str, Any], list[dict[str, Any]]]:
    ws = cfg.user_workspace_dir(user_id)
    decisions = db.list_decisions(user_id)
    outcomes = db.list_all_outcomes(user_id)
    calibration = build_calibration_summary(decisions, outcomes, today_str)
    active_bundle = db.get_decision_bundle(user_id, active_decision_id) if active_decision_id else None
    active_analysis = evaluate_decision(active_bundle) if active_bundle else None

    snapshot = {
        "generated_at": utc_now_iso(),
        "today": today_str,
        "calibration": calibration,
        "active_decision": active_bundle,
        "active_analysis": active_analysis,
        "decisions": decisions[:50],
    }
    (ws / "decisions_snapshot.json").write_text(
        json.dumps(snapshot, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return ws, active_bundle, active_analysis, calibration, decisions


def create_decisions_app(
    settings: Settings | None = None,
    coach_runner: Any | None = None,
    priorities_generator: Any | None = None,
    guided_advisor: Any | None = None,
    proposal_undo_window_seconds: float = 10.0,
) -> FastAPI:
    cfg = settings or load_settings()
    db = DecisionsDB(cfg.db_path)
    signer = TokenSigner(cfg.app_secret_key)
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    coach = coach_runner or DecisionsAgentRunner(cfg, proposal_registry=proposal_registry)
    prio_gen = priorities_generator or GeminiPriorityGenerator(cfg)
    guide = guided_advisor or GuidedAdvisor(cfg)

    app = FastAPI(title="Decisions", docs_url=None, redoc_url=None)
    mount_toolbox_ui(app)
    static_url = mount_app_static(app, STATIC_DIR)
    install_origin_csrf_middleware(app, get_allowed_origins=(cfg.app_origin,))

    def _dev_bypass_enabled() -> bool:
        return is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies)

    def _user_tz(request: Request, user_id: str, profile: dict[str, Any] | None = None) -> str:
        prof = profile if profile is not None else db.get_profile(user_id)
        return resolve_request_tz(request, pinned_tz=prof.get("timezone", ""))

    def _set_session_cookie(response: Response, user: dict[str, Any]) -> None:
        token = signer.sign_session(user["id"], user["email"], user["role"])
        signer.set_session_cookie(response, token, secure=cfg.secure_cookies)

    def _optional_user(request: Request) -> dict[str, Any] | None:
        payload = signer.read_session_from_request(request)
        if not payload:
            return None
        user = db.get_user(str(payload.get("uid") or ""))
        if not user:
            return None
        role = cfg.role_for_email(user["email"])
        if not role:
            return None
        if role != user["role"]:
            user = db.upsert_user(user["email"], user["name"], user["picture"], role)
        return user

    def _current_user(request: Request) -> dict[str, Any]:
        user = _optional_user(request)
        if not user:
            raise HTTPException(status_code=401, detail="Sign in required.")
        _touch_activity(cfg)
        return user

    def _capabilities_for_user(user: dict[str, Any]) -> dict[str, Any]:
        return {
            "gemini_configured": bool(cfg.gemini_api_key),
            "guided_mode": True,
            "extract_supported": True,
            "admin_subscription_active": user.get("role") == "admin" and cfg.admin_auth_mode != "api_key",
        }

    def _suite_for_user(user: dict[str, Any]) -> dict[str, Any]:
        return get_suite_apps_for_user(
            user["email"],
            cfg.allowlist_file,
            cfg.wake_origin,
            "decisions",
            base_domain=cfg.base_domain,
            user_role=user["role"],
        )

    def _extra_bootstrap_for_user(user: dict[str, Any], request: Request | None = None) -> dict[str, Any]:
        profile = db.get_profile(user["id"])
        tz = (
            _user_tz(request, user["id"], profile)
            if request is not None
            else (profile.get("timezone") or "UTC")
        )
        return {
            "profile": {
                **profile,
                "effective_timezone": tz,
            },
            "today": today_iso_in_tz(tz),
            "google_client_id": cfg.google_oauth_client_id,
            "dev_bypass": _dev_bypass_enabled(),
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
        }

    def _build_authed_payload(request: Request, user: dict[str, Any]) -> dict[str, Any]:
        return build_bootstrap_payload(
            "decisions",
            user["email"],
            is_admin=(user["role"] == "admin"),
            user_name=user["name"],
            user_role=user["role"],
            user_extra={"id": user["id"], "picture": user.get("picture", "")},
            suite=_suite_for_user(user),
            capabilities=_capabilities_for_user(user),
            extra=_extra_bootstrap_for_user(user, request),
        )

    # ── Shared Strict-401 Bootstrap & Session Boundaries ─────────────────────

    register_bootstrap_routes(
        app,
        app_key="decisions",
        get_current_user=_current_user,
        capabilities=_capabilities_for_user,
        extra_builder=_extra_bootstrap_for_user,
        suite_builder=_suite_for_user,
        also_auth_me=True,
        allowlist_file=cfg.allowlist_file,
        wake_origin=cfg.wake_origin,
        base_domain=cfg.base_domain,
    )

    # ── Shared 🤖 Autofill | Manual Decision Extraction Endpoint ───────────────

    def _current_user_for_extract(request: Request) -> dict[str, Any]:
        user = _current_user(request)
        _check_usage_limits(db, cfg, user, "api_key")
        return user

    register_extract_endpoint(
        app,
        "/api/decisions/extract",
        schema=DECISION_EXTRACT_SCHEMA,
        system_prompt=DECISION_EXTRACT_SYSTEM_PROMPT,
        get_current_user=_current_user_for_extract,
        postprocess=_postprocess_extracted_decision,
        api_key_getter=lambda: cfg.gemini_api_key,
    )

    # ── Health & Static Shell ────────────────────────────────────────────────

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        return healthz_response("decisions", wake_origin=cfg.wake_origin)

    @app.get("/")
    def index() -> HTMLResponse:
        head_tags = toolbox_ui_head_tags("decisions", include_advisor=True, include_importmap=True)
        raw_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        rendered = raw_html.replace("<!-- TOOLBOX_UI_HEAD -->", head_tags)
        rendered = rendered.replace('href="/static/styles.css"', f'href="{static_url("styles.css")}"')
        rendered = rendered.replace('src="/static/app.js"', f'src="{static_url("app.js")}"')
        rendered = rendered.replace('href="/static/icon.svg"', f'href="{static_url("icon.svg")}"')
        rendered = rendered.replace('src="/static/icon.svg"', f'src="{static_url("icon.svg")}"')
        return HTMLResponse(
            content=rendered,
            headers={"Cache-Control": "no-store"},
        )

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
            "decisions",
            app_static_dir=STATIC_DIR,
            extra_precache=[
                "/",
                "/manifest.json",
                static_url("icon.svg"),
                static_url("styles.css"),
                static_url("app.js"),
            ],
            extra_routes_js='self.__TOOLBOX_SW__.cacheableApiPaths = ["/api/decisions", "/api/templates", "/api/calibration"];',
        )

    # ── Auth ─────────────────────────────────────────────────────────────────

    @app.get("/api/public-config")
    def public_config() -> dict[str, Any]:
        return {
            "app_key": "decisions",
            "app_name": "Decisions",
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "google_client_id": cfg.google_oauth_client_id,
            "dev_bypass_active": _dev_bypass_enabled(),
            "dev_bypass": _dev_bypass_enabled(),
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
        }

    @app.post("/api/auth/google")
    def auth_google(request: Request, req: GoogleAuthRequest) -> JSONResponse:
        try:
            info = verify_google_credential(req.credential, cfg)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        user = db.upsert_user(info["email"], info["name"], info["picture"], info["role"])
        _touch_activity(cfg)
        resp = JSONResponse(_build_authed_payload(request, user))
        _set_session_cookie(resp, user)
        return resp

    @app.post("/api/auth/dev")
    @app.post("/api/auth/dev-login")
    def auth_dev(request: Request) -> JSONResponse:
        if not _dev_bypass_enabled():
            raise HTTPException(status_code=403, detail="Local dev sign-in is disabled.")
        email = cfg.dev_bypass_email
        role = cfg.role_for_email(email) or "admin"
        user = db.upsert_user(email, "Local Dev", "", role)
        _touch_activity(cfg)
        resp = JSONResponse(_build_authed_payload(request, user))
        _set_session_cookie(resp, user)
        return resp

    @app.post("/api/auth/logout")
    def auth_logout() -> JSONResponse:
        resp = JSONResponse({"ok": True})
        signer.clear_session_cookie(resp, secure=cfg.secure_cookies)
        return resp

    # ── Profile & Templates ──────────────────────────────────────────────────

    @app.patch("/api/profile")
    def patch_profile(
        request: Request,
        req: ProfilePatchRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        tz_clean: str | None = None
        if req.timezone is not None:
            raw_tz = req.timezone.strip()
            if raw_tz and not validate_tz(raw_tz):
                raise HTTPException(status_code=400, detail="Invalid IANA timezone name.")
            tz_clean = raw_tz
        updated = db.update_profile(
            user["id"],
            timezone=tz_clean,
            default_mode=req.default_mode,
            notes=req.notes,
        )
        effective_tz = _user_tz(request, user["id"], updated)
        return {"profile": {**updated, "effective_timezone": effective_tz}}

    @app.get("/api/templates")
    def list_templates(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        _ = user
        return {"templates": DECISION_TEMPLATES}

    # ── Decisions CRUD & Guided Workflow ─────────────────────────────────────

    @app.get("/api/decisions")
    def list_decisions(
        request: Request,
        status: str = Query(default=""),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        tz = _user_tz(request, uid)
        today_str = today_iso_in_tz(tz)
        all_items = db.list_decisions(uid)
        outcomes = db.list_all_outcomes(uid)
        calibration = build_calibration_summary(all_items, outcomes, today_str)
        filtered = db.list_decisions(uid, status=status) if status else all_items
        return {
            "decisions": filtered,
            "calibration": calibration,
        }

    @app.post("/api/decisions")
    def create_decision(
        req: DecisionCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        tpl = TEMPLATES_BY_KEY.get((req.template_key or "").strip())
        mode = req.mode
        reversibility = req.reversibility
        good_enough = req.good_enough_bar
        options = list(req.options)
        criteria = list(req.criteria)

        if tpl:
            if not req.mode:
                mode = tpl["mode"]
            if not req.reversibility:
                reversibility = tpl["reversibility"]
            if not good_enough:
                good_enough = tpl.get("good_enough_bar", "")
            if not options:
                options = [dict(o) for o in tpl.get("options", [])]
            if not criteria:
                criteria = [dict(c) for c in tpl.get("criteria", [])]

        bundle = db.create_decision(
            uid,
            title=req.title,
            mode=mode or DEFAULT_MODE,
            template_key=req.template_key,
            brain_dump=req.brain_dump,
            core_question=req.core_question,
            reversibility=reversibility,
            deadline=req.deadline,
            good_enough_bar=good_enough,
            out_of_scope=req.out_of_scope,
            options=options,
            criteria=criteria,
            parked=req.parked,
        )
        return _bundle_response(bundle)

    @app.get("/api/decisions/{decision_id}")
    def get_decision(
        decision_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        bundle = db.get_decision_bundle(user["id"], decision_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Decision not found.")
        return _bundle_response(bundle)

    @app.patch("/api/decisions/{decision_id}")
    def patch_decision(
        decision_id: str,
        req: DecisionPatchRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        payload = req.model_dump(exclude_unset=True)
        if "revisit_date" in payload and payload["revisit_date"]:
            valid_d = _validate_date(payload["revisit_date"])
            if not valid_d:
                raise HTTPException(status_code=400, detail="Revisit date must be YYYY-MM-DD.")
            payload["revisit_date"] = valid_d
        bundle = db.update_decision(user["id"], decision_id, payload)
        if not bundle:
            raise HTTPException(status_code=404, detail="Decision not found.")
        return _bundle_response(bundle)

    @app.post("/api/decisions/{decision_id}/promote")
    def promote_decision(
        decision_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        bundle = db.promote_to_deep(user["id"], decision_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Decision not found.")
        return _bundle_response(bundle)

    @app.post("/api/decisions/{decision_id}/commit")
    def commit_decision(
        decision_id: str,
        req: CommitDecisionRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        existing = db.get_decision_bundle(uid, decision_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Decision not found.")

        chosen_id = req.chosen_option_id.strip()
        if chosen_id:
            valid_ids = {o["id"] for o in existing["options"]}
            if chosen_id not in valid_ids:
                raise HTTPException(status_code=400, detail="Chosen option does not belong to this decision.")

        revisit = _validate_date(req.revisit_date) if req.revisit_date.strip() else ""
        if req.revisit_date.strip() and not revisit:
            raise HTTPException(status_code=400, detail="Revisit date must be YYYY-MM-DD.")

        final_step = max_step_for_mode(existing["mode"])
        bundle = db.update_decision(
            uid,
            decision_id,
            {
                "status": "decided",
                "current_step": final_step,
                "chosen_option_id": chosen_id,
                "decision_reason": req.decision_reason,
                "first_step": req.first_step,
                "pivot_trigger": req.pivot_trigger,
                "confidence": req.confidence,
                "revisit_date": revisit,
            },
        )
        assert bundle is not None
        return _bundle_response(bundle)

    @app.post("/api/decisions/{decision_id}/reopen")
    def reopen_decision(
        decision_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        bundle = db.update_decision(user["id"], decision_id, {"status": "active"})
        if not bundle:
            raise HTTPException(status_code=404, detail="Decision not found.")
        return _bundle_response(bundle)

    @app.delete("/api/decisions/{decision_id}")
    def delete_decision(
        decision_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, bool]:
        if not db.delete_decision(user["id"], decision_id):
            raise HTTPException(status_code=404, detail="Decision not found.")
        return {"ok": True}

    # ── Options ──────────────────────────────────────────────────────────────

    @app.post("/api/decisions/{decision_id}/options")
    def create_option(
        decision_id: str,
        req: OptionCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        try:
            opt = db.add_option(uid, decision_id, title=req.title, summary=req.summary, pros=req.pros, cons=req.cons)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not opt:
            raise HTTPException(status_code=404, detail="Decision not found.")
        bundle = db.get_decision_bundle(uid, decision_id)
        assert bundle is not None
        return {"option": opt, **_bundle_response(bundle)}

    @app.post("/api/decisions/{decision_id}/options/generate")
    def generate_options(
        decision_id: str,
        req: GenerateOptionsRequest | None = None,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        _check_usage_limits(db, cfg, user, "api_key")
        bundle = db.get_decision_bundle(uid, decision_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Decision not found.")
        count = req.count if req is not None else 4
        items, source, usage = prio_gen.generate_options(ai_context_bundle(bundle), count=count)
        created: list[dict[str, Any]] = []
        for item in items:
            opt = db.add_option(uid, decision_id, title=item["title"], summary=item.get("summary", ""))
            if opt:
                created.append(opt)
        if usage:
            db.record_usage(
                uid,
                workflow="generate_options",
                model=getattr(prio_gen, "usage_model", "gemini-4-neon-high"),
                auth_mode="api_key",
                usage=usage,
            )
        updated = db.get_decision_bundle(uid, decision_id)
        assert updated is not None
        return {"generated": created, "source": source, **_bundle_response(updated)}

    @app.patch("/api/decisions/{decision_id}/options/{option_id}")
    def patch_option(
        decision_id: str,
        option_id: str,
        req: OptionPatchRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        opt = db.update_option(uid, decision_id, option_id, req.model_dump(exclude_unset=True))
        if not opt:
            raise HTTPException(status_code=404, detail="Option not found.")
        bundle = db.get_decision_bundle(uid, decision_id)
        assert bundle is not None
        return {"option": opt, **_bundle_response(bundle)}

    @app.delete("/api/decisions/{decision_id}/options/{option_id}")
    def delete_option(
        decision_id: str,
        option_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        if not db.delete_option(uid, decision_id, option_id):
            raise HTTPException(status_code=404, detail="Option not found.")
        bundle = db.get_decision_bundle(uid, decision_id)
        assert bundle is not None
        return {"ok": True, **_bundle_response(bundle)}

    # ── Criteria & Pairwise Priority Helper ──────────────────────────────────

    @app.post("/api/decisions/{decision_id}/criteria")
    def create_criterion(
        decision_id: str,
        req: CriterionCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        try:
            crit = db.add_criterion(
                uid,
                decision_id,
                name=req.name,
                description=req.description,
                weight=req.weight,
                is_dealbreaker=req.is_dealbreaker,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not crit:
            raise HTTPException(status_code=404, detail="Decision not found.")
        bundle = db.get_decision_bundle(uid, decision_id)
        assert bundle is not None
        return {"criterion": crit, **_bundle_response(bundle)}

    @app.patch("/api/decisions/{decision_id}/criteria/{criterion_id}")
    def patch_criterion(
        decision_id: str,
        criterion_id: str,
        req: CriterionPatchRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        updates = req.model_dump(exclude_unset=True)
        clear_scores = bool(updates.pop("clear_scores", False))
        crit = db.update_criterion(uid, decision_id, criterion_id, updates)
        if not crit:
            raise HTTPException(status_code=404, detail="Criterion not found.")
        if clear_scores:
            db.clear_scores_for_criterion(uid, decision_id, criterion_id)
        bundle = db.get_decision_bundle(uid, decision_id)
        assert bundle is not None
        return {"criterion": crit, **_bundle_response(bundle)}

    @app.post("/api/decisions/{decision_id}/criteria/{criterion_id}/clarify")
    def clarify_criterion(
        decision_id: str,
        criterion_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        _check_usage_limits(db, cfg, user, "api_key")
        bundle = db.get_decision_bundle(uid, decision_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Decision not found.")
        crit = next((c for c in (bundle.get("criteria") or []) if c["id"] == criterion_id), None)
        if not crit:
            raise HTTPException(status_code=404, detail="Criterion not found.")
        data, source, usage = guide.clarify_criterion(ai_context_bundle(bundle), crit)
        _record_guide_usage(uid, "clarify_criterion", usage, guide)
        return {"criterion_id": criterion_id, "clarify": data, "source": source}

    @app.post("/api/decisions/{decision_id}/criteria/generate")
    def generate_criteria(
        decision_id: str,
        req: GeneratePrioritiesRequest | None = None,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        _check_usage_limits(db, cfg, user, "api_key")
        bundle = db.get_decision_bundle(uid, decision_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Decision not found.")
        count = req.count if req is not None else 5
        items, source, usage = prio_gen.generate(ai_context_bundle(bundle), count=count)
        created: list[dict[str, Any]] = []
        for item in items:
            crit = db.add_criterion(
                uid,
                decision_id,
                name=item["name"],
                description=item.get("description", ""),
                weight=int(item.get("weight") or 3),
                is_dealbreaker=bool(item.get("is_dealbreaker")),
            )
            if crit:
                created.append(crit)
        if usage:
            db.record_usage(
                uid,
                workflow="generate_priorities",
                model=getattr(prio_gen, "usage_model", "gemini-4-neon-high"),
                auth_mode="api_key",
                usage=usage,
            )
        updated = db.get_decision_bundle(uid, decision_id)
        assert updated is not None
        return {
            "generated": created,
            "source": source,
            **_bundle_response(updated),
        }

    @app.post("/api/decisions/{decision_id}/criteria/pairwise")
    def apply_pairwise_weights(
        decision_id: str,
        req: PairwiseWeightsRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        bundle = db.get_decision_bundle(uid, decision_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Decision not found.")
        crit_ids = [c["id"] for c in bundle["criteria"]]
        if len(crit_ids) < 2:
            raise HTTPException(status_code=400, detail="Add at least 2 criteria before running pairwise priorities.")
        computed = compute_pairwise_weights(crit_ids, req.comparisons)
        db.batch_update_criteria_weights(uid, decision_id, computed)
        updated = db.get_decision_bundle(uid, decision_id)
        assert updated is not None
        return {"weights": computed, **_bundle_response(updated)}

    @app.delete("/api/decisions/{decision_id}/criteria/{criterion_id}")
    def delete_criterion(
        decision_id: str,
        criterion_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        if not db.delete_criterion(uid, decision_id, criterion_id):
            raise HTTPException(status_code=404, detail="Criterion not found.")
        bundle = db.get_decision_bundle(uid, decision_id)
        assert bundle is not None
        return {"ok": True, **_bundle_response(bundle)}

    # ── Scores ───────────────────────────────────────────────────────────────

    @app.put("/api/decisions/{decision_id}/scores")
    def put_score(
        decision_id: str,
        req: ScoreUpsertRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        saved = db.upsert_score(
            uid,
            decision_id,
            option_id=req.option_id,
            criterion_id=req.criterion_id,
            score=req.score,
            dealbreaker_failed=req.dealbreaker_failed,
            note=req.note,
        )
        if not saved:
            raise HTTPException(status_code=404, detail="Option or criterion not found in this decision.")
        bundle = db.get_decision_bundle(uid, decision_id)
        assert bundle is not None
        return {"score": saved, **_bundle_response(bundle)}

    @app.post("/api/decisions/{decision_id}/scores/generate")
    def generate_scores(
        decision_id: str,
        req: GenerateScoresRequest | None = None,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        _check_usage_limits(db, cfg, user, "api_key")
        bundle = db.get_decision_bundle(uid, decision_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Decision not found.")
        only_missing = bool(req.only_missing) if req is not None else False
        items, source, usage = prio_gen.generate_scores(ai_context_bundle(bundle), only_missing=only_missing)
        applied = 0
        for item in items:
            saved = db.upsert_score(
                uid,
                decision_id,
                option_id=item["option_id"],
                criterion_id=item["criterion_id"],
                score=int(item.get("score") or 3),
                note=item.get("note", ""),
            )
            if saved:
                applied += 1
        if usage:
            db.record_usage(
                uid,
                workflow="generate_scores",
                model=getattr(prio_gen, "usage_model", "gemini-4-neon-high"),
                auth_mode="api_key",
                usage=usage,
            )
        updated = db.get_decision_bundle(uid, decision_id)
        assert updated is not None
        return {"applied": applied, "source": source, **_bundle_response(updated)}

    @app.post("/api/decisions/{decision_id}/commit/draft")
    def draft_commit(
        decision_id: str,
        req: GenerateCommitDraftRequest | None = None,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        _check_usage_limits(db, cfg, user, "api_key")
        bundle = db.get_decision_bundle(uid, decision_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Decision not found.")
        chosen_id = (req.chosen_option_id if req is not None else "") or bundle.get("chosen_option_id") or ""
        draft, source, usage = prio_gen.generate_commit_draft(ai_context_bundle(bundle), chosen_option_id=chosen_id)
        if usage:
            db.record_usage(
                uid,
                workflow="draft_commit",
                model=getattr(prio_gen, "usage_model", "gemini-4-neon-high"),
                auth_mode="api_key",
                usage=usage,
            )
        return {"draft": draft, "source": source}

    # ── Guided Mode (adviser-led steps) ──────────────────────────────────────

    def _record_guide_usage(uid: str, workflow: str, usage: dict[str, int], model_attr: Any) -> None:
        if usage:
            db.record_usage(
                uid,
                workflow=workflow,
                model=getattr(model_attr, "usage_model", "gemini-4-neon-high"),
                auth_mode="api_key",
                usage=usage,
            )

    def _ensure_scores(uid: str, decision_id: str, bundle: dict[str, Any]) -> dict[str, Any]:
        """Pre-fill any missing option × priority ratings so tensions can be found."""
        analysis = evaluate_decision(bundle)
        if analysis["active_option_count"] < 2 or analysis["criteria_count"] < 1:
            return bundle
        scores = bundle.get("scores") or []
        all_placeholder = bool(scores) and all(
            int(s.get("score") or 0) == 3 and str(s.get("note") or "") == "Starting neutral baseline" for s in scores
        )
        has_api_key = bool(cfg.gemini_api_key.strip())
        if analysis["unscored_pairs"] == 0 and not (all_placeholder and has_api_key):
            return bundle
        items, source, usage = prio_gen.generate_scores(
            ai_context_bundle(bundle),
            only_missing=(not all_placeholder),
        )
        if has_api_key and source == "fallback":
            # Never poison decision_scores with fake all-3 fallback ratings when live Gemini is configured
            raise HTTPException(
                status_code=503,
                detail="Could not rate your options right now. Click Try again in a moment.",
            )
        for item in items:
            db.upsert_score(
                uid,
                decision_id,
                option_id=item["option_id"],
                criterion_id=item["criterion_id"],
                score=int(item.get("score") or 3),
                note=item.get("note", ""),
            )
        _record_guide_usage(uid, "generate_scores", usage, prio_gen)
        refreshed = db.get_decision_bundle(uid, decision_id)
        if not refreshed:
            raise HTTPException(status_code=404, detail="Decision not found.")
        return refreshed

    @app.post("/api/decisions/{decision_id}/guide")
    def guide_step(
        decision_id: str,
        req: GuideRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        _check_usage_limits(db, cfg, user, "api_key")
        bundle = db.get_decision_bundle(uid, decision_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Decision not found.")
        step = req.step.strip().lower()
        if step not in GUIDED_STEPS:
            raise HTTPException(status_code=400, detail="Unknown guided step.")

        if step in ("rank", "check", "decide"):
            bundle = _ensure_scores(uid, decision_id, bundle)

        guided = dict(bundle.get("guided") or {})
        if step == "rank":
            # Snapshot starting weights once per priority so unasked pairs can fall back to them.
            db.ensure_guided_rank_base(
                uid,
                decision_id,
                {c["id"]: int(c.get("weight") or 3) for c in (bundle.get("criteria") or [])},
            )

        notes = dict(guided.get("notes") or {})
        fp = step_fingerprint(bundle, step)
        cached = notes.get(step) if isinstance(notes.get(step), dict) else None
        if cached and cached.get("fp") == fp and not req.refresh:
            data, source = cached.get("data") or {}, "cache"
        else:
            if step == "frame":
                data, source, usage = guide.frame(bundle)
            elif step == "options":
                if not bundle.get("options"):
                    drafted_opts, data, source, usage = guide.draft_options(bundle, count=5)
                    for item in drafted_opts:
                        db.add_option(uid, decision_id, title=item["title"], summary=item.get("summary", ""))
                    bundle = db.get_decision_bundle(uid, decision_id) or bundle
                    fp = step_fingerprint(bundle, step)
                else:
                    data, source, usage = guide.options(bundle)
            elif step == "priorities":
                if not bundle.get("criteria"):
                    drafted_crits, data, source, usage = guide.draft_priorities(bundle, count=5)
                    for item in drafted_crits:
                        db.add_criterion(
                            uid,
                            decision_id,
                            name=item["name"],
                            description=item.get("description", ""),
                            weight=int(item.get("weight") or 3),
                            is_dealbreaker=bool(item.get("is_dealbreaker")),
                        )
                    bundle = db.get_decision_bundle(uid, decision_id) or bundle
                    fp = step_fingerprint(bundle, step)
                else:
                    data, source, usage = guide.priorities(bundle)
            elif step == "rank":
                data, source, usage = guide.rank(bundle, find_priority_tensions(bundle))
            elif step == "check":
                data, source, usage = guide.check(bundle, find_decisive_calls(bundle))
            else:
                data, source, usage = guide.decide(bundle)
            db.set_guided_note(uid, decision_id, step, {"fp": fp, "data": data})
            _record_guide_usage(uid, f"guide_{step}", usage, guide)

        updated = db.get_decision_bundle(uid, decision_id)
        if not updated:
            raise HTTPException(status_code=404, detail="Decision not found.")
        return {"step": step, "guide": data, "source": source, **_bundle_response(updated)}

    @app.post("/api/decisions/{decision_id}/guided/frame")
    def guided_frame_answers(
        decision_id: str,
        req: GuidedFrameRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        bundle = db.get_decision_bundle(uid, decision_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Decision not found.")
        patch: dict[str, str] = {}
        for q, a in list(req.answers.items())[:12]:
            q_txt = " ".join(str(q or "").split())[:200]
            a_txt = " ".join(str(a or "").split())[:300]
            if q_txt:
                patch[q_txt] = a_txt
        db.merge_guided_dict(uid, decision_id, "frame_answers", patch, max_keys=24)
        updated = db.get_decision_bundle(uid, decision_id)
        assert updated is not None
        return _bundle_response(updated)

    @app.post("/api/decisions/{decision_id}/guided/rank")
    def guided_rank(
        decision_id: str,
        req: GuidedRankRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        bundle = db.get_decision_bundle(uid, decision_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Decision not found.")
        crit_ids = [c["id"] for c in bundle["criteria"]]
        if len(crit_ids) < 2:
            raise HTTPException(status_code=400, detail="Add at least 2 priorities before ranking.")
        guided = bundle.get("guided") or {}
        base = {cid: int(w) for cid, w in (guided.get("rank_base_weights") or {}).items()}
        for c in bundle["criteria"]:
            base.setdefault(c["id"], int(c.get("weight") or 3))
        merged: dict[str, dict[str, str]] = {}
        for ans in list(guided.get("rank_answers") or []) + list(req.answers):
            a, b = str(ans.get("a") or ""), str(ans.get("b") or "")
            if a in crit_ids and b in crit_ids and a != b:
                winner = str(ans.get("winner") or "tie")
                if winner not in (a, b):
                    winner = "tie"
                merged["|".join(sorted([a, b]))] = {"a": a, "b": b, "winner": winner}
        answers = list(merged.values())
        comparisons = infer_full_comparisons(crit_ids, answers, base)
        intransitive_cycles = detect_intransitive_cycles(crit_ids, answers)
        computed = compute_pairwise_weights(crit_ids, comparisons)
        # Guided floor: nothing the user kept on the list drops to "barely matters" (1/5).
        computed = {cid: max(2, w) for cid, w in computed.items()}
        db.batch_update_criteria_weights(uid, decision_id, computed)
        db.update_guided(uid, decision_id, {"rank_answers": answers})
        updated = db.get_decision_bundle(uid, decision_id)
        assert updated is not None
        return {
            "weights": computed,
            "intransitive_cycles": intransitive_cycles,
            "has_intransitive_cycle": bool(intransitive_cycles),
            **_bundle_response(updated),
        }

    @app.post("/api/decisions/{decision_id}/guided/check")
    def guided_check(
        decision_id: str,
        req: GuidedCheckRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        bundle = db.get_decision_bundle(uid, decision_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Decision not found.")
        score_rows = {(s["option_id"], s["criterion_id"]): s for s in bundle.get("scores") or []}
        row_a = score_rows.get((req.option_a, req.criterion_id))
        row_b = score_rows.get((req.option_b, req.criterion_id))
        if not row_a or not row_b or req.option_a == req.option_b:
            raise HTTPException(status_code=400, detail="Both options need a rating on this priority first.")
        new_a, new_b = apply_check_answer(int(row_a["score"]), int(row_b["score"]), req.answer)
        for oid, row, val in ((req.option_a, row_a, new_a), (req.option_b, row_b, new_b)):
            if val != int(row["score"]):
                db.upsert_score(
                    uid,
                    decision_id,
                    option_id=oid,
                    criterion_id=req.criterion_id,
                    score=val,
                    dealbreaker_failed=bool(row.get("dealbreaker_failed")),
                    note=str(row.get("note") or ""),
                )
        key = check_key(req.option_a, req.option_b, req.criterion_id)
        chosen = req.option_a if req.answer == "a" else req.option_b if req.answer == "b" else "same"
        db.record_guided_check(uid, decision_id, key, chosen, max_items=60)
        updated = db.get_decision_bundle(uid, decision_id)
        assert updated is not None
        return _bundle_response(updated)

    # ── Worries Jar / Parked Thoughts ────────────────────────────────────────

    @app.post("/api/decisions/{decision_id}/parked")
    def create_parked(
        decision_id: str,
        req: ParkedCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        try:
            item = db.add_parked(uid, decision_id, text=req.text, kind=req.kind)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not item:
            raise HTTPException(status_code=404, detail="Decision not found.")
        bundle = db.get_decision_bundle(uid, decision_id)
        assert bundle is not None
        return {"parked_item": item, **_bundle_response(bundle)}

    @app.patch("/api/decisions/{decision_id}/parked/{parked_id}")
    def patch_parked(
        decision_id: str,
        parked_id: str,
        req: ParkedPatchRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        item = db.update_parked(
            uid,
            decision_id,
            parked_id,
            resolved=req.resolved,
            text=req.text,
            kind=req.kind,
        )
        if not item:
            raise HTTPException(status_code=404, detail="Parked thought not found.")
        bundle = db.get_decision_bundle(uid, decision_id)
        assert bundle is not None
        return {"parked_item": item, **_bundle_response(bundle)}

    @app.delete("/api/decisions/{decision_id}/parked/{parked_id}")
    def delete_parked(
        decision_id: str,
        parked_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        if not db.delete_parked(uid, decision_id, parked_id):
            raise HTTPException(status_code=404, detail="Parked thought not found.")
        bundle = db.get_decision_bundle(uid, decision_id)
        assert bundle is not None
        return {"ok": True, **_bundle_response(bundle)}

    # ── Outcomes & Calibration ───────────────────────────────────────────────

    @app.post("/api/decisions/{decision_id}/outcomes")
    def create_outcome(
        request: Request,
        decision_id: str,
        req: OutcomeCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        try:
            outcome = db.add_outcome(
                uid,
                decision_id,
                outcome_rating=req.outcome_rating,
                worry_happened=req.worry_happened,
                takeaway=req.takeaway,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not outcome:
            raise HTTPException(status_code=404, detail="Decision not found.")
        tz = _user_tz(request, uid)
        today_str = today_iso_in_tz(tz)
        calibration = build_calibration_summary(db.list_decisions(uid), db.list_all_outcomes(uid), today_str)
        bundle = db.get_decision_bundle(uid, decision_id)
        assert bundle is not None
        return {"outcome": outcome, "calibration": calibration, **_bundle_response(bundle)}

    @app.get("/api/calibration")
    def get_calibration(
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        tz = _user_tz(request, uid)
        today_str = today_iso_in_tz(tz)
        return {
            "calibration": build_calibration_summary(
                db.list_decisions(uid),
                db.list_all_outcomes(uid),
                today_str,
            )
        }

    # ── Export ───────────────────────────────────────────────────────────────

    @app.get("/api/export")
    def export_data(
        request: Request,
        format: str = Query(default="json"),
        decision_id: str = Query(default=""),
        user: dict[str, Any] = Depends(_current_user),
    ) -> Response:
        uid = user["id"]
        tz = _user_tz(request, uid)
        today_local = today_iso_in_tz(tz)
        fmt = (format or "json").strip().lower()

        if decision_id:
            bundle = db.get_decision_bundle(uid, decision_id)
            if not bundle:
                raise HTTPException(status_code=404, detail="Decision not found.")
            analysis = evaluate_decision(bundle)
            if fmt == "md" or fmt == "markdown":
                md = render_decision_markdown(bundle, analysis)
                slug = re.sub(r"[^a-z0-9]+", "-", bundle["title"].lower()).strip("-")[:48] or "decision"
                return Response(
                    content=md.encode("utf-8"),
                    media_type="text/markdown; charset=utf-8",
                    headers={
                        "Content-Disposition": f'attachment; filename="{slug}-{today_local}.md"',
                        "Cache-Control": "no-store",
                        "X-Content-Type-Options": "nosniff",
                    },
                )
            return Response(
                content=json.dumps({"decision": bundle, "analysis": analysis}, indent=2, ensure_ascii=False).encode(
                    "utf-8"
                ),
                media_type="application/json; charset=utf-8",
                headers={
                    "Content-Disposition": f'attachment; filename="decision-{decision_id}-{today_local}.json"',
                    "Cache-Control": "no-store",
                    "X-Content-Type-Options": "nosniff",
                },
            )

        decisions_summary = db.list_decisions(uid)
        full_bundles = [
            b for d in decisions_summary if (b := db.get_decision_bundle(uid, d["id"])) is not None
        ]
        profile = db.get_profile(uid)
        payload = {
            "schema_version": 1,
            "app": "decisions",
            "exported_at": utc_now_iso(),
            "user": {"id": uid, "email": user["email"]},
            "data": {
                "profile": {**profile, "effective_timezone": tz},
                "decisions": full_bundles,
                "outcomes": db.list_all_outcomes(uid),
            },
        }
        return Response(
            content=json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8"),
            media_type="application/json; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="decisions-export-{today_local}.json"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    # ── AI Adviser ───────────────────────────────────────────────────────────

    @app.get("/api/advisor/threads")
    def list_advisor_threads(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {"threads": db.list_threads(user["id"])}

    @app.post("/api/advisor/threads")
    def create_advisor_thread(
        req: AdvisorThreadCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        return {"thread": db.create_thread(user["id"], req.title, decision_id=req.decision_id)}

    @app.get("/api/advisor/threads/{thread_id}")
    def get_advisor_thread(
        thread_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        th = db.get_thread(uid, thread_id)
        if not th:
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {
            "thread": th,
            "messages": db.list_messages(uid, thread_id),
            "proposals": db.list_proposals(uid, thread_id),
        }

    @app.delete("/api/advisor/threads/{thread_id}")
    def delete_advisor_thread(
        thread_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, bool]:
        if not db.delete_thread(user["id"], thread_id):
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {"ok": True}

    @app.post("/api/advisor/cancel")
    async def cancel_advisor(user: dict[str, Any] = Depends(_current_user)) -> dict[str, bool]:
        cancelled = await coach.cancel(user["id"])
        return {"ok": True, "cancelled": cancelled}

    @app.post("/api/advisor/threads/{thread_id}/cancel")
    async def cancel_advisor_thread(
        thread_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, bool]:
        th = db.get_thread(user["id"], thread_id)
        if not th:
            raise HTTPException(status_code=404, detail="Thread not found.")
        cancelled = await coach.cancel(thread_id)
        if not cancelled:
            cancelled = await coach.cancel(user["id"])
        return {"ok": True, "cancelled": cancelled}

    @app.post("/api/advisor/threads/{thread_id}/chat")
    async def chat_advisor(
        request: Request,
        thread_id: str,
        req: AdvisorChatRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> StreamingResponse:
        uid = user["id"]
        th = db.get_thread(uid, thread_id)
        if not th:
            raise HTTPException(status_code=404, detail="Thread not found.")
        auth_mode = coach.auth_mode_for_role(user["role"])
        _check_usage_limits(db, cfg, user, auth_mode)

        profile = db.get_profile(uid)
        tz = _user_tz(request, uid, profile)
        today_str = _validate_date(req.today, fallback=today_iso_in_tz(tz))
        target_dec_id = (req.decision_id or th.get("decision_id") or "").strip()

        prior_msgs = db.list_messages(uid, thread_id)
        is_followup = bool(th.get("conversation_id") and prior_msgs)
        if not prior_msgs:
            short_title = req.message.strip().splitlines()[0][:64]
            db.update_thread(uid, thread_id, title=short_title or "AI Adviser", decision_id=target_dec_id)
        elif target_dec_id and target_dec_id != th.get("decision_id"):
            db.update_thread(uid, thread_id, decision_id=target_dec_id)

        db.add_message(uid, thread_id, role="user", content=req.message.strip())
        ws, active_bundle, active_analysis, calibration, all_decisions = _export_user_workspace(
            db, cfg, uid, today_str, active_decision_id=target_dec_id
        )
        uses_shared_runner = hasattr(coach, "stream_turn")
        custom_prompt = "" if uses_shared_runner else load_custom_prompt(cfg.data_dir)
        prompt = build_advisor_prompt(
            user_message=req.message.strip(),
            active_decision=active_bundle,
            active_analysis=active_analysis,
            calibration=calibration,
            all_decisions=all_decisions,
            is_followup=is_followup,
            custom_prompt=custom_prompt,
        )
        model = cfg.resolve_auto_model(user["role"], "chat") if req.model in {"", "auto"} else req.model
        effort = cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort
        turn_id = new_id("trn")

        def _build_recovery_prompt() -> str:
            full_prompt = build_advisor_prompt(
                user_message=req.message.strip(),
                active_decision=active_bundle,
                active_analysis=active_analysis,
                calibration=calibration,
                all_decisions=all_decisions,
                is_followup=False,
                custom_prompt=custom_prompt,
            )
            transcript = format_recovery_transcript(prior_msgs)
            return f"{transcript}\n\n{full_prompt}" if transcript else full_prompt

        async def _stream():
            if uses_shared_runner:
                try:
                    stream_kwargs: dict[str, Any] = {
                        "user_id": uid,
                        "user_role": user["role"],
                        "scope_id": uid,
                        "workspace_dir": ws,
                        "prompt": prompt,
                        "conversation_id": str(th.get("conversation_id") or ""),
                        "model": model,
                        "effort": effort,
                        "active_tab": req.active_tab or "work",
                    }
                    if isinstance(coach, ToolboxAgentRunner):
                        stream_kwargs["fallback_prompt"] = _build_recovery_prompt
                    async for ev in coach.stream_turn(**stream_kwargs):
                        if ev.get("type") == "done":
                            clean_md = str(ev.get("clean_text") or "")
                            raw_proposals = list(ev.get("proposals") or [])
                            msg = db.add_message(
                                uid,
                                thread_id,
                                role="assistant",
                                content=clean_md,
                                steps=list(ev.get("steps") or []),
                                model=str(ev.get("model") or model),
                            )
                            db.update_thread(
                                uid,
                                thread_id,
                                conversation_id=str(ev.get("conversation_id") or ""),
                            )
                            saved_props = (
                                db.create_proposals(
                                    uid, thread_id, msg["id"], raw_proposals, decision_id=target_dec_id
                                )
                                if raw_proposals
                                else []
                            )
                            db.record_usage(
                                uid,
                                workflow="advisor_chat",
                                model=str(ev.get("model") or model),
                                auth_mode=str(ev.get("auth_mode") or auth_mode),
                                usage=ev.get("usage"),
                            )
                            yield format_sse_event(
                                {
                                    **ev,
                                    "message": msg,
                                    "proposals": saved_props,
                                }
                            )
                        else:
                            yield format_sse_event(ev)
                except Exception as exc:
                    yield format_sse_event({"type": "error", "error": str(exc), "message": str(exc)})
                return

            sanitizer = StreamingProposalSanitizer("decisions-proposal")
            async for ev in coach.run_turn(
                scope_key=uid,
                turn_id=turn_id,
                user_id=uid,
                user_role=user["role"],
                workspace_dir=ws,
                prompt=prompt,
                conversation_id=str(th.get("conversation_id") or ""),
                model=model,
                effort=effort,
                active_tab=req.active_tab,
            ):
                if ev["type"] == "delta":
                    safe_content, prop_ev = sanitizer.feed_snapshot(ev.get("content") or "")
                    yield _sse_event({"type": "delta", "content": safe_content})
                    if prop_ev:
                        yield _sse_event({"type": "proposal_building", **prop_ev})
                elif ev["type"] == "cancelled":
                    safe_partial, _ = sanitizer.feed_snapshot(ev.get("content") or "")
                    yield _sse_event(
                        {
                            "type": "cancelled",
                            "content": safe_partial.strip(),
                            "duration_seconds": ev.get("duration_seconds", 0),
                        }
                    )
                elif ev["type"] == "done":
                    clean_md, raw_proposals = extract_proposals_from_response(ev.get("content") or "")
                    msg = db.add_message(
                        uid,
                        thread_id,
                        role="assistant",
                        content=clean_md,
                        steps=ev.get("steps") or [],
                        model=str(ev.get("model") or model),
                    )
                    db.update_thread(uid, thread_id, conversation_id=str(ev.get("conversation_id") or ""))
                    saved_props = (
                        db.create_proposals(uid, thread_id, msg["id"], raw_proposals, decision_id=target_dec_id)
                        if raw_proposals
                        else []
                    )
                    db.record_usage(
                        uid,
                        workflow="advisor_chat",
                        model=str(ev.get("model") or model),
                        auth_mode=str(ev.get("auth_mode") or auth_mode),
                        usage=ev.get("usage"),
                    )
                    yield _sse_event(
                        {
                            "type": "done",
                            "message": msg,
                            "proposals": saved_props,
                            "model": str(ev.get("model") or model),
                            "duration_seconds": ev.get("duration_seconds", 0),
                        }
                    )
                else:
                    yield _sse_event(ev)

        return StreamingResponse(
            _stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def _proposal_to_envelope(prop: dict[str, Any]) -> dict[str, Any]:
        return normalize_proposal(
            {
                "id": prop["id"],
                "title": prop.get("title") or prop.get("action") or prop.get("action_type") or "Proposal",
                "action": prop.get("action") or prop.get("action_type") or "",
                "summary": prop.get("summary") or "",
                "payload": prop.get("payload") or {},
                "undo_payload": prop.get("undo_payload"),
                "status": prop.get("status") or "pending",
                "applied_at": prop.get("applied_at"),
                "meta": prop.get("meta") or {},
            }
        )

    def _raise_proposal_http_error(exc: ProposalError) -> None:
        cause = exc.__cause__
        if isinstance(cause, HTTPException):
            raise cause from exc
        if isinstance(cause, ProposalError):
            raise HTTPException(status_code=cause.status_code, detail=str(cause)) from exc
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.post("/api/advisor/proposals/{proposal_id}/apply")
    @db.transaction()
    def apply_proposal(
        proposal_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        prop = db.get_proposal(uid, proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        if prop["status"] == "applied":
            return {
                "ok": True,
                "proposal": prop,
                "result": prop.get("applied_result", {}),
                "summary": str((prop.get("meta") or {}).get("result_summary") or prop.get("summary") or ""),
                "undoable": bool((prop.get("meta") or {}).get("undoable")),
                "undo_window_seconds": float((prop.get("meta") or {}).get("undo_window_seconds") or 0.0),
                "refresh_hints": list((prop.get("meta") or {}).get("refresh_hints") or []),
            }

        ctx = DecisionsProposalContext(
            user_id=uid,
            db=db,
            default_decision_id=str(prop.get("decision_id") or ""),
        )
        try:
            res = proposal_registry.apply_one(_proposal_to_envelope(prop), context=ctx, raise_on_error=True)
        except ProposalError as exc:
            _raise_proposal_http_error(exc)

        applied_env = res["proposal"]
        result = dict(res.get("data") or {})
        marked = db.mark_proposal(
            uid,
            proposal_id,
            "applied",
            result,
            undo_payload=applied_env.get("undo_payload"),
            meta=applied_env.get("meta"),
            applied_at=str(applied_env.get("applied_at") or ""),
        )
        return {
            "ok": True,
            "proposal": marked,
            "result": result,
            "summary": res.get("summary", ""),
            "undoable": bool(res.get("undoable")),
            "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
            "refresh_hints": list(res.get("refresh_hints") or []),
        }

    @app.post("/api/advisor/proposals/batch-apply")
    @db.transaction()
    def batch_apply_proposals(
        req: BatchApplyProposalsRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        ids = list(dict.fromkeys(str(pid).strip() for pid in req.proposal_ids if str(pid).strip()))
        if not ids:
            raise HTTPException(status_code=400, detail="No proposal_ids provided to apply.")

        applied_out: list[dict[str, Any]] = []
        failed_out: list[dict[str, Any]] = []
        skipped_out: list[dict[str, Any]] = []
        latest_result: dict[str, Any] = {}
        refresh_hints: list[str] = []

        for pid in ids:
            prop = db.get_proposal(uid, pid)
            if not prop:
                failed_out.append({"id": pid, "error": "Proposal not found."})
                continue
            if prop["status"] != "pending":
                skipped_out.append(prop)
                continue
            ctx = DecisionsProposalContext(
                user_id=uid,
                db=db,
                default_decision_id=str(prop.get("decision_id") or ""),
            )
            res = proposal_registry.apply_one(_proposal_to_envelope(prop), context=ctx, raise_on_error=False)
            if res.get("ok"):
                env = res["proposal"]
                data = dict(res.get("data") or {})
                marked = db.mark_proposal(
                    uid,
                    pid,
                    "applied",
                    data,
                    undo_payload=env.get("undo_payload"),
                    meta=env.get("meta"),
                    applied_at=str(env.get("applied_at") or ""),
                )
                if marked:
                    applied_out.append(marked)
                if data.get("decision"):
                    latest_result = data
                for h in res.get("refresh_hints") or []:
                    if h not in refresh_hints:
                        refresh_hints.append(h)
            else:
                env = res["proposal"]
                marked = db.mark_proposal(uid, pid, "failed", {}, meta=env.get("meta"))
                failed_out.append(marked or env)

        return {
            "ok": len(failed_out) == 0,
            "applied": applied_out,
            "failed": failed_out,
            "skipped": skipped_out,
            "count": len(applied_out),
            "result": latest_result,
            "refresh_hints": refresh_hints,
        }

    @app.post("/api/advisor/proposals/{proposal_id}/undo")
    @db.transaction()
    def undo_proposal(
        proposal_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        prop = db.get_proposal(uid, proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        ctx = DecisionsProposalContext(
            user_id=uid,
            db=db,
            default_decision_id=str(prop.get("decision_id") or ""),
        )
        try:
            res = proposal_registry.undo_applied(_proposal_to_envelope(prop), context=ctx)
        except ProposalUndoExpiredError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ProposalError as exc:
            _raise_proposal_http_error(exc)

        updated_env = res["proposal"]
        data = dict(res.get("data") or {})
        marked = db.mark_proposal(
            uid,
            proposal_id,
            "undone",
            data,
            undo_payload=None,
            meta=updated_env.get("meta"),
            applied_at=str(updated_env.get("applied_at") or ""),
        )
        return {
            "ok": True,
            "proposal": marked,
            "summary": res.get("summary", ""),
            "result": data,
            "refresh_hints": list(res.get("refresh_hints") or []),
        }

    @app.post("/api/advisor/proposals/dismiss")
    def dismiss_proposals_batch(
        req: DismissProposalsRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        ids = [str(pid).strip() for pid in req.proposal_ids if str(pid).strip()]
        if req.proposal_id.strip():
            ids.insert(0, req.proposal_id.strip())
        ids = list(dict.fromkeys(ids))
        if not ids:
            raise HTTPException(status_code=400, detail="No proposal_id provided to dismiss.")
        dismissed: list[dict[str, Any]] = []
        for pid in ids:
            prop = db.get_proposal(uid, pid)
            if not prop or prop["status"] != "pending":
                continue
            res = proposal_registry.dismiss_one(_proposal_to_envelope(prop), reason=req.reason)
            env = res["proposal"]
            marked = db.mark_proposal(uid, pid, "dismissed", {}, meta=env.get("meta"))
            if marked:
                dismissed.append(marked)
        return {"ok": True, "dismissed": dismissed, "count": len(dismissed)}

    @app.post("/api/advisor/proposals/{proposal_id}/dismiss")
    def dismiss_proposal(
        proposal_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        prop = db.get_proposal(uid, proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        if prop["status"] == "pending":
            res = proposal_registry.dismiss_one(_proposal_to_envelope(prop))
            env = res["proposal"]
            marked = db.mark_proposal(uid, proposal_id, "dismissed", {}, meta=env.get("meta"))
        else:
            marked = db.mark_proposal(uid, proposal_id, "dismissed", {})
        if not marked:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        return {"ok": True, "proposal": marked}

    return app
