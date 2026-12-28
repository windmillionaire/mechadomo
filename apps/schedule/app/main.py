from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from app.agent_runner import DockerCoachRunner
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
from app.prompts import StreamingProposalSanitizer, build_advisor_prompt, extract_proposals_from_response
from app.tz import resolve_request_tz, today_iso_in_tz, validate_tz
from toolbox_core.auth import healthz_response, install_origin_csrf_middleware, is_dev_bypass_allowed
from toolbox_core.config import touch_activity
from toolbox_core.gemini_extract import ExtractionError
from toolbox_core.overrides import load_custom_prompt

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


def _parse_backlog_ids_form(form: Any) -> list[str]:
    ids: list[str] = []
    raw_items = form.getlist("include_backlog_ids") if hasattr(form, "getlist") else []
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


def _sse_event(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _resolve_task_id(tasks: list[dict[str, Any]], raw: Any) -> str:
    if isinstance(raw, str):
        val = raw.strip()
        if any(t["id"] == val for t in tasks):
            return val
        low = val.lower()
        for t in tasks:
            if t["title"].strip().lower() == low:
                return t["id"]
        return ""
    if isinstance(raw, dict):
        tid = str(raw.get("task_id") or raw.get("id") or "").strip()
        if tid and any(t["id"] == tid for t in tasks):
            return tid
        title = str(raw.get("task_title") or raw.get("title") or "").strip().lower()
        if title:
            for t in tasks:
                if t["title"].strip().lower() == title:
                    return t["id"]
            for t in tasks:
                if title in t["title"].strip().lower():
                    return t["id"]
    return ""


def create_schedule_app(
    settings: Settings | None = None,
    *,
    coach_runner: DockerCoachRunner | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    db = ScheduleDB(cfg.db_path)
    signer = TokenSigner(cfg.app_secret_key)
    runner = coach_runner or DockerCoachRunner(cfg)

    app = FastAPI(title="Schedule", version="0.1.0")
    install_origin_csrf_middleware(app, get_allowed_origins=lambda: [cfg.app_origin])

    static_dir = Path(__file__).resolve().parent / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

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

    # ── Static & Health ──────────────────────────────────────────────────────

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        return healthz_response("schedule", cfg.wake_origin)

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(static_dir / "index.html")

    @app.get("/manifest.json")
    def manifest() -> FileResponse:
        return FileResponse(static_dir / "manifest.json", media_type="application/manifest+json")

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
        dev_enabled = is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies)
        token = request.cookies.get(signer.cookie_name)
        user = None
        if token:
            try:
                payload = signer.verify(token)
                candidate = db.get_user(str(payload.get("uid") or ""))
                if candidate and cfg.role_for_email(candidate["email"]):
                    role = cfg.role_for_email(candidate["email"]) or candidate["role"]
                    if role != candidate["role"]:
                        candidate = db.upsert_user(candidate["email"], candidate["name"], candidate["picture"], role)
                    user = candidate
            except AuthError:
                user = None

        if not user:
            return {
                "authenticated": False,
                "google_client_id": cfg.google_oauth_client_id,
                "dev_bypass": dev_enabled,
                "sentry_dsn": cfg.sentry_frontend_dsn,
                "sentry_environment": cfg.sentry_environment,
                "sentry_release": cfg.sentry_release,
            }

        touch_activity(cfg.activity_touch_path)
        suite_payload = get_suite_apps_for_user(
            user["email"],
            cfg.allowlist_file,
            cfg.wake_origin,
            "schedule",
            base_domain=cfg.base_domain,
            user_role=user["role"],
            root_dir=cfg.root_dir,
        )
        return {
            "authenticated": True,
            "user": {
                "id": user["id"],
                "email": user["email"],
                "name": user["name"],
                "picture": user["picture"],
                "role": user["role"],
            },
            "profile": db.get_profile(user["id"]),
            "suite": suite_payload,
            "google_client_id": cfg.google_oauth_client_id,
            "dev_bypass": dev_enabled,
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
        text: str = Form(default=""),
        today: str = Form(default=""),
        file: UploadFile | None = File(default=None),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        _check_usage_budget(user)
        media_bytes: bytes | None = None
        mime_type = ""
        filename = ""
        if file is not None and (file.filename or file.content_type):
            raw = await file.read()
            if not raw:
                raise HTTPException(status_code=400, detail="Uploaded file is empty.")
            media_bytes = raw
            mime_type = file.content_type or ""
            filename = file.filename or ""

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

        return {"ok": True, "task": extracted, **extracted}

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

        if "multipart/form-data" in content_type:
            form = await request.form()
            for key in ("brain_dump", "text", "raw_dump"):
                val = form.get(key)
                if isinstance(val, str) and val.strip():
                    brain_dump = val
                    break
            include_backlog_ids = _parse_backlog_ids_form(form)
            upload = form.get("file")
            if upload is not None and hasattr(upload, "read"):
                up_name = getattr(upload, "filename", "") or ""
                up_ct = getattr(upload, "content_type", "") or ""
                if up_name or up_ct:
                    raw = await upload.read()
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

        custom_prompt = load_custom_prompt(cfg.data_dir / "custom_prompt.md")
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

        async def _stream():
            yield _sse_event({"type": "user_message", "message": user_msg})
            sanitizer = StreamingProposalSanitizer("schedule-proposal")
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
                        db.create_proposals(uid, thread_id, msg["id"], raw_proposals) if raw_proposals else []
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
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        prop = db.get_proposal(uid, proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        if prop["status"] == "applied":
            return {"ok": True, "proposal": prop, "result": prop.get("applied_result", {})}

        today_iso = _user_today(request, uid)
        action = prop["action_type"]
        payload = prop.get("payload") or {}
        result: dict[str, Any] = {}

        if action == "add_tasks":
            raw_tasks = payload.get("tasks") if isinstance(payload.get("tasks"), list) else []
            created = []
            for item in raw_tasks:
                if not isinstance(item, dict) or not str(item.get("title") or "").strip():
                    continue
                sdate = _validate_date(str(item.get("scheduled_date") or "")) if item.get("scheduled_date") else ""
                ddate = _validate_date(str(item.get("due_date") or "")) if item.get("due_date") else ""
                created.append(
                    db.create_task(
                        uid,
                        title=str(item["title"]),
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
            if not created:
                raise HTTPException(status_code=400, detail="No valid tasks found in proposal.")
            result = {"added_count": len(created), "tasks": created}

        elif action == "break_down_task":
            all_todo = db.list_tasks(uid, statuses=("todo",))
            tid = _resolve_task_id(all_todo, payload)
            chunks = payload.get("chunks") if isinstance(payload.get("chunks"), list) else []
            if not chunks:
                raise HTTPException(status_code=400, detail="Proposal missing chunks.")
            if tid:
                created = db.split_task(
                    uid,
                    tid,
                    chunks,
                    replace_original=bool(payload.get("replace_original", True)),
                )
            else:
                created = []
                for ch in chunks:
                    if isinstance(ch, dict) and str(ch.get("title") or "").strip():
                        sdate = _validate_date(str(ch.get("scheduled_date") or "")) if ch.get("scheduled_date") else ""
                        created.append(
                            db.create_task(
                                uid,
                                title=str(ch["title"]),
                                notes=str(ch.get("notes") or ""),
                                tier=str(ch.get("tier") or "should"),
                                tag=str(ch.get("tag") or ""),
                                effort=str(ch.get("effort") or "medium"),
                                est_minutes=int(ch.get("est_minutes") or 30),
                                scheduled_date=sdate,
                                time_slot=str(ch.get("time_slot") or "anytime"),
                            )
                        )
            if not created:
                raise HTTPException(status_code=400, detail="Could not create breakdown chunks.")
            result = {"source_task_id": tid, "created_count": len(created), "tasks": created}

        elif action == "rebalance_days":
            all_todo = db.list_tasks(uid, statuses=("todo",))
            moves = payload.get("moves") if isinstance(payload.get("moves"), list) else []
            moved = []
            for mv in moves:
                if not isinstance(mv, dict):
                    continue
                tid = _resolve_task_id(all_todo, mv)
                if not tid:
                    continue
                updates: dict[str, Any] = {}
                if "scheduled_date" in mv:
                    updates["scheduled_date"] = _validate_date(str(mv["scheduled_date"])) if mv["scheduled_date"] else ""
                if mv.get("time_slot"):
                    updates["time_slot"] = str(mv["time_slot"])
                if mv.get("est_minutes") is not None:
                    updates["est_minutes"] = int(mv["est_minutes"])
                if mv.get("tier"):
                    updates["tier"] = str(mv["tier"])
                if updates:
                    upd = db.update_task(uid, tid, updates, today_iso=today_iso, count_rollover=False)
                    if upd:
                        moved.append(upd)
            if not moved:
                raise HTTPException(status_code=400, detail="No matching tasks found to rebalance.")
            result = {"moved_count": len(moved), "tasks": moved}

        elif action == "update_day_capacity":
            days_list = payload.get("days") if isinstance(payload.get("days"), list) else []
            updated_days = []
            for d in days_list:
                if not isinstance(d, dict) or not d.get("date"):
                    continue
                d_iso = _validate_date(str(d["date"]))
                updated_days.append(
                    db.upsert_day_setting(
                        uid,
                        d_iso,
                        available_mins=int(d["available_mins"]) if d.get("available_mins") is not None else None,
                        energy=str(d["energy"]) if d.get("energy") else None,
                        anchors=d.get("anchors") if isinstance(d.get("anchors"), list) else None,
                        note=str(d["note"]) if d.get("note") is not None else None,
                    )
                )
            if not updated_days:
                raise HTTPException(status_code=400, detail="No valid day capacity updates found.")
            result = {"updated_days": updated_days}

        elif action == "park_to_backlog":
            all_todo = db.list_tasks(uid, statuses=("todo",))
            raw_items = payload.get("tasks") or payload.get("task_ids") or []
            park_action = "drop" if str(payload.get("action") or "backlog").lower() == "drop" else "backlog"
            ids = [_resolve_task_id(all_todo, item) for item in raw_items]
            valid_ids = [i for i in ids if i]
            if not valid_ids:
                raise HTTPException(status_code=400, detail="No matching tasks found to park.")
            updated = db.rollover_tasks(uid, task_ids=valid_ids, action=park_action, today_iso=today_iso)
            result = {"action": park_action, "updated_count": len(updated), "tasks": updated}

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
