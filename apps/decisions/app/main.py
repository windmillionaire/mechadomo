from __future__ import annotations

import json
import logging
import re
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.agent_runner import DockerCoachRunner
from app.analytics import (
    build_calibration_summary,
    compute_pairwise_weights,
    evaluate_decision,
    render_decision_markdown,
)
from app.auth import AuthError, TokenSigner, verify_google_credential
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import DEFAULT_MODE, DecisionsDB, max_step_for_mode, new_id, utc_now_iso
from app.guided import (
    GUIDED_STEPS,
    GuidedAdvisor,
    ai_context_bundle,
    apply_check_answer,
    check_key,
    find_decisive_calls,
    find_priority_tensions,
    infer_full_comparisons,
    step_fingerprint,
)
from app.priorities_gen import GeminiPriorityGenerator
from app.prompts import StreamingProposalSanitizer, build_advisor_prompt, extract_proposals_from_response
from app.templates_catalog import DECISION_TEMPLATES, TEMPLATES_BY_KEY
from app.tz import resolve_request_tz, today_iso_in_tz, validate_tz
from toolbox_core.auth import healthz_response, install_origin_csrf_middleware, is_dev_bypass_allowed
from toolbox_core.config import touch_activity
from toolbox_core.overrides import load_custom_prompt

logger = logging.getLogger("decisions.main")

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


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
    member_limit = int(limits.get("member_monthly_token_limit") or 0)
    app_limit = int(limits.get("app_monthly_token_limit") or 0)
    if member_limit > 0 and db.monthly_token_usage(user["id"]) >= member_limit:
        raise HTTPException(status_code=429, detail="Monthly AI Adviser token budget reached for your account.")
    if app_limit > 0 and db.monthly_token_usage(None) >= app_limit:
        raise HTTPException(status_code=429, detail="Monthly AI Adviser token budget reached for this app.")


def _bundle_response(bundle: dict[str, Any]) -> dict[str, Any]:
    return {
        "decision": bundle,
        "analysis": evaluate_decision(bundle),
    }


def _norm_label(raw: Any) -> str:
    return " ".join(str(raw or "").split()).casefold()


def _resolve_board_id(
    items: list[dict[str, Any]],
    ref: Any,
    *,
    id_key: str,
    name_keys: tuple[str, ...],
    item_name_field: str,
) -> str:
    """Match a proposal reference (bare ID/name string or dict) to an existing board item ID."""
    by_id = {str(it["id"]): it for it in items}
    if isinstance(ref, str):
        candidates_id, candidates_name = [ref], [ref]
    elif isinstance(ref, dict):
        candidates_id = [ref.get(id_key), ref.get("id")]
        candidates_name = [ref.get(k) for k in name_keys]
    else:
        return ""
    for cand in candidates_id:
        cid = str(cand or "").strip()
        if cid and cid in by_id:
            return cid
    for cand in candidates_name:
        want = _norm_label(cand)
        if not want:
            continue
        for it in items:
            if _norm_label(it.get(item_name_field)) == want:
                return str(it["id"])
    return ""


def _resolve_criterion_id(bundle: dict[str, Any], ref: Any) -> str:
    return _resolve_board_id(
        bundle.get("criteria") or [],
        ref,
        id_key="criterion_id",
        name_keys=("criterion_name", "current_name"),
        item_name_field="name",
    )


def _resolve_option_id(bundle: dict[str, Any], ref: Any) -> str:
    return _resolve_board_id(
        bundle.get("options") or [],
        ref,
        id_key="option_id",
        name_keys=("option_title",),
        item_name_field="title",
    )


def _resolve_parked_id(bundle: dict[str, Any], ref: Any) -> str:
    return _resolve_board_id(
        bundle.get("parked") or [],
        ref,
        id_key="parked_id",
        name_keys=("match_text", "current_text"),
        item_name_field="text",
    )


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
) -> FastAPI:
    cfg = settings or load_settings()
    db = DecisionsDB(cfg.db_path)
    signer = TokenSigner(cfg.app_secret_key)
    coach = coach_runner or DockerCoachRunner(cfg)
    prio_gen = priorities_generator or GeminiPriorityGenerator(cfg)
    guide = guided_advisor or GuidedAdvisor(cfg)

    app = FastAPI(title="Decisions", docs_url=None, redoc_url=None)
    install_origin_csrf_middleware(app, get_allowed_origins=(cfg.app_origin,))

    static_dir = Path(__file__).resolve().parent / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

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

    def _build_me_payload(request: Request, user: dict[str, Any] | None) -> dict[str, Any]:
        base = {
            "authenticated": bool(user),
            "google_client_id": cfg.google_oauth_client_id,
            "dev_bypass": _dev_bypass_enabled(),
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
        }
        if not user:
            return base
        profile = db.get_profile(user["id"])
        tz = _user_tz(request, user["id"], profile)
        suite = get_suite_apps_for_user(
            user["email"],
            cfg.allowlist_file,
            cfg.wake_origin,
            "decisions",
            base_domain=cfg.base_domain,
            user_role=user["role"],
        )
        return {
            **base,
            "user": {
                "id": user["id"],
                "email": user["email"],
                "name": user["name"],
                "picture": user["picture"],
                "role": user["role"],
            },
            "profile": {
                **profile,
                "effective_timezone": tz,
            },
            "today": today_iso_in_tz(tz),
            "suite": suite,
        }

    # ── Health & Static Shell ────────────────────────────────────────────────

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        return healthz_response("decisions", wake_origin=cfg.wake_origin)

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(
            static_dir / "index.html",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/manifest.json")
    def manifest() -> FileResponse:
        return FileResponse(
            static_dir / "manifest.json",
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/sw.js")
    def service_worker() -> FileResponse:
        return FileResponse(
            static_dir / "sw.js",
            media_type="application/javascript",
            headers={"Cache-Control": "no-cache"},
        )

    # ── Auth ─────────────────────────────────────────────────────────────────

    @app.get("/api/auth/me")
    def auth_me(request: Request) -> dict[str, Any]:
        user = _optional_user(request)
        if user:
            _touch_activity(cfg)
        return _build_me_payload(request, user)

    @app.get("/api/me")
    def auth_me_alias(request: Request) -> dict[str, Any]:
        return auth_me(request)

    @app.post("/api/auth/google")
    def auth_google(request: Request, req: GoogleAuthRequest) -> JSONResponse:
        try:
            info = verify_google_credential(req.credential, cfg)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        user = db.upsert_user(info["email"], info["name"], info["picture"], info["role"])
        _touch_activity(cfg)
        resp = JSONResponse(_build_me_payload(request, user))
        _set_session_cookie(resp, user)
        return resp

    @app.post("/api/auth/dev")
    def auth_dev(request: Request) -> JSONResponse:
        if not _dev_bypass_enabled():
            raise HTTPException(status_code=403, detail="Local dev sign-in is disabled.")
        email = cfg.dev_bypass_email
        role = cfg.role_for_email(email) or "admin"
        user = db.upsert_user(email, "Local Dev", "", role)
        _touch_activity(cfg)
        resp = JSONResponse(_build_me_payload(request, user))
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
        computed = compute_pairwise_weights(crit_ids, comparisons)
        # Guided floor: nothing the user kept on the list drops to "barely matters" (1/5).
        computed = {cid: max(2, w) for cid, w in computed.items()}
        db.batch_update_criteria_weights(uid, decision_id, computed)
        db.update_guided(uid, decision_id, {"rank_answers": answers})
        updated = db.get_decision_bundle(uid, decision_id)
        assert updated is not None
        return {"weights": computed, **_bundle_response(updated)}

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
        custom_prompt = load_custom_prompt(cfg.data_dir)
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

        async def _stream():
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
                            "duration_seconds": ev.get("duration_seconds", 0),
                        }
                    )
                else:
                    yield _sse_event(ev)

        return StreamingResponse(_stream(), media_type="text/event-stream")

    @app.post("/api/advisor/proposals/{proposal_id}/apply")
    def apply_proposal(
        proposal_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        prop = db.get_proposal(uid, proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        if prop["status"] == "applied":
            return {"ok": True, "proposal": prop, "result": prop.get("applied_result", {})}

        action = prop["action_type"]
        payload = prop.get("payload") or {}
        dec_id = str(payload.get("decision_id") or prop.get("decision_id") or "").strip()
        result: dict[str, Any] = {}

        if action == "create_decision":
            bundle = db.create_decision(
                uid,
                title=str(payload.get("title") or prop["title"]),
                mode=str(payload.get("mode") or DEFAULT_MODE),
                template_key=str(payload.get("template_key") or ""),
                brain_dump=str(payload.get("brain_dump") or ""),
                core_question=str(payload.get("core_question") or ""),
                reversibility=str(payload.get("reversibility") or "two_way"),
                deadline=str(payload.get("deadline") or ""),
                good_enough_bar=str(payload.get("good_enough_bar") or ""),
                out_of_scope=str(payload.get("out_of_scope") or ""),
                options=payload.get("options") if isinstance(payload.get("options"), list) else [],
                criteria=payload.get("criteria") if isinstance(payload.get("criteria"), list) else [],
                parked=payload.get("parked") if isinstance(payload.get("parked"), list) else [],
            )
            result = {"decision_id": bundle["id"], "decision": bundle, "analysis": evaluate_decision(bundle)}
        elif action == "update_frame":
            if not dec_id:
                raise HTTPException(status_code=400, detail="Proposal missing target decision_id.")
            allowed_fields = {
                k: payload[k]
                for k in (
                    "title",
                    "mode",
                    "core_question",
                    "reversibility",
                    "deadline",
                    "good_enough_bar",
                    "out_of_scope",
                    "brain_dump",
                )
                if k in payload
            }
            bundle = db.update_decision(uid, dec_id, allowed_fields)
            if not bundle:
                raise HTTPException(status_code=404, detail="Target decision not found.")
            result = {"decision_id": bundle["id"], "decision": bundle, "analysis": evaluate_decision(bundle)}
        elif action == "manage_options":
            if not dec_id or not db.get_decision_bundle(uid, dec_id):
                raise HTTPException(status_code=404, detail="Target decision not found.")
            added_opts = []
            for item in payload.get("add") or []:
                if isinstance(item, str) and item.strip():
                    opt = db.add_option(uid, dec_id, title=item.strip())
                    if opt:
                        added_opts.append(opt)
                elif isinstance(item, dict) and str(item.get("title") or "").strip():
                    opt = db.add_option(
                        uid,
                        dec_id,
                        title=str(item["title"]),
                        summary=str(item.get("summary") or ""),
                        pros=item.get("pros") if isinstance(item.get("pros"), list) else [],
                        cons=item.get("cons") if isinstance(item.get("cons"), list) else [],
                    )
                    if opt:
                        added_opts.append(opt)
            for item in payload.get("update") or []:
                if isinstance(item, dict) and item.get("option_id"):
                    db.update_option(uid, dec_id, str(item["option_id"]), item)
            for oid in payload.get("eliminate") or []:
                if isinstance(oid, str) and oid.strip():
                    db.update_option(uid, dec_id, oid.strip(), {"status": "eliminated"})
            for oid in payload.get("restore") or []:
                if isinstance(oid, str) and oid.strip():
                    db.update_option(uid, dec_id, oid.strip(), {"status": "active"})
            bundle = db.get_decision_bundle(uid, dec_id)
            assert bundle is not None
            result = {
                "decision_id": dec_id,
                "added_count": len(added_opts),
                "decision": bundle,
                "analysis": evaluate_decision(bundle),
            }
        elif action == "manage_criteria":
            if not dec_id or not db.get_decision_bundle(uid, dec_id):
                raise HTTPException(status_code=404, detail="Target decision not found.")
            for item in payload.get("add") or []:
                if isinstance(item, str) and item.strip():
                    db.add_criterion(uid, dec_id, name=item.strip())
                elif isinstance(item, dict) and str(item.get("name") or "").strip():
                    db.add_criterion(
                        uid,
                        dec_id,
                        name=str(item["name"]),
                        description=str(item.get("description") or ""),
                        weight=int(item.get("weight") or 3),
                        is_dealbreaker=bool(item.get("is_dealbreaker")),
                    )
            for item in payload.get("update") or []:
                if not isinstance(item, dict):
                    continue
                cur_bundle = db.get_decision_bundle(uid, dec_id) or {}
                cid = _resolve_criterion_id(cur_bundle, item)
                if not cid:
                    continue
                crit_updates = {
                    k: item[k] for k in ("name", "description", "weight", "is_dealbreaker") if k in item
                }
                if crit_updates:
                    db.update_criterion(uid, dec_id, cid, crit_updates)
            for raw in payload.get("remove") or []:
                cur_bundle = db.get_decision_bundle(uid, dec_id) or {}
                cid = _resolve_criterion_id(cur_bundle, raw)
                if cid:
                    db.delete_criterion(uid, dec_id, cid)
            bundle = db.get_decision_bundle(uid, dec_id)
            assert bundle is not None
            result = {"decision_id": dec_id, "decision": bundle, "analysis": evaluate_decision(bundle)}
        elif action == "suggest_scores":
            if not dec_id or not db.get_decision_bundle(uid, dec_id):
                raise HTTPException(status_code=404, detail="Target decision not found.")
            applied_scores = 0
            score_bundle = db.get_decision_bundle(uid, dec_id) or {}
            for item in payload.get("scores") or []:
                if not isinstance(item, dict):
                    continue
                # IDs first; fall back to names so scores drafted in the same turn as a
                # new option/criterion (whose ID the advisor cannot know yet) still land.
                oid = _resolve_option_id(score_bundle, item)
                cid = _resolve_criterion_id(score_bundle, item)
                if not oid or not cid:
                    continue
                saved = db.upsert_score(
                    uid,
                    dec_id,
                    option_id=oid,
                    criterion_id=cid,
                    score=int(item.get("score") or 3),
                    dealbreaker_failed=bool(item.get("dealbreaker_failed")),
                    note=str(item.get("note") or ""),
                )
                if saved:
                    applied_scores += 1
            if applied_scores == 0:
                raise HTTPException(status_code=400, detail="No valid option/criterion scores matched.")
            bundle = db.get_decision_bundle(uid, dec_id)
            assert bundle is not None
            result = {
                "decision_id": dec_id,
                "applied_scores": applied_scores,
                "decision": bundle,
                "analysis": evaluate_decision(bundle),
            }
        elif action == "add_parked_thoughts":
            if not dec_id or not db.get_decision_bundle(uid, dec_id):
                raise HTTPException(status_code=404, detail="Target decision not found.")
            raw_items = payload.get("items") if isinstance(payload.get("items"), list) else []
            added_parked = 0
            for item in raw_items:
                if isinstance(item, str) and item.strip():
                    db.add_parked(uid, dec_id, text=item.strip(), kind="worry")
                    added_parked += 1
                elif isinstance(item, dict) and str(item.get("text") or "").strip():
                    db.add_parked(uid, dec_id, text=str(item["text"]), kind=str(item.get("kind") or "worry"))
                    added_parked += 1
            if added_parked == 0:
                raise HTTPException(status_code=400, detail="No valid parked items found in proposal.")
            bundle = db.get_decision_bundle(uid, dec_id)
            assert bundle is not None
            result = {"decision_id": dec_id, "decision": bundle, "analysis": evaluate_decision(bundle)}
        elif action == "manage_parked":
            dec_bundle = db.get_decision_bundle(uid, dec_id) if dec_id else None
            if not dec_bundle:
                raise HTTPException(status_code=404, detail="Target decision not found.")
            changed = {"added": 0, "updated": 0, "resolved": 0, "reopened": 0, "removed": 0}
            for item in payload.get("add") or []:
                if isinstance(item, str) and item.strip():
                    db.add_parked(uid, dec_id, text=item.strip(), kind="worry")
                    changed["added"] += 1
                elif isinstance(item, dict) and str(item.get("text") or "").strip():
                    db.add_parked(uid, dec_id, text=str(item["text"]), kind=str(item.get("kind") or "worry"))
                    changed["added"] += 1
            for item in payload.get("update") or []:
                if not isinstance(item, dict):
                    continue
                pid = _resolve_parked_id(dec_bundle, item)
                if pid and db.update_parked(
                    uid,
                    dec_id,
                    pid,
                    text=str(item["text"]) if item.get("text") is not None else None,
                    kind=str(item["kind"]) if item.get("kind") is not None else None,
                ):
                    changed["updated"] += 1
            for key, flag in (("resolve", True), ("reopen", False)):
                for raw in payload.get(key) or []:
                    pid = _resolve_parked_id(dec_bundle, raw)
                    if pid and db.update_parked(uid, dec_id, pid, resolved=flag):
                        changed["resolved" if flag else "reopened"] += 1
            for raw in payload.get("remove") or []:
                pid = _resolve_parked_id(dec_bundle, raw)
                if pid and db.delete_parked(uid, dec_id, pid):
                    changed["removed"] += 1
            if not any(changed.values()):
                raise HTTPException(status_code=400, detail="No matching parked items found in proposal.")
            bundle = db.get_decision_bundle(uid, dec_id)
            assert bundle is not None
            result = {
                "decision_id": dec_id,
                "parked_changes": changed,
                "decision": bundle,
                "analysis": evaluate_decision(bundle),
            }
        elif action == "add_stress_test":
            if not dec_id:
                raise HTTPException(status_code=400, detail="Proposal missing target decision_id.")
            stress_updates = {
                k: payload[k]
                for k in ("premortem", "mitigation", "ten_days", "ten_months", "ten_years", "info_check")
                if k in payload
            }
            bundle = db.update_decision(uid, dec_id, {"stress_test": stress_updates})
            if not bundle:
                raise HTTPException(status_code=404, detail="Target decision not found.")
            result = {"decision_id": dec_id, "decision": bundle, "analysis": evaluate_decision(bundle)}
        elif action == "draft_commitment":
            if not dec_id:
                raise HTTPException(status_code=400, detail="Proposal missing target decision_id.")
            commit_updates = {
                k: payload[k]
                for k in (
                    "chosen_option_id",
                    "decision_reason",
                    "first_step",
                    "pivot_trigger",
                    "confidence",
                    "revisit_date",
                )
                if k in payload
            }
            if commit_updates.get("revisit_date"):
                commit_updates["revisit_date"] = _validate_date(str(commit_updates["revisit_date"]))
            bundle = db.update_decision(uid, dec_id, commit_updates)
            if not bundle:
                raise HTTPException(status_code=404, detail="Target decision not found.")
            result = {"decision_id": dec_id, "decision": bundle, "analysis": evaluate_decision(bundle)}
        else:
            raise HTTPException(status_code=400, detail=f"Unsupported proposal action: {action}")

        marked = db.mark_proposal(uid, proposal_id, "applied", result)
        return {"ok": True, "proposal": marked, "result": result}

    @app.post("/api/advisor/proposals/{proposal_id}/dismiss")
    def dismiss_proposal(
        proposal_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        marked = db.mark_proposal(user["id"], proposal_id, "dismissed", {})
        if not marked:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        return {"ok": True, "proposal": marked}

    return app
