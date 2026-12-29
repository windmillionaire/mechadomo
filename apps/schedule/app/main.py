from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from datetime import date, timedelta
from email.parser import BytesParser
from email.policy import default as email_default_policy
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, ValidationError

from app.agent_runner import ScheduleAgentRunner
from app.auth import AuthError, TokenSigner, verify_google_credential
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import ScheduleDB, new_id
from app.guided import extract_task_fields, generate_plan_note, generate_reality_check, parse_brain_dump
from app.planner import (
    analyze_horizon,
    compute_day_capacity,
    date_range_iso,
    pack_tasks_into_days,
    summarize_day,
)
from app.prompts import StreamingProposalSanitizer, build_advisor_prompt, extract_proposals_with_malformed
from app.proposals import PROPOSAL_FENCE_TAG, ScheduleProposalContext, build_proposal_registry
from app.tz import resolve_request_tz, today_iso_in_tz, validate_tz
from toolbox_core.agent_runner import format_sse_event
from toolbox_core.auth import healthz_response, install_origin_csrf_middleware, is_dev_bypass_allowed
from toolbox_core.bootstrap import register_bootstrap_routes
from toolbox_core.config import touch_activity
from toolbox_core.gemini_extract import ExtractionError
from toolbox_core.overrides import load_custom_prompt
from toolbox_core.proposals import ProposalError, ProposalUndoExpiredError
from toolbox_core.ui import mount_app_static, mount_toolbox_ui, sw_response, toolbox_ui_head_tags

logger = logging.getLogger("schedule.main")

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class GoogleAuthRequest(BaseModel):
    credential: str = Field(min_length=10)


class ProfilePatchRequest(BaseModel):
    timezone: str | None = None
    buffer_pct: int | None = None
    default_daily_mins: int | None = None
    active_preset_id: str | None = None
    tags: list[str] | None = None
    notes: str | None = None


class PresetCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: str = "custom"
    weekday_mins: dict[str, int] = Field(default_factory=dict)
    anchors: list[dict[str, Any]] = Field(default_factory=list)
    buffer_pct: int = 20
    activate: bool = False


class PresetPatchRequest(BaseModel):
    name: str | None = None
    kind: str | None = None
    weekday_mins: dict[str, int] | None = None
    anchors: list[dict[str, Any]] | None = None
    buffer_pct: int | None = None


class DaySettingPutRequest(BaseModel):
    available_mins: int | None = None
    clear_available_mins: bool = False
    energy: str | None = None
    anchors: list[str] | None = None
    note: str | None = None


class TaskCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    notes: str = ""
    tier: str = "should"
    tag: str = ""
    effort: str = "medium"
    est_minutes: int = 30
    due_date: str = ""
    scheduled_date: str = ""
    time_slot: str = "anytime"
    status: str = "todo"
    parent_id: str | None = None
    client_id: str = ""


class TaskPatchRequest(BaseModel):
    title: str | None = None
    notes: str | None = None
    tier: str | None = None
    tag: str | None = None
    effort: str | None = None
    est_minutes: int | None = None
    due_date: str | None = None
    scheduled_date: str | None = None
    time_slot: str | None = None
    status: str | None = None
    sort_order: int | None = None


class TaskReorderRequest(BaseModel):
    scheduled_date: str = ""
    ordered_ids: list[str] = Field(default_factory=list)
    time_slot: str | None = None


class TaskRolloverRequest(BaseModel):
    action: str = Field(pattern="^(today|tomorrow|date|backlog|drop|done)$")
    task_ids: list[str] = Field(min_length=1)
    target_date: str = ""


class TaskSplitRequest(BaseModel):
    chunks: list[dict[str, Any]] = Field(min_length=1)
    replace_original: bool = True


class PlanSessionCreateRequest(BaseModel):
    horizon_start: str = ""
    horizon_days: int = Field(default=3, ge=1, le=7)
    brain_dump: str = ""
    day_overrides: dict[str, dict[str, Any]] = Field(default_factory=dict)


class PlanSessionPatchRequest(BaseModel):
    horizon_start: str | None = None
    horizon_days: int | None = None
    current_step: int | None = None
    status: str | None = None
    brain_dump: str | None = None
    state: dict[str, Any] | None = None


class PlanParseRequest(BaseModel):
    brain_dump: str = ""
    include_backlog_ids: list[str] = Field(default_factory=list)


class PlanRealityCheckRequest(BaseModel):
    tasks: list[dict[str, Any]] = Field(default_factory=list)
    day_overrides: dict[str, dict[str, Any]] = Field(default_factory=dict)


class PlanDraftRequest(BaseModel):
    tasks: list[dict[str, Any]] = Field(default_factory=list)
    day_overrides: dict[str, dict[str, Any]] = Field(default_factory=dict)


class PlanApplyRequest(BaseModel):
    tasks: list[dict[str, Any]] = Field(default_factory=list)
    day_overrides: dict[str, dict[str, Any]] = Field(default_factory=dict)


class AdvisorThreadCreateRequest(BaseModel):
    title: str = "New planning chat"


class AdvisorMessageRequest(BaseModel):
    message: str = Field(min_length=1, max_length=6000)
    active_tab: str = ""


class BatchApplyProposalsRequest(BaseModel):
    proposal_ids: list[str] = Field(default_factory=list)
    proposals: list[dict[str, Any]] = Field(default_factory=list)


class DismissProposalsRequest(BaseModel):
    proposal_id: str = ""
    proposal_ids: list[str] = Field(default_factory=list)
    reason: str = ""


def _validate_date(raw: str) -> str:
    txt = str(raw or "").strip()
    if not txt:
        return ""
    if not DATE_RE.match(txt):
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD.")
    try:
        date.fromisoformat(txt)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid calendar date.") from exc
    return txt


def _parse_backlog_ids_list(raw_items: list[str]) -> list[str]:
    ids: list[str] = []
    for item in raw_items:
        if not isinstance(item, str):
            continue
        cleaned = item.strip()
        if not cleaned:
            continue
        if cleaned.startswith("["):
            try:
                parsed = json.loads(cleaned)
                if isinstance(parsed, list):
                    ids.extend(str(v).strip() for v in parsed if str(v).strip())
                    continue
            except ValueError:
                pass
        if "," in cleaned:
            ids.extend(part.strip() for part in cleaned.split(",") if part.strip())
        else:
            ids.append(cleaned)
    return ids


async def _parse_form_or_multipart(
    request: Request,
) -> tuple[dict[str, list[str]], tuple[bytes, str, str] | None]:
    """Parse multipart/form-data or application/x-www-form-urlencoded with stdlib fallback."""
    content_type = (request.headers.get("content-type") or "").lower()
    fields: dict[str, list[str]] = {}
    uploaded: tuple[bytes, str, str] | None = None

    try:
        form = await request.form()
        for key, val in form.multi_items():
            k = str(key or "").strip().lower()
            if hasattr(val, "read"):
                up_name = str(getattr(val, "filename", "") or "")
                up_ct = str(getattr(val, "content_type", "") or "")
                if (up_name or up_ct) and uploaded is None:
                    raw = await val.read()
                    uploaded = (raw, up_ct, up_name)
            else:
                fields.setdefault(k, []).append(str(val))
        return fields, uploaded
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
                disp_name = (part.get_param("name", header="content-disposition") or "").strip().lower()
                part_filename = part.get_filename() or ""
                payload = part.get_payload(decode=True) or b""
                if part_filename or disp_name in {"file", "image", "media"}:
                    if uploaded is None:
                        uploaded = (payload, part.get_content_type() or "", part_filename)
                elif disp_name:
                    fields.setdefault(disp_name, []).append(payload.decode("utf-8", errors="replace"))
        return fields, uploaded

    parsed = parse_qs(raw_body.decode("utf-8", errors="replace"), keep_blank_values=True)
    for k, vals in parsed.items():
        fields[k.strip().lower()] = list(vals)
    return fields, uploaded


def create_schedule_app(
    settings: Settings | None = None,
    *,
    coach_runner: Any | None = None,
    proposal_undo_window_seconds: float = 10.0,
) -> FastAPI:
    cfg = settings or load_settings()
    db = ScheduleDB(cfg.db_path)
    signer = TokenSigner(cfg.app_secret_key)
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    runner = coach_runner or ScheduleAgentRunner(cfg, proposal_registry=proposal_registry)
    applied_proposals_cache: dict[tuple[str, str], dict[str, Any]] = {}

    app = FastAPI(title="Schedule", version="0.2.0", docs_url=None, redoc_url=None)
    mount_toolbox_ui(app)
    install_origin_csrf_middleware(app, get_allowed_origins=lambda: [cfg.app_origin])

    static_dir = Path(__file__).resolve().parent / "static"
    static_url = mount_app_static(app, static_dir)

    def _current_user(request: Request) -> dict[str, Any]:
        token = request.cookies.get(signer.cookie_name)
        if not token:
            raise HTTPException(status_code=401, detail="Sign in required.")
        try:
            payload = signer.verify(token)
        except AuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        uid = str(payload.get("uid") or "")
        user = db.get_user(uid)
        if not user:
            raise HTTPException(status_code=401, detail="User session not found.")
        role = cfg.role_for_email(user["email"])
        if not role:
            raise HTTPException(status_code=403, detail="This account is no longer on the allowlist.")
        if role != user["role"]:
            user = db.upsert_user(user["email"], user["name"], user["picture"], role)
        touch_activity(cfg.activity_touch_path)
        return user

    def _user_today(request: Request, user_id: str) -> str:
        prof = db.get_profile(user_id)
        pinned = prof.get("timezone") or None
        tz_name = resolve_request_tz(request, pinned_tz=pinned)
        header_tz = validate_tz(request.headers.get("x-timezone"))
        if header_tz and not pinned:
            db.update_profile(user_id, {"timezone": header_tz})
        return today_iso_in_tz(tz_name)

    def _active_preset(user_id: str, profile: dict[str, Any]) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        presets = db.list_presets(user_id)
        active = next((p for p in presets if p["id"] == profile.get("active_preset_id")), None)
        if not active and presets:
            active = presets[0]
        return active, presets

    def _build_board_payload(user_id: str, *, today_iso: str, start_iso: str, days: int) -> dict[str, Any]:
        profile = db.get_profile(user_id)
        active_preset, presets = _active_preset(user_id, profile)
        dates = date_range_iso(start_iso, days)
        day_settings = db.list_day_settings(user_id, start_date=dates[0], end_date=dates[-1])
        all_tasks = db.list_tasks(user_id, statuses=("todo", "done"))

        carryover: list[dict[str, Any]] = []
        backlog: list[dict[str, Any]] = []
        tasks_by_date: dict[str, list[dict[str, Any]]] = {d: [] for d in dates}

        for t in all_tasks:
            sdate = t["scheduled_date"]
            if not sdate:
                if t["status"] == "todo":
                    backlog.append(t)
                continue
            if sdate < today_iso and t["status"] == "todo":
                carryover.append(t)
            if sdate in tasks_by_date:
                tasks_by_date[sdate].append(t)

        carryover.sort(key=lambda t: (t["scheduled_date"], t["sort_order"], t["created_at"]))

        days_out: list[dict[str, Any]] = []
        for d_iso in dates:
            cap = compute_day_capacity(
                d_iso,
                profile=profile,
                preset=active_preset,
                day_setting=day_settings.get(d_iso),
            )
            day_tasks = tasks_by_date[d_iso]
            summ = summarize_day(day_tasks, cap)
            days_out.append(
                {
                    "date": d_iso,
                    "is_today": d_iso == today_iso,
                    "capacity": cap,
                    "summary": summ,
                    "setting": day_settings.get(d_iso),
                    "tasks": day_tasks,
                }
            )

        today_day = next((d for d in days_out if d["date"] == today_iso), None)
        if today_day is None:
            today_settings = db.list_day_settings(user_id, start_date=today_iso, end_date=today_iso)
            today_cap = compute_day_capacity(
                today_iso,
                profile=profile,
                preset=active_preset,
                day_setting=today_settings.get(today_iso),
            )
            today_tasks = [t for t in all_tasks if t["scheduled_date"] == today_iso]
            today_day = {
                "date": today_iso,
                "is_today": True,
                "capacity": today_cap,
                "summary": summarize_day(today_tasks, today_cap),
                "setting": today_settings.get(today_iso),
                "tasks": today_tasks,
            }

        return {
            "today": today_iso,
            "today_day": today_day,
            "start_date": dates[0],
            "days_count": len(dates),
            "profile": profile,
            "active_preset": active_preset,
            "presets": presets,
            "carryover": carryover,
            "days": days_out,
            "backlog": backlog,
        }

    def _horizon_capacities_and_load(
        user_id: str,
        *,
        horizon_start: str,
        horizon_days: int,
        day_overrides: dict[str, dict[str, Any]] | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, int], dict[str, int]]:
        profile = db.get_profile(user_id)
        active_preset, _ = _active_preset(user_id, profile)
        dates = date_range_iso(horizon_start, horizon_days)
        saved_settings = db.list_day_settings(user_id, start_date=dates[0], end_date=dates[-1])
        overrides = day_overrides or {}

        caps: list[dict[str, Any]] = []
        for d_iso in dates:
            base_setting = dict(saved_settings.get(d_iso) or {})
            ov = overrides.get(d_iso)
            if isinstance(ov, dict):
                if "available_mins" in ov and ov["available_mins"] is not None:
                    base_setting["available_mins"] = int(ov["available_mins"])
                if ov.get("energy"):
                    base_setting["energy"] = str(ov["energy"])
                if ov.get("note") is not None:
                    base_setting["note"] = str(ov["note"])
                if isinstance(ov.get("anchors"), list):
                    base_setting["anchors"] = ov["anchors"]
            caps.append(
                compute_day_capacity(
                    d_iso,
                    profile=profile,
                    preset=active_preset,
                    day_setting=base_setting,
                )
            )

        todo_tasks = db.list_tasks(user_id, statuses=("todo",))
        existing_load: dict[str, int] = {d: 0 for d in dates}
        existing_deep: dict[str, int] = {d: 0 for d in dates}
        for t in todo_tasks:
            sd = t["scheduled_date"]
            if sd in existing_load:
                existing_load[sd] += int(t["est_minutes"])
                if t["effort"] == "deep":
                    existing_deep[sd] += 1

        return caps, existing_load, existing_deep

    def _check_usage_budget(user: dict[str, Any]) -> None:
        if user["role"] == "admin":
            return
        limits = cfg.effective_limits()
        mem_tok = int(limits.get("member_monthly_token_limit") or 0)
        mem_usd = float(limits.get("member_monthly_usd_limit") or 0.0)
        app_tok = int(limits.get("app_monthly_token_limit") or 0)
        app_usd = float(limits.get("app_monthly_usd_limit") or 0.0)
        if mem_tok > 0 or mem_usd > 0:
            u = db.monthly_usage(user["id"])
            if (mem_tok > 0 and u["total_tokens"] >= mem_tok) or (mem_usd > 0 and u["estimated_usd"] >= mem_usd):
                raise HTTPException(status_code=429, detail="Monthly AI usage budget reached for this account.")
        if app_tok > 0 or app_usd > 0:
            u = db.monthly_usage(None)
            if (app_tok > 0 and u["total_tokens"] >= app_tok) or (app_usd > 0 and u["estimated_usd"] >= app_usd):
                raise HTTPException(status_code=429, detail="Monthly AI usage budget reached for this app.")

    # ── Static, Content-Hashed Assets, PWA & Health ──────────────────────────

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        return healthz_response("schedule", cfg.wake_origin)

    @app.get("/")
    def index() -> HTMLResponse:
        head_block = toolbox_ui_head_tags("schedule", include_advisor=True, include_importmap=True)
        raw_html = (static_dir / "index.html").read_text(encoding="utf-8")
        rendered = raw_html.replace("<!-- TOOLBOX_UI_HEAD -->", head_block)
        rendered = rendered.replace('href="/static/styles.css"', f'href="{static_url("styles.css")}"')
        rendered = rendered.replace('src="/static/app.js"', f'src="{static_url("app.js")}"')
        return HTMLResponse(content=rendered, headers={"Cache-Control": "no-store"})

    @app.get("/manifest.json")
    def manifest() -> FileResponse:
        return FileResponse(
            static_dir / "manifest.json",
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/sw.js")
    def service_worker() -> Response:
        return sw_response(
            "schedule",
            app_static_dir=static_dir,
            extra_precache=[
                "/",
                "/manifest.json",
                "/static/icon.svg",
                static_url("styles.css"),
                static_url("app.js"),
            ],
            extra_routes_js='self.__TOOLBOX_SW__.cacheableApiPaths = ["/api/board", "/api/profile", "/api/presets"];',
        )

    # ── Auth & Canonical Bootstrap (/api/bootstrap, /api/me, /api/auth/me) ───

    def _capabilities_for_user(user: dict[str, Any]) -> dict[str, Any]:
        role = str(user.get("role") or "member")
        return {
            "gemini_configured": bool(cfg.gemini_api_key),
            "admin_subscription_active": role == "admin" and cfg.admin_auth_mode != "api_key",
            "dev_bypass": is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies),
        }

    register_bootstrap_routes(
        app,
        app_key="schedule",
        get_current_user=_current_user,
        capabilities=_capabilities_for_user,
        extra_builder=lambda user: {
            "profile": db.get_profile(user["id"]),
            "google_client_id": cfg.google_oauth_client_id,
            "dev_bypass": is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies),
            "sentry_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
        },
        suite_builder=lambda user: get_suite_apps_for_user(
            user["email"],
            cfg.allowlist_file,
            cfg.wake_origin,
            "schedule",
            base_domain=cfg.base_domain,
            user_role=user["role"],
            root_dir=cfg.root_dir,
        ),
        also_auth_me=True,
        allowlist_file=cfg.allowlist_file,
        wake_origin=cfg.wake_origin,
        base_domain=cfg.base_domain,
        root_dir=cfg.root_dir,
    )

    @app.get("/api/public-config")
    def public_config() -> dict[str, Any]:
        return {
            "app_key": "schedule",
            "app_name": "Schedule",
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "google_client_id": cfg.google_oauth_client_id,
            "dev_bypass_active": is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies),
            "sentry_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
        }

    @app.post("/api/auth/google")
    def auth_google(req: GoogleAuthRequest, response: Response) -> dict[str, Any]:
        try:
            info = verify_google_credential(req.credential, cfg)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        user = db.upsert_user(info["email"], info["name"], info["picture"], info["role"])
        token = signer.sign({"uid": user["id"], "email": user["email"]})
        response.set_cookie(
            key=signer.cookie_name,
            value=token,
            max_age=signer.max_age_seconds,
            httponly=True,
            secure=cfg.secure_cookies,
            samesite="lax",
            path="/",
        )
        touch_activity(cfg.activity_touch_path)
        return {"ok": True, "user": user}

    @app.post("/api/auth/dev")
    def auth_dev(response: Response) -> dict[str, Any]:
        if not is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies):
            raise HTTPException(status_code=403, detail="Local dev sign-in is disabled.")
        role = cfg.role_for_email(cfg.dev_bypass_email) or "admin"
        user = db.upsert_user(cfg.dev_bypass_email, "Local Dev", "", role)
        token = signer.sign({"uid": user["id"], "email": user["email"]})
        response.set_cookie(
            key=signer.cookie_name,
            value=token,
            max_age=signer.max_age_seconds,
            httponly=True,
            secure=cfg.secure_cookies,
            samesite="lax",
            path="/",
        )
        touch_activity(cfg.activity_touch_path)
        return {"ok": True, "user": user}

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, Any]:
        response.delete_cookie(key=signer.cookie_name, path="/")
        return {"ok": True}

    # ── Profile & Routine Presets ────────────────────────────────────────────

    @app.get("/api/profile")
    def get_profile(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        prof = db.get_profile(user["id"])
        active, presets = _active_preset(user["id"], prof)
        return {"profile": prof, "active_preset": active, "presets": presets}

    @app.patch("/api/profile")
    def patch_profile(req: ProfilePatchRequest, user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        updates = req.model_dump(exclude_none=True)
        if "timezone" in updates and updates["timezone"]:
            if not validate_tz(updates["timezone"]):
                raise HTTPException(status_code=400, detail="Invalid IANA timezone.")
        prof = db.update_profile(user["id"], updates)
        active, presets = _active_preset(user["id"], prof)
        return {"profile": prof, "active_preset": active, "presets": presets}

    @app.get("/api/presets")
    def list_presets(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {"presets": db.list_presets(user["id"])}

    @app.post("/api/presets")
    def create_preset(req: PresetCreateRequest, user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        preset = db.create_preset(
            user["id"],
            name=req.name,
            kind=req.kind,
            weekday_mins=req.weekday_mins,
            anchors=req.anchors,
            buffer_pct=req.buffer_pct,
            activate=req.activate,
        )
        return {"preset": preset, "presets": db.list_presets(user["id"]), "profile": db.get_profile(user["id"])}

    @app.patch("/api/presets/{preset_id}")
    def patch_preset(
        preset_id: str,
        req: PresetPatchRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        preset = db.update_preset(user["id"], preset_id, req.model_dump(exclude_none=True))
        if not preset:
            raise HTTPException(status_code=404, detail="Routine preset not found.")
        return {"preset": preset, "presets": db.list_presets(user["id"])}

    @app.post("/api/presets/{preset_id}/activate")
    def activate_preset(preset_id: str, user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        preset = db.activate_preset(user["id"], preset_id)
        if not preset:
            raise HTTPException(status_code=404, detail="Routine preset not found.")
        return {"preset": preset, "profile": db.get_profile(user["id"])}

    @app.delete("/api/presets/{preset_id}")
    def delete_preset(preset_id: str, user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        ok = db.delete_preset(user["id"], preset_id)
        if not ok:
            raise HTTPException(status_code=400, detail="Cannot delete the last remaining routine preset.")
        return {"ok": True, "presets": db.list_presets(user["id"]), "profile": db.get_profile(user["id"])}

    # ── Board & Days ─────────────────────────────────────────────────────────

    @app.get("/api/board")
    def get_board(
        request: Request,
        start: str = Query(default=""),
        days: int = Query(default=7, ge=1, le=14),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        today_iso = _user_today(request, user["id"])
        start_iso = _validate_date(start) if start else today_iso
        return _build_board_payload(user["id"], today_iso=today_iso, start_iso=start_iso, days=days)

    @app.put("/api/days/{date_iso}")
    def put_day_setting(
        date_iso: str,
        req: DaySettingPutRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        clean_date = _validate_date(date_iso)
        setting = db.upsert_day_setting(
            user["id"],
            clean_date,
            available_mins=req.available_mins,
            clear_available_mins=req.clear_available_mins,
            energy=req.energy,
            anchors=req.anchors,
            note=req.note,
        )
        prof = db.get_profile(user["id"])
        active_preset, _ = _active_preset(user["id"], prof)
        cap = compute_day_capacity(clean_date, profile=prof, preset=active_preset, day_setting=setting)
        return {"setting": setting, "capacity": cap}

    # ── Tasks ────────────────────────────────────────────────────────────────

    @app.post("/api/tasks")
    def create_task(
        req: TaskCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        sdate = _validate_date(req.scheduled_date) if req.scheduled_date else ""
        ddate = _validate_date(req.due_date) if req.due_date else ""
        try:
            task = db.create_task(
                user["id"],
                title=req.title,
                notes=req.notes,
                tier=req.tier,
                tag=req.tag,
                effort=req.effort,
                est_minutes=req.est_minutes,
                due_date=ddate,
                scheduled_date=sdate,
                time_slot=req.time_slot,
                status=req.status,
                parent_id=req.parent_id,
                client_id=req.client_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"task": task}

    @app.patch("/api/tasks/{task_id}")
    def patch_task(
        task_id: str,
        req: TaskPatchRequest,
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        updates = req.model_dump(exclude_none=True)
        if "scheduled_date" in updates and updates["scheduled_date"]:
            updates["scheduled_date"] = _validate_date(updates["scheduled_date"])
        if "due_date" in updates and updates["due_date"]:
            updates["due_date"] = _validate_date(updates["due_date"])
        today_iso = _user_today(request, user["id"])
        task = db.update_task(user["id"], task_id, updates, today_iso=today_iso)
        if not task:
            raise HTTPException(status_code=404, detail="Task not found.")
        return {"task": task}

    @app.delete("/api/tasks/{task_id}")
    def delete_task(task_id: str, user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        if not db.delete_task(user["id"], task_id):
            raise HTTPException(status_code=404, detail="Task not found.")
        return {"ok": True}

    @app.post("/api/tasks/extract")
    async def extract_task(
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        _check_usage_budget(user)
        content_type = (request.headers.get("content-type") or "").lower()
        text = ""
        today = ""
        media_bytes: bytes | None = None
        mime_type = ""
        filename = ""

        if "application/json" in content_type or not content_type:
            try:
                raw_body = await request.json()
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Invalid JSON request body.") from exc
            if not isinstance(raw_body, dict):
                raise HTTPException(status_code=400, detail="Expected a JSON object.")
            text = str(raw_body.get("text") or "")
            today = str(raw_body.get("today") or "")
        elif "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
            fields, uploaded = await _parse_form_or_multipart(request)
            text = (fields.get("text") or [""])[0]
            today = (fields.get("today") or [""])[0]
            if uploaded is not None:
                raw, up_ct, up_name = uploaded
                if not raw:
                    raise HTTPException(status_code=400, detail="Uploaded file is empty.")
                media_bytes = raw
                mime_type = up_ct
                filename = up_name
        else:
            raise HTTPException(
                status_code=415,
                detail="Unsupported Content-Type. Send application/json or multipart/form-data.",
            )

        clean_text = (text or "").strip()
        if not clean_text and not media_bytes:
            raise HTTPException(
                status_code=400,
                detail="Provide task text or attach an image/PDF to extract.",
            )

        today_iso = _validate_date(today) if today.strip() else _user_today(request, user["id"])
        profile = db.get_profile(user["id"])

        try:
            extracted = await asyncio.to_thread(
                extract_task_fields,
                cfg,
                text=clean_text,
                media_bytes=media_bytes,
                mime_type=mime_type,
                filename=filename,
                today_iso=today_iso,
                available_tags=profile.get("tags") or [],
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        return {"ok": True, "task": extracted, "fields": extracted, **extracted}

    @app.post("/api/tasks/reorder")
    def reorder_tasks(
        req: TaskReorderRequest,
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        sdate = _validate_date(req.scheduled_date) if req.scheduled_date else ""
        today_iso = _user_today(request, user["id"])
        updated = db.reorder_tasks(
            user["id"],
            scheduled_date=sdate,
            ordered_ids=req.ordered_ids,
            time_slot=req.time_slot,
            today_iso=today_iso,
        )
        return {"ok": True, "tasks": updated}

    @app.post("/api/tasks/rollover")
    def rollover_tasks(
        req: TaskRolloverRequest,
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        today_iso = _user_today(request, user["id"])
        target = ""
        if req.action == "today":
            target = today_iso
        elif req.action == "tomorrow":
            target = (date.fromisoformat(today_iso) + timedelta(days=1)).isoformat()
        elif req.action == "date":
            target = _validate_date(req.target_date)
            if not target:
                raise HTTPException(status_code=400, detail="target_date is required for action='date'.")
        updated = db.rollover_tasks(
            user["id"],
            task_ids=req.task_ids,
            action=req.action,
            target_date=target,
            today_iso=today_iso,
        )
        return {"ok": True, "tasks": updated}

    @app.post("/api/tasks/{task_id}/split")
    def split_task(
        task_id: str,
        req: TaskSplitRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        created = db.split_task(
            user["id"],
            task_id,
            req.chunks,
            replace_original=req.replace_original,
        )
        if not created:
            raise HTTPException(status_code=404, detail="Task not found or no valid chunks provided.")
        return {"ok": True, "tasks": created}

    # ── Guided Planning Flow ─────────────────────────────────────────────────

    @app.get("/api/plan/active")
    def get_active_plan(
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        today_iso = _user_today(request, user["id"])
        session = db.get_active_planning_session(user["id"])
        return {"today": today_iso, "session": session}

    @app.post("/api/plan/sessions")
    def create_plan_session(
        req: PlanSessionCreateRequest,
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        today_iso = _user_today(request, user["id"])
        h_start = _validate_date(req.horizon_start) if req.horizon_start else today_iso
        session = db.create_planning_session(
            user["id"],
            horizon_start=h_start,
            horizon_days=req.horizon_days,
            brain_dump=req.brain_dump,
            state={"day_overrides": req.day_overrides, "tasks": [], "day_hints": []},
        )
        caps, existing_load, _ = _horizon_capacities_and_load(
            user["id"],
            horizon_start=session["horizon_start"],
            horizon_days=session["horizon_days"],
            day_overrides=req.day_overrides,
        )
        return {"session": session, "day_capacities": caps, "existing_day_load": existing_load}

    @app.patch("/api/plan/sessions/{session_id}")
    def patch_plan_session(
        session_id: str,
        req: PlanSessionPatchRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        updates = req.model_dump(exclude_none=True)
        if "horizon_start" in updates and updates["horizon_start"]:
            updates["horizon_start"] = _validate_date(updates["horizon_start"])
        session = db.update_planning_session(user["id"], session_id, updates)
        if not session:
            raise HTTPException(status_code=404, detail="Planning session not found.")
        return {"session": session}

    @app.post("/api/plan/sessions/{session_id}/parse")
    async def parse_plan_dump(
        session_id: str,
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        session = db.get_planning_session(uid, session_id)
        if not session:
            raise HTTPException(status_code=404, detail="Planning session not found.")

        content_type = (request.headers.get("content-type") or "").lower()
        brain_dump = ""
        include_backlog_ids: list[str] = []
        media_bytes: bytes | None = None
        mime_type = ""
        filename = ""

        if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
            fields, uploaded = await _parse_form_or_multipart(request)
            for key in ("brain_dump", "text", "raw_dump"):
                vals = fields.get(key) or []
                if vals and vals[0].strip():
                    brain_dump = vals[0]
                    break
            include_backlog_ids = _parse_backlog_ids_list(fields.get("include_backlog_ids") or [])
            if uploaded is not None:
                raw, up_ct, up_name = uploaded
                if not raw:
                    raise HTTPException(status_code=400, detail="Uploaded file is empty.")
                media_bytes = raw
                mime_type = up_ct
                filename = up_name
        else:
            try:
                raw_body = await request.json()
            except Exception as exc:
                raise HTTPException(status_code=400, detail="Invalid JSON request body.") from exc
            if not isinstance(raw_body, dict):
                raise HTTPException(status_code=400, detail="Expected a JSON object.")
            try:
                req = PlanParseRequest.model_validate(raw_body)
            except ValidationError as exc:
                raise HTTPException(status_code=422, detail=exc.errors()) from exc
            brain_dump = req.brain_dump
            include_backlog_ids = list(req.include_backlog_ids)

        today_iso = _user_today(request, uid)
        profile = db.get_profile(uid)
        day_overrides = (session.get("state") or {}).get("day_overrides") or {}
        caps, _, _ = _horizon_capacities_and_load(
            uid,
            horizon_start=session["horizon_start"],
            horizon_days=session["horizon_days"],
            day_overrides=day_overrides,
        )
        horizon_dates = [c["date"] for c in caps]

        try:
            parsed, usage = await asyncio.to_thread(
                parse_brain_dump,
                cfg,
                dump_text=brain_dump,
                today_iso=today_iso,
                horizon_dates=horizon_dates,
                day_capacities=caps,
                available_tags=profile.get("tags") or [],
                media_bytes=media_bytes,
                mime_type=mime_type,
                filename=filename,
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        if usage:
            db.record_usage(uid, workflow="guided_parse", model="gemini-4-neon", usage=usage)

        tasks_out = list(parsed.get("tasks") or [])
        if include_backlog_ids:
            backlog_by_id = {t["id"]: t for t in db.list_tasks(uid, statuses=("todo",), scheduled_date="")}
            for bid in include_backlog_ids:
                bt = backlog_by_id.get(bid)
                if not bt:
                    continue
                tasks_out.append(
                    {
                        "draft_id": f"bl_{bt['id']}",
                        "existing_task_id": bt["id"],
                        "title": bt["title"],
                        "tier": bt["tier"],
                        "tag": bt["tag"],
                        "effort": bt["effort"],
                        "est_minutes": bt["est_minutes"],
                        "due_date": bt["due_date"],
                        "preferred_date": "",
                        "preferred_slot": bt["time_slot"] or "anytime",
                        "estimate_note": "Pulled in from Backlog",
                        "split_suggestion": [],
                        "included": True,
                        "source": "backlog",
                    }
                )

        updated = db.update_planning_session(
            uid,
            session_id,
            {
                "current_step": 2,
                "brain_dump": brain_dump,
                "state": {
                    "tasks": tasks_out,
                    "day_hints": parsed.get("day_hints") or [],
                },
            },
        )
        return {
            "session": updated,
            "tasks": tasks_out,
            "day_hints": parsed.get("day_hints") or [],
            "used_ai": bool(parsed.get("used_ai")),
        }

    @app.post("/api/plan/sessions/{session_id}/reality-check")
    def plan_reality_check(
        session_id: str,
        req: PlanRealityCheckRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        session = db.get_planning_session(uid, session_id)
        if not session:
            raise HTTPException(status_code=404, detail="Planning session not found.")
        state = session.get("state") or {}
        day_overrides = req.day_overrides or state.get("day_overrides") or {}
        tasks = req.tasks if req.tasks else (state.get("tasks") or [])
        caps, existing_load, _ = _horizon_capacities_and_load(
            uid,
            horizon_start=session["horizon_start"],
            horizon_days=session["horizon_days"],
            day_overrides=day_overrides,
        )
        analysis = analyze_horizon(caps, tasks, existing_day_load=existing_load)
        note, usage = generate_reality_check(cfg, analysis=analysis, tasks=tasks)
        if usage:
            db.record_usage(uid, workflow="guided_reality_check", model="gemini-4-neon", usage=usage)
        updated = db.update_planning_session(
            uid,
            session_id,
            {
                "current_step": 3,
                "state": {
                    "tasks": tasks,
                    "day_overrides": day_overrides,
                    "analysis": analysis,
                    "reality_note": note,
                },
            },
        )
        return {"session": updated, "analysis": analysis, "reality_note": note}

    @app.post("/api/plan/sessions/{session_id}/draft")
    def plan_draft(
        session_id: str,
        req: PlanDraftRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        session = db.get_planning_session(uid, session_id)
        if not session:
            raise HTTPException(status_code=404, detail="Planning session not found.")
        state = session.get("state") or {}
        day_overrides = req.day_overrides or state.get("day_overrides") or {}
        tasks = req.tasks if req.tasks else (state.get("tasks") or [])
        caps, existing_load, existing_deep = _horizon_capacities_and_load(
            uid,
            horizon_start=session["horizon_start"],
            horizon_days=session["horizon_days"],
            day_overrides=day_overrides,
        )
        packed = pack_tasks_into_days(
            tasks,
            caps,
            existing_day_load=existing_load,
            existing_deep_count=existing_deep,
        )
        plan_note, usage = generate_plan_note(cfg, packed=packed)
        if usage:
            db.record_usage(uid, workflow="guided_draft", model="gemini-4-neon", usage=usage)
        updated = db.update_planning_session(
            uid,
            session_id,
            {
                "current_step": 4,
                "state": {
                    "tasks": tasks,
                    "day_overrides": day_overrides,
                    "draft": packed,
                    "plan_note": plan_note,
                },
            },
        )
        return {"session": updated, "draft": packed, "plan_note": plan_note}

    @app.post("/api/plan/sessions/{session_id}/apply")
    def plan_apply(
        session_id: str,
        req: PlanApplyRequest,
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        session = db.get_planning_session(uid, session_id)
        if not session:
            raise HTTPException(status_code=404, detail="Planning session not found.")
        today_iso = _user_today(request, uid)
        state = session.get("state") or {}
        day_overrides = req.day_overrides or state.get("day_overrides") or {}
        for d_iso, ov in day_overrides.items():
            if not DATE_RE.match(str(d_iso)) or not isinstance(ov, dict):
                continue
            db.upsert_day_setting(
                uid,
                d_iso,
                available_mins=ov.get("available_mins") if ov.get("available_mins") is not None else None,
                energy=ov.get("energy"),
                anchors=ov.get("anchors") if isinstance(ov.get("anchors"), list) else None,
                note=ov.get("note"),
            )

        items = req.tasks
        if not items:
            draft = state.get("draft") or {}
            items = list(draft.get("placed") or []) + list(draft.get("overflow") or [])

        created_tasks: list[dict[str, Any]] = []
        updated_tasks: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict) or not item.get("included", True):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            sdate = _validate_date(str(item.get("scheduled_date") or "")) if item.get("scheduled_date") else ""
            ddate = _validate_date(str(item.get("due_date") or "")) if item.get("due_date") else ""
            existing_id = str(item.get("existing_task_id") or "").strip()
            if existing_id and db.get_task(uid, existing_id):
                upd = db.update_task(
                    uid,
                    existing_id,
                    {
                        "title": title,
                        "tier": item.get("tier") or "should",
                        "tag": item.get("tag") or "",
                        "effort": item.get("effort") or "medium",
                        "est_minutes": item.get("est_minutes") or 30,
                        "due_date": ddate,
                        "scheduled_date": sdate,
                        "time_slot": item.get("time_slot") or "anytime",
                    },
                    today_iso=today_iso,
                    count_rollover=False,
                )
                if upd:
                    updated_tasks.append(upd)
            else:
                created_tasks.append(
                    db.create_task(
                        uid,
                        title=title,
                        notes=str(item.get("notes") or ""),
                        tier=str(item.get("tier") or "should"),
                        tag=str(item.get("tag") or ""),
                        effort=str(item.get("effort") or "medium"),
                        est_minutes=int(item.get("est_minutes") or 30),
                        due_date=ddate,
                        scheduled_date=sdate,
                        time_slot=str(item.get("time_slot") or "anytime"),
                    )
                )

        db.update_planning_session(uid, session_id, {"status": "applied"})
        return {
            "ok": True,
            "created_count": len(created_tasks),
            "updated_count": len(updated_tasks),
            "tasks": created_tasks + updated_tasks,
        }

    # ── Export ───────────────────────────────────────────────────────────────

    @app.get("/api/export")
    def export_data(
        format: str = Query(default="json"),
        user: dict[str, Any] = Depends(_current_user),
    ) -> JSONResponse:
        if format != "json":
            raise HTTPException(status_code=400, detail="Only format=json is supported.")
        data = db.export_user_data(user["id"])
        return JSONResponse(
            content=data,
            headers={"Content-Disposition": 'attachment; filename="schedule-export.json"'},
        )

    # ── AI Advisor ───────────────────────────────────────────────────────────

    @app.get("/api/advisor/threads")
    def list_advisor_threads(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {"threads": db.list_threads(user["id"])}

    @app.post("/api/advisor/threads")
    def create_advisor_thread(
        req: AdvisorThreadCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        thread = db.create_thread(user["id"], title=req.title)
        return {"thread": db.get_thread(user["id"], thread["id"])}

    @app.get("/api/advisor/threads/{thread_id}")
    def get_advisor_thread(thread_id: str, user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        thread = db.get_thread(user["id"], thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail="Advisor thread not found.")
        return {"thread": thread}

    @app.delete("/api/advisor/threads/{thread_id}")
    def delete_advisor_thread(thread_id: str, user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        if not db.delete_thread(user["id"], thread_id):
            raise HTTPException(status_code=404, detail="Advisor thread not found.")
        return {"ok": True}

    @app.post("/api/advisor/threads/{thread_id}/cancel")
    async def cancel_advisor_turn(thread_id: str, user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        scope_key = f"{user['id']}:{thread_id}"
        cancelled = await runner.cancel(scope_key)
        return {"ok": True, "cancelled": cancelled}

    @app.post("/api/advisor/threads/{thread_id}/messages")
    async def send_advisor_message(
        thread_id: str,
        req: AdvisorMessageRequest,
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> StreamingResponse:
        uid = user["id"]
        _check_usage_budget(user)
        th = db.get_thread(uid, thread_id)
        if not th:
            raise HTTPException(status_code=404, detail="Advisor thread not found.")

        scope_key = f"{uid}:{thread_id}"
        if runner.is_running(scope_key):
            raise HTTPException(status_code=409, detail="An advisor turn is already running in this thread.")

        today_iso = _user_today(request, uid)
        board = _build_board_payload(uid, today_iso=today_iso, start_iso=today_iso, days=7)

        user_msg = db.add_message(uid, thread_id, role="user", content=req.message.strip())
        if len(th.get("messages") or []) == 0:
            short_title = req.message.strip().splitlines()[0][:64]
            db.update_thread(uid, thread_id, title=short_title)

        workspace_dir = cfg.user_workspace_dir(uid)
        snapshot_path = workspace_dir / "schedule_snapshot.json"
        snapshot_path.write_text(json.dumps(board, ensure_ascii=False, indent=2), encoding="utf-8")

        custom_prompt = "" if isinstance(runner, ScheduleAgentRunner) else load_custom_prompt(cfg.data_dir / "custom_prompt.md")
        is_followup = bool(th.get("conversation_id"))
        prompt = build_advisor_prompt(
            user_message=req.message,
            today_iso=today_iso,
            profile=board["profile"],
            active_preset=board["active_preset"],
            days_board=board["days"],
            carryover=board["carryover"],
            backlog=board["backlog"],
            is_followup=is_followup,
            custom_prompt=custom_prompt,
        )

        role = user["role"]
        default_model = cfg.admin_default_model if role == "admin" else cfg.member_default_model
        effort = cfg.admin_default_effort if role == "admin" else cfg.member_default_effort
        model = cfg.resolve_auto_model(role, "chat") if default_model == "auto" else default_model
        auth_mode = runner.auth_mode_for_role(role)
        turn_id = new_id("trn")

        async def _stream() -> AsyncIterator[str]:
            yield format_sse_event({"type": "user_message", "message": user_msg})
            if hasattr(runner, "stream_turn"):
                try:
                    async for ev in runner.stream_turn(
                        user_id=uid,
                        user_role=role,
                        scope_id=scope_key,
                        workspace_dir=workspace_dir,
                        prompt=prompt,
                        conversation_id=str(th.get("conversation_id") or ""),
                        model=model,
                        effort=effort,
                        active_tab=req.active_tab or "today",
                    ):
                        ev_type = ev.get("type")
                        if ev_type == "proposals":
                            continue
                        if ev_type == "done":
                            if ev.get("cancelled"):
                                yield format_sse_event(
                                    {
                                        "type": "cancelled",
                                        "content": str(ev.get("clean_text") or "").strip(),
                                        "duration_seconds": ev.get("duration_seconds", 0),
                                    }
                                )
                                continue
                            clean_md = str(ev.get("clean_text") or ev.get("content") or "")
                            raw_proposals = list(ev.get("proposals") or [])
                            malformed = list(ev.get("malformed") or [])
                            steps = list(ev.get("steps") or [])
                            final_model = str(ev.get("model") or model)
                            msg = db.add_message(
                                uid,
                                thread_id,
                                role="assistant",
                                content=clean_md,
                                steps=steps,
                                model=final_model,
                            )
                            if ev.get("conversation_id"):
                                db.update_thread(uid, thread_id, conversation_id=str(ev["conversation_id"]))
                            saved_props = (
                                db.create_proposals(uid, thread_id, msg["id"], raw_proposals) if raw_proposals else []
                            )
                            db.record_usage(
                                uid,
                                workflow="advisor_chat",
                                model=final_model,
                                auth_mode=str(ev.get("auth_mode") or auth_mode),
                                usage=ev.get("usage"),
                            )
                            yield format_sse_event(
                                {
                                    **ev,
                                    "type": "done",
                                    "message": msg,
                                    "proposals": saved_props,
                                    "malformed": malformed,
                                    "model": final_model,
                                    "steps": steps,
                                    "duration_seconds": ev.get("duration_seconds", 0),
                                }
                            )
                        else:
                            yield format_sse_event(ev)
                except Exception as exc:
                    yield format_sse_event({"type": "error", "error": str(exc), "message": str(exc)})
                return

            sanitizer = StreamingProposalSanitizer(PROPOSAL_FENCE_TAG)
            async for ev in runner.run_turn(
                scope_key=scope_key,
                turn_id=turn_id,
                user_id=uid,
                user_role=role,
                workspace_dir=workspace_dir,
                prompt=prompt,
                conversation_id=str(th.get("conversation_id") or ""),
                model=model,
                effort=effort,
                active_tab=req.active_tab,
            ):
                if ev["type"] == "delta":
                    safe_content, prop_ev = sanitizer.feed_snapshot(ev.get("content") or "")
                    yield format_sse_event({"type": "delta", "content": safe_content})
                    if prop_ev:
                        yield format_sse_event({"type": "proposal_building", **prop_ev})
                elif ev["type"] == "cancelled":
                    safe_partial, _ = sanitizer.feed_snapshot(ev.get("content") or "")
                    yield format_sse_event(
                        {
                            "type": "cancelled",
                            "content": safe_partial.strip(),
                            "duration_seconds": ev.get("duration_seconds", 0),
                        }
                    )
                elif ev["type"] == "done":
                    clean_md, raw_proposals, malformed = extract_proposals_with_malformed(
                        ev.get("content") or "",
                        fence_tag=PROPOSAL_FENCE_TAG,
                    )
                    final_model = str(ev.get("model") or model)
                    msg = db.add_message(
                        uid,
                        thread_id,
                        role="assistant",
                        content=clean_md,
                        steps=ev.get("steps") or [],
                        model=final_model,
                    )
                    db.update_thread(uid, thread_id, conversation_id=str(ev.get("conversation_id") or ""))
                    saved_props = (
                        db.create_proposals(uid, thread_id, msg["id"], raw_proposals) if raw_proposals else []
                    )
                    db.record_usage(
                        uid,
                        workflow="advisor_chat",
                        model=final_model,
                        auth_mode=str(ev.get("auth_mode") or auth_mode),
                        usage=ev.get("usage"),
                    )
                    yield format_sse_event(
                        {
                            "type": "done",
                            "message": msg,
                            "proposals": saved_props,
                            "malformed": malformed,
                            "model": final_model,
                            "steps": ev.get("steps") or [],
                            "duration_seconds": ev.get("duration_seconds", 0),
                        }
                    )
                else:
                    yield format_sse_event(ev)

        return StreamingResponse(
            _stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def _load_proposal(uid: str, proposal_id: str) -> dict[str, Any] | None:
        pid = (proposal_id or "").strip()
        if not pid:
            return None
        found = db.get_proposal(uid, pid)
        if found is not None:
            return found
        cached = applied_proposals_cache.get((uid, pid))
        return dict(cached) if cached is not None else None

    def _persist_proposal(
        uid: str,
        envelope: dict[str, Any],
        applied_result: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        pid = str(envelope.get("id") or "").strip()
        saved = db.save_proposal_envelope(uid, pid, envelope, applied_result=applied_result) if pid else None
        out = saved if saved is not None else dict(envelope)
        if pid:
            applied_proposals_cache[(uid, pid)] = dict(out)
            if len(applied_proposals_cache) > 400:
                applied_proposals_cache.pop(next(iter(applied_proposals_cache)), None)
        return out

    @app.post("/api/advisor/proposals/batch-apply")
    def batch_apply_proposals(
        req: BatchApplyProposalsRequest,
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        targets: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for pid in req.proposal_ids:
            clean_pid = str(pid or "").strip()
            if not clean_pid or clean_pid in seen_ids:
                continue
            stored = _load_proposal(uid, clean_pid)
            if stored is not None:
                targets.append(stored)
                seen_ids.add(clean_pid)
        for raw_prop in req.proposals:
            if not isinstance(raw_prop, dict):
                continue
            pid = str(raw_prop.get("id") or "").strip()
            if pid and pid in seen_ids:
                continue
            stored = _load_proposal(uid, pid) if pid else None
            targets.append(stored if stored is not None else raw_prop)
            if pid:
                seen_ids.add(pid)

        if not targets:
            raise HTTPException(status_code=400, detail="No proposals provided to apply.")

        today_iso = _user_today(request, uid)
        ctx = ScheduleProposalContext(user_id=uid, db=db, today_iso=today_iso)
        batch_res = proposal_registry.apply_batch(targets, context=ctx)
        persisted_applied: list[dict[str, Any]] = []
        for prop in batch_res.get("applied") or []:
            if isinstance(prop, dict):
                persisted_applied.append(_persist_proposal(uid, prop))
        batch_res["applied"] = persisted_applied
        for prop in batch_res.get("failed") or []:
            if isinstance(prop, dict) and prop.get("id"):
                _persist_proposal(uid, prop)
        return batch_res

    @app.post("/api/advisor/proposals/dismiss")
    def dismiss_proposals(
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
            stored = _load_proposal(uid, pid)
            if stored is None or stored.get("status") != "pending":
                continue
            res = proposal_registry.dismiss_one(stored, reason=req.reason)
            updated = _persist_proposal(uid, res["proposal"])
            dismissed.append(updated)
        return {"ok": True, "dismissed": dismissed, "count": len(dismissed)}

    @app.post("/api/advisor/proposals/{proposal_id}/apply")
    def apply_proposal(
        proposal_id: str,
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        prop = _load_proposal(uid, proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        if prop["status"] == "applied":
            return {
                "ok": True,
                "proposal": prop,
                "result": prop.get("applied_result", {}),
                "summary": prop.get("summary", ""),
                "undoable": bool((prop.get("meta") or {}).get("undoable")),
                "refresh_hints": ["board"],
            }

        today_iso = _user_today(request, uid)
        ctx = ScheduleProposalContext(user_id=uid, db=db, today_iso=today_iso)
        try:
            res = proposal_registry.apply_one(prop, context=ctx, raise_on_error=True)
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        result_data = dict(res.get("data") or {})
        saved = _persist_proposal(uid, res["proposal"], applied_result=result_data)
        return {
            "ok": True,
            "proposal": saved,
            "result": result_data,
            "summary": res.get("summary", ""),
            "undoable": bool(res.get("undoable")),
            "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
            "refresh_hints": list(res.get("refresh_hints") or ["board"]),
        }

    @app.post("/api/advisor/proposals/{proposal_id}/dismiss")
    def dismiss_proposal(
        proposal_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        stored = _load_proposal(uid, proposal_id)
        if not stored:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        res = proposal_registry.dismiss_one(stored)
        saved = _persist_proposal(uid, res["proposal"])
        return {"ok": True, "proposal": saved}

    @app.post("/api/advisor/proposals/{proposal_id}/undo")
    def undo_proposal(
        proposal_id: str,
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        stored = _load_proposal(uid, proposal_id)
        if not stored:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        today_iso = _user_today(request, uid)
        ctx = ScheduleProposalContext(user_id=uid, db=db, today_iso=today_iso)
        try:
            res = proposal_registry.undo_applied(stored, context=ctx)
        except ProposalUndoExpiredError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        saved = _persist_proposal(uid, res["proposal"])
        return {
            "ok": True,
            "proposal": saved,
            "summary": res.get("summary", ""),
            "refresh_hints": list(res.get("refresh_hints") or ["board"]),
            "data": dict(res.get("data") or {}),
        }

    return app
