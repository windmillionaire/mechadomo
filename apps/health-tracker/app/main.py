from __future__ import annotations

import asyncio
import base64
import csv
import io
import json
import logging
import re
import threading
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.agent_runner import DockerAgyRunner
from app.analytics import (
    build_daily_series,
    build_doctor_summary,
    build_evening_push_rundown,
    compute_dashboard,
)
from app.auth import SESSION_COOKIE, SESSION_MAX_AGE, AuthError, TokenSigner, verify_google_credential
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import Database, new_id
from app.extractor import GeminiMedExtractor, MedExtractionError
from app.parsers import (
    extract_pdf_text,
    infer_local_datetime,
    now_in_tz,
    parse_quick_local,
    sanitize_parsed_payload,
)
from app.prompts import (
    StreamingProposalSanitizer,
    build_advisor_prompt,
    build_daily_checkin_prompt,
    build_omni_parse_prompt,
    build_weekly_review_prompt,
    extract_proposals_from_response,
)
from app.push_client import PushClientError, WorkerPushClient, subscription_id_for_endpoint
from app.tz import resolve_request_tz, today_in_tz, today_iso_in_tz, validate_tz
from toolbox_core.auth import healthz_response, install_origin_csrf_middleware
from toolbox_core.config import touch_activity
from toolbox_core.gemini_extract import ExtractionError, resolve_media_mime
from toolbox_core.overrides import load_custom_prompt

logger = logging.getLogger("health_tracker.main")

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_UPLOAD_BYTES = 12 * 1024 * 1024
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".heif"}


# ── Pydantic Request Models ───────────────────────────────────────────────────


class GoogleAuthRequest(BaseModel):
    credential: str


class DevLoginRequest(BaseModel):
    email: str = ""


class ProfileUpdateRequest(BaseModel):
    age: int | None = Field(default=None, ge=1, le=120)
    sex: str | None = Field(default=None, max_length=24)
    height_in: float | None = Field(default=None, ge=30, le=96)
    units: str | None = None
    timezone: str | None = Field(default=None, max_length=64)
    target_weight_lb: float | None = Field(default=None, ge=50, le=600)
    target_bp_sys: int | None = Field(default=None, ge=80, le=200)
    target_bp_dia: int | None = Field(default=None, ge=40, le=130)
    target_sleep_hours: float | None = Field(default=None, ge=3.0, le=14.0)
    goals_text: str | None = Field(default=None, max_length=2000)
    health_notes: str | None = Field(default=None, max_length=16000)
    doctor_questions: list[str] | None = None


class EntryCreateRequest(BaseModel):
    entry_type: str = "meal"
    local_date: str = ""
    occurred_at: str = ""
    title: str = Field(..., min_length=1, max_length=200)
    meal_slot: str = ""
    tags: list[str] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)
    confidence: str = "high"
    needs_review: bool = False
    notes: str = ""


class EntryUpdateRequest(BaseModel):
    entry_type: str | None = None
    local_date: str | None = None
    occurred_at: str | None = None
    title: str | None = None
    meal_slot: str | None = None
    tags: list[str] | None = None
    metrics: dict[str, Any] | None = None
    confidence: str | None = None
    needs_review: bool | None = None
    notes: str | None = None


class VitalCreateRequest(BaseModel):
    vital_type: str
    local_date: str = ""
    recorded_at: str = ""
    time_of_day: str = ""
    weight_lb: float | None = None
    body_fat_pct: float | None = None
    systolic: int | None = None
    diastolic: int | None = None
    pulse: int | None = None
    sleep_hours: float | None = None
    sleep_quality: int | None = Field(default=None, ge=1, le=5)
    bedtime: str = ""
    wake_time: str = ""
    awakenings: int | None = None
    hrv_ms: float | None = None
    resting_hr: int | None = None
    energy: int | None = Field(default=None, ge=1, le=5)
    mood: int | None = Field(default=None, ge=1, le=5)
    stress: int | None = Field(default=None, ge=1, le=5)
    needs_review: bool = False
    notes: str = ""


class VitalUpdateRequest(BaseModel):
    local_date: str | None = None
    recorded_at: str | None = None
    time_of_day: str | None = None
    weight_lb: float | None = None
    body_fat_pct: float | None = None
    systolic: int | None = None
    diastolic: int | None = None
    pulse: int | None = None
    sleep_hours: float | None = None
    sleep_quality: int | None = None
    bedtime: str | None = None
    wake_time: str | None = None
    awakenings: int | None = None
    hrv_ms: float | None = None
    resting_hr: int | None = None
    energy: int | None = None
    mood: int | None = None
    stress: int | None = None
    needs_review: bool | None = None
    notes: str | None = None


class MedCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    kind: str = "medication"
    dose: str = ""
    schedule_slot: str = "morning"
    schedule_day: str = ""
    active: bool = True
    started_on: str = ""
    ended_on: str = ""
    change_note: str = ""
    notes: str = ""


class MedUpdateRequest(BaseModel):
    name: str | None = None
    kind: str | None = None
    dose: str | None = None
    schedule_slot: str | None = None
    schedule_day: str | None = None
    active: bool | None = None
    started_on: str | None = None
    ended_on: str | None = None
    change_note: str | None = None
    notes: str | None = None


class MedStackLogRequest(BaseModel):
    schedule_slot: str = "morning"
    schedule_day: str = ""
    local_date: str = ""
    taken_at: str = ""


class MedEventCreateRequest(BaseModel):
    regimen_id: str | None = None
    med_name: str = Field(..., min_length=1, max_length=120)
    dose: str = ""
    schedule_slot: str = "prn"
    local_date: str = ""
    taken_at: str = ""
    status: str = "taken"
    notes: str = ""


class LabCreateRequest(BaseModel):
    test_date: str = ""
    panel_name: str = "General"
    biomarker: str = Field(..., min_length=1, max_length=120)
    value_num: float | None = None
    value_text: str = ""
    unit: str = ""
    ref_low: float | None = None
    ref_high: float | None = None
    flag: str = "normal"
    notes: str = ""


class LabUpdateRequest(BaseModel):
    test_date: str | None = None
    panel_name: str | None = None
    biomarker: str | None = None
    value_num: float | None = None
    value_text: str | None = None
    unit: str | None = None
    ref_low: float | None = None
    ref_high: float | None = None
    flag: str | None = None
    notes: str | None = None


class InterventionCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=140)
    rule_text: str = ""
    hypothesis: str = ""
    status: str = "testing"
    target_metric: str = "sleep_hours"
    target_direction: str = "higher"
    auto_detect_rule: str = ""
    outcome_lag_days: int | None = Field(default=None, ge=0, le=3)
    start_date: str = ""
    planned_end_date: str = ""
    duration_days: int = Field(default=14, ge=3, le=180)
    baseline_days: int = Field(default=14, ge=5, le=60)
    proven_effect_summary: str = ""
    outcome_notes: str = ""


class InterventionUpdateRequest(BaseModel):
    title: str | None = None
    rule_text: str | None = None
    hypothesis: str | None = None
    status: str | None = None
    target_metric: str | None = None
    target_direction: str | None = None
    auto_detect_rule: str | None = None
    outcome_lag_days: int | None = Field(default=None, ge=0, le=3)
    start_date: str | None = None
    planned_end_date: str | None = None
    proven_effect_summary: str | None = None
    outcome_notes: str | None = None


class ProtocolCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=160)
    when_to_use: str = Field(default="", max_length=240)
    body_md: str = Field(default="", max_length=20000)
    tags: list[str] = Field(default_factory=list)
    source: str = Field(default="manual", max_length=40)


class ProtocolUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    when_to_use: str | None = Field(default=None, max_length=240)
    body_md: str | None = Field(default=None, max_length=20000)
    tags: list[str] | None = None


class InterventionCheckinRequest(BaseModel):
    local_date: str = ""
    status: str = "done"  # done | missed | partial | clear
    notes: str = ""


class InterventionGraduateRequest(BaseModel):
    proven_effect_summary: str = ""
    outcome_notes: str = ""


class OfflineQueueItem(BaseModel):
    client_id: str = ""
    text: str = ""
    local_date: str = ""
    occurred_at: str = ""
    image_data_url: str = ""
    image_name: str = ""
    keep_lab_file: bool = False


class BatchSyncRequest(BaseModel):
    items: list[OfflineQueueItem] = Field(default_factory=list, max_length=25)


class ThreadCreateRequest(BaseModel):
    title: str = "Health Advisor"


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=8000)
    model: str = "auto"
    active_tab: str = ""


class DailyCheckinRequest(BaseModel):
    force_new: bool = False
    model: str = "auto"


class PushSubscribeRequest(BaseModel):
    endpoint: str = Field(..., min_length=10, max_length=2048)
    p256dh: str = Field(..., min_length=10, max_length=256)
    auth: str = Field(..., min_length=8, max_length=128)
    device_label: str = Field(default="", max_length=80)


class PushPreferencesRequest(BaseModel):
    enabled: bool | None = None
    evening_enabled: bool | None = None
    evening_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):([0-5]\d)$")
    morning_enabled: bool | None = None
    morning_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):([0-5]\d)$")
    skip_if_done: bool | None = None


class PushUnsubscribeRequest(BaseModel):
    endpoint: str = ""
    sub_id: str = ""


class PushTestRequest(BaseModel):
    sub_id: str = ""


# ── Helpers ───────────────────────────────────────────────────────────────────


def _touch_activity(settings: Settings) -> None:
    touch_activity(settings.activity_touch_path, data_dir=settings.data_dir)


def _set_session_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
        path="/",
    )


def _export_user_workspace(
    db: Database, settings: Settings, user_id: str, *, tz_name: str = "UTC"
) -> tuple[Path, dict[str, Any]]:
    """Export sanitized per-user health data to /workspace for exact Python advisor analytics."""
    ws = settings.user_workspace_dir(user_id)
    profile = db.get_profile(user_id)
    entries = db.list_entries(user_id, limit=1500)
    vitals = db.list_vitals(user_id, limit=2000)
    meds = db.list_meds(user_id)
    med_events = db.list_med_events(user_id, limit=1500)
    labs = db.list_labs(user_id, limit=300)
    interventions = db.list_interventions(user_id)
    checkins = db.list_intervention_checkins(user_id)
    protocols = db.list_protocols(user_id)
    now_local = now_in_tz(tz_name)
    ref_today = now_local.date()
    checkin_thread = db.get_checkin_thread(user_id, ref_today.isoformat())
    checkin_msg_cnt = len(db.list_messages(user_id, checkin_thread["id"])) if checkin_thread else 0

    dashboard = compute_dashboard(
        profile=profile,
        entries=entries,
        vitals=vitals,
        meds=meds,
        med_events=med_events,
        labs=labs,
        interventions=interventions,
        checkins=checkins,
        days=90,
        today=ref_today,
        local_hour=now_local.hour,
        checkin_thread=checkin_thread,
        checkin_thread_msg_count=checkin_msg_cnt,
    )
    dashboard["protocols"] = protocols
    dashboard["effective_timezone"] = tz_name
    daily = build_daily_series(entries, vitals, med_events, days=180, end_date=ref_today)

    # 1. health_daily.csv
    if daily:
        with (ws / "health_daily.csv").open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(daily[0].keys()))
            writer.writeheader()
            writer.writerows(daily)

    # 2. health_entries.csv
    entry_fields = [
        "id",
        "local_date",
        "occurred_at",
        "entry_type",
        "meal_slot",
        "title",
        "tags",
        "kcal",
        "protein_g",
        "fiber_g",
        "sodium_mg",
        "duration_min",
        "active_kcal",
        "caffeine_mg",
        "std_drinks",
        "severity_1_5",
        "confidence",
        "notes",
    ]
    with (ws / "health_entries.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=entry_fields)
        writer.writeheader()
        for e in entries:
            m = e.get("metrics") or {}
            writer.writerow(
                {
                    "id": e["id"],
                    "local_date": e["local_date"],
                    "occurred_at": e["occurred_at"],
                    "entry_type": e["entry_type"],
                    "meal_slot": e.get("meal_slot", ""),
                    "title": e["title"],
                    "tags": ",".join(e.get("tags") or []),
                    "kcal": m.get("kcal", ""),
                    "protein_g": m.get("protein_g", ""),
                    "fiber_g": m.get("fiber_g", ""),
                    "sodium_mg": m.get("sodium_mg", ""),
                    "duration_min": m.get("duration_min", ""),
                    "active_kcal": m.get("active_kcal", ""),
                    "caffeine_mg": m.get("caffeine_mg", ""),
                    "std_drinks": m.get("std_drinks", ""),
                    "severity_1_5": m.get("severity_1_5", ""),
                    "confidence": e.get("confidence", ""),
                    "notes": e.get("notes", ""),
                }
            )

    # 3. vitals.csv
    vital_fields = [
        "id",
        "local_date",
        "recorded_at",
        "vital_type",
        "time_of_day",
        "weight_lb",
        "body_fat_pct",
        "systolic",
        "diastolic",
        "pulse",
        "sleep_hours",
        "sleep_quality",
        "bedtime",
        "wake_time",
        "awakenings",
        "hrv_ms",
        "resting_hr",
        "energy",
        "mood",
        "stress",
        "notes",
    ]
    with (ws / "vitals.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=vital_fields)
        writer.writeheader()
        for v in vitals:
            writer.writerow({k: v.get(k, "") for k in vital_fields})

    # 4. JSON files for interventions, meds/labs, profile
    (ws / "interventions.json").write_text(
        json.dumps(
            {
                "evaluated": dashboard["interventions"],
                "regression_alerts": dashboard["regression_alerts"],
                "checkins": checkins[:600],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (ws / "meds_and_labs.json").write_text(
        json.dumps({"regimen": meds, "recent_med_events": med_events[:300], "labs": labs}, indent=2),
        encoding="utf-8",
    )
    (ws / "protocols.json").write_text(json.dumps(protocols, indent=2), encoding="utf-8")
    exported_profile = {**profile, "effective_timezone": tz_name}
    if not exported_profile.get("timezone"):
        exported_profile["timezone"] = tz_name
    (ws / "profile.json").write_text(json.dumps(exported_profile, indent=2), encoding="utf-8")
    return ws, dashboard


def _check_usage_limits(db: Database, settings: Settings, user: dict[str, Any], auth_mode: str) -> None:
    if auth_mode != "api_key":
        return
    limits = settings.effective_limits()
    user_usage = db.monthly_usage(user["id"])
    app_usage = db.monthly_usage(None)
    if limits["member_monthly_token_limit"] > 0 and user_usage["total_tokens"] >= limits["member_monthly_token_limit"]:
        raise HTTPException(status_code=429, detail="Monthly member AI token limit reached.")
    if limits["member_monthly_usd_limit"] > 0 and user_usage["total_usd"] >= limits["member_monthly_usd_limit"]:
        raise HTTPException(status_code=429, detail="Monthly member AI spend limit reached.")
    if limits["app_monthly_token_limit"] > 0 and app_usage["total_tokens"] >= limits["app_monthly_token_limit"]:
        raise HTTPException(status_code=429, detail="Monthly app AI token limit reached.")
    if limits["app_monthly_usd_limit"] > 0 and app_usage["total_usd"] >= limits["app_monthly_usd_limit"]:
        raise HTTPException(status_code=429, detail="Monthly app AI spend limit reached.")


def _commit_parsed_items(
    db: Database,
    user_id: str,
    parsed: dict[str, Any],
    *,
    batch_id: str = "",
    attachment_name: str = "",
) -> dict[str, list[dict[str, Any]]]:
    created_entries = [db.create_entry(user_id, {**e, "batch_id": batch_id}) for e in parsed.get("entries") or []]
    created_vitals = [db.create_vital(user_id, v) for v in parsed.get("vitals") or []]

    # Link med_events to matching active regimen item if names match
    active_meds = {m["name"].lower(): m for m in db.list_meds(user_id) if m.get("active")}
    created_med_events = []
    for me in parsed.get("med_events") or []:
        match = active_meds.get(str(me.get("med_name") or "").lower())
        if match:
            me = {**me, "regimen_id": match["id"], "dose": me.get("dose") or match["dose"]}
        created_med_events.append(db.log_med_event(user_id, me))

    created_labs = [
        db.upsert_parsed_lab(user_id, {**lb, "attachment_name": attachment_name}) for lb in parsed.get("labs") or []
    ]
    return {
        "entries": created_entries,
        "vitals": created_vitals,
        "med_events": created_med_events,
        "labs": created_labs,
    }


def _sse_event(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


# ── App Factory ───────────────────────────────────────────────────────────────


def create_health_app(
    settings: Settings | None = None,
    runner: DockerAgyRunner | None = None,
    med_extractor: Any = None,
    push_client: Any = None,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    agy = runner or DockerAgyRunner(cfg)
    extractor = med_extractor or GeminiMedExtractor(cfg)
    push = push_client or WorkerPushClient(cfg, app_key="health")

    app = FastAPI(title="Health Tracker", docs_url=None, redoc_url=None)
    app.state.settings = cfg
    app.state.db = db
    app.state.runner = agy
    app.state.med_extractor = extractor
    app.state.push_client = push
    signer = TokenSigner(cfg.app_secret_key)
    install_origin_csrf_middleware(
        app,
        get_allowed_origins=lambda: (cfg.health_origin,),
        exempt_prefixes=("/internal/", "/healthz", "/share-target"),
    )

    def _fire_push_mark_done(uid: str, slot: str, local_date: str) -> None:
        if not push.configured:
            return
        threading.Thread(
            target=push.mark_done_safe,
            kwargs={"user_id": uid, "slot": slot, "local_date": local_date[:10]},
            daemon=True,
        ).start()

    def _compute_live_evening_rundown(uid: str, tz_name: str) -> tuple[str, str]:
        now_local = now_in_tz(tz_name)
        ref_today = now_local.date()
        today_s = ref_today.isoformat()
        profile = db.get_profile(uid)
        checkin_thread = db.get_checkin_thread(uid, today_s)
        checkin_msg_cnt = len(db.list_messages(uid, checkin_thread["id"])) if checkin_thread else 0
        dash = compute_dashboard(
            profile=profile,
            entries=db.list_entries(uid, limit=250),
            vitals=db.list_vitals(uid, limit=250),
            meds=db.list_meds(uid),
            med_events=db.list_med_events(uid, limit=250),
            labs=[],
            interventions=db.list_interventions(uid),
            checkins=db.list_intervention_checkins(uid),
            days=14,
            today=ref_today,
            local_hour=now_local.hour,
            checkin_thread=checkin_thread,
            checkin_thread_msg_count=checkin_msg_cnt,
        )
        return today_s, build_evening_push_rundown(dash)

    def _fire_push_daily_summary(uid: str, tz_name: str) -> None:
        updater = getattr(push, "update_daily_summary_safe", None)
        if not push.configured or not callable(updater):
            return
        if not db.list_push_subscriptions(uid):
            return

        def _worker() -> None:
            try:
                today_s, rundown = _compute_live_evening_rundown(uid, tz_name)
                updater(
                    user_id=uid,
                    slot="evening",
                    local_date=today_s,
                    title="Evening Health Check-In",
                    body=rundown,
                )
            except Exception as exc:
                logger.debug("Push daily-summary computation skipped: %s", exc)

        threading.Thread(target=_worker, daemon=True).start()

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    def _current_user(request: Request) -> dict[str, Any]:
        token = request.cookies.get(SESSION_COOKIE, "")
        if not token:
            raise HTTPException(status_code=401, detail="Not authenticated.")
        data = signer.verify_session(token)
        if not data:
            raise HTTPException(status_code=401, detail="Session expired.")
        user = db.get_user(str(data["uid"]))
        if not user:
            raise HTTPException(status_code=401, detail="User not found.")
        live_role = cfg.role_for_email(user["email"])
        if not live_role and not (cfg.dev_bypass_email and user["email"] == cfg.dev_bypass_email):
            raise HTTPException(status_code=403, detail="Account removed from allowlist.")
        effective_role = live_role or "admin"
        if effective_role != user["role"]:
            user = db.upsert_user(
                email=user["email"],
                name=user["name"],
                picture=user["picture"],
                role=effective_role,
            )
        _touch_activity(cfg)
        return user

    # ── Healthz & Static / PWA Shell ──────────────────────────────────────────

    @app.get("/healthz")
    def healthz() -> Response:
        return healthz_response(wake_origin=cfg.wake_origin)

    @app.get("/", response_class=HTMLResponse)
    def index_page() -> HTMLResponse:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    @app.get("/manifest.json")
    def manifest_json() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "manifest.json",
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/sw.js")
    def service_worker_js() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "sw.js",
            media_type="application/javascript",
            headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
        )

    @app.post("/share-target")
    def share_target_post_fallback() -> Response:
        # Normally intercepted client-side by sw.js so Android image shares work offline & while sleeping.
        # Fallback 303 prevents a 405 if a share lands before the updated Service Worker controls the page.
        return Response(status_code=303, headers={"Location": "/?share_error=sw_not_ready#tab=today"})

    @app.get("/share-target")
    def share_target_get_fallback() -> Response:
        return Response(status_code=303, headers={"Location": "/#tab=today"})

    # ── Auth ──────────────────────────────────────────────────────────────────

    @app.get("/api/auth/me")
    def auth_me(request: Request) -> dict[str, Any]:
        token = request.cookies.get(SESSION_COOKIE, "")
        public_cfg = {
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "dev_bypass_enabled": bool(cfg.dev_bypass_email and not cfg.secure_cookies),
            "wake_origin": cfg.wake_origin,
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
        }
        if not token:
            return {"authenticated": False, "user": None, "config": public_cfg}
        data = signer.verify_session(token)
        if not data:
            return {"authenticated": False, "user": None, "config": public_cfg}
        user = db.get_user(str(data["uid"]))
        if not user:
            return {"authenticated": False, "user": None, "config": public_cfg}
        live_role = cfg.role_for_email(user["email"])
        if not live_role and not (cfg.dev_bypass_email and user["email"] == cfg.dev_bypass_email):
            return {"authenticated": False, "user": None, "config": public_cfg}
        effective_role = live_role or "admin"
        if effective_role != user["role"]:
            user = db.upsert_user(
                email=user["email"], name=user["name"], picture=user["picture"], role=effective_role
            )
        _touch_activity(cfg)
        suite = get_suite_apps_for_user(
            email=user["email"],
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="health",
            base_domain=cfg.base_domain,
            user_role=str(user.get("role") or ""),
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
            "config": public_cfg,
            "suite": suite,
        }

    @app.post("/api/auth/google")
    def auth_google(req: GoogleAuthRequest, response: Response) -> dict[str, Any]:
        try:
            info = verify_google_credential(req.credential, cfg)
        except AuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        user = db.upsert_user(
            email=info["email"], name=info["name"], picture=info["picture"], role=info["role"]
        )
        token = signer.sign_session(user["id"], user["email"], user["role"])
        _set_session_cookie(response, token, cfg)
        _touch_activity(cfg)
        return {"ok": True, "user": user}

    @app.post("/api/auth/dev-login")
    def auth_dev_login(req: DevLoginRequest, response: Response) -> dict[str, Any]:
        if cfg.secure_cookies or not cfg.dev_bypass_email:
            raise HTTPException(status_code=403, detail="Dev bypass login is disabled.")
        email = (req.email or cfg.dev_bypass_email).strip().lower()
        role = cfg.role_for_email(email) or "admin"
        user = db.upsert_user(email=email, name=email.split("@")[0], picture="", role=role)
        token = signer.sign_session(user["id"], user["email"], user["role"])
        _set_session_cookie(response, token, cfg)
        return {"ok": True, "user": user}

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, bool]:
        response.delete_cookie(key=SESSION_COOKIE, path="/")
        return {"ok": True}

    # ── Profile, Sample Data & Dashboard ──────────────────────────────────────

    def _user_tz(request: Request, uid: str, profile: dict[str, Any] | None = None) -> str:
        prof = profile if profile is not None else db.get_profile(uid)
        return resolve_request_tz(request, pinned_tz=prof.get("timezone"))

    @app.get("/api/profile")
    def get_profile(request: Request, user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        prof = db.get_profile(user["id"])
        return {**prof, "effective_timezone": _user_tz(request, user["id"], prof)}

    @app.put("/api/profile")
    def update_profile(
        request: Request,
        req: ProfileUpdateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        updates = req.model_dump(exclude_none=True)
        if "timezone" in updates:
            raw_tz = str(updates["timezone"]).strip()
            if raw_tz == "" or raw_tz.lower() == "auto":
                updates["timezone"] = ""
            else:
                valid_tz = validate_tz(raw_tz)
                if not valid_tz:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Invalid IANA timezone: {raw_tz!r} (leave blank for Auto).",
                    )
                updates["timezone"] = valid_tz
        prof = db.update_profile(user["id"], updates)
        eff_tz = _user_tz(request, user["id"], prof)
        if "timezone" in updates and push.configured:
            subs = db.list_push_subscriptions(user["id"])
            if subs:
                prefs = db.get_push_preferences(user["id"])

                def _resync_tz() -> None:
                    for sub in subs:
                        try:
                            push.sync_subscription(
                                user_id=user["id"], sub=sub, prefs=prefs, timezone=eff_tz
                            )
                        except PushClientError:
                            pass

                threading.Thread(target=_resync_tz, daemon=True).start()
        return {**prof, "effective_timezone": eff_tz}

    @app.post("/api/sample/seed")
    def seed_sample(request: Request, user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        tz = _user_tz(request, user["id"])
        counts = db.seed_sample_data(user["id"], today=today_in_tz(tz))
        return {"ok": True, **counts}

    @app.post("/api/sample/clear")
    def clear_sample(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        removed = db.clear_sample_data(user["id"])
        return {"ok": True, "removed": removed}

    @app.get("/api/dashboard")
    def get_dashboard(
        request: Request,
        days: int = Query(default=30, ge=7, le=365),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        profile = db.get_profile(uid)
        tz = _user_tz(request, uid, profile)
        entries = db.list_entries(uid, limit=1500)
        vitals = db.list_vitals(uid, limit=2000)
        meds = db.list_meds(uid)
        med_events = db.list_med_events(uid, limit=1500)
        labs = db.list_labs(uid, limit=300)
        interventions = db.list_interventions(uid)
        checkins = db.list_intervention_checkins(uid)
        now_local = now_in_tz(tz)
        ref_today = now_local.date()
        checkin_thread = db.get_checkin_thread(uid, ref_today.isoformat())
        checkin_msg_cnt = len(db.list_messages(uid, checkin_thread["id"])) if checkin_thread else 0
        dash = compute_dashboard(
            profile=profile,
            entries=entries,
            vitals=vitals,
            meds=meds,
            med_events=med_events,
            labs=labs,
            interventions=interventions,
            checkins=checkins,
            days=days,
            today=ref_today,
            local_hour=now_local.hour,
            checkin_thread=checkin_thread,
            checkin_thread_msg_count=checkin_msg_cnt,
        )
        dash["profile"] = {**profile, "effective_timezone": tz}
        dash["effective_timezone"] = tz
        dash["protocols"] = db.list_protocols(uid)
        return dash

    @app.get("/api/doctor-summary")
    def get_doctor_summary(
        request: Request,
        days: int = Query(default=90, ge=14, le=365),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        profile = db.get_profile(uid)
        tz = _user_tz(request, uid, profile)
        return build_doctor_summary(
            profile=profile,
            entries=db.list_entries(uid, limit=1500),
            vitals=db.list_vitals(uid, limit=2000),
            meds=db.list_meds(uid),
            med_events=db.list_med_events(uid, limit=1500),
            labs=db.list_labs(uid, limit=300),
            interventions=db.list_interventions(uid),
            checkins=db.list_intervention_checkins(uid),
            days=days,
            today=today_in_tz(tz),
        )

    @app.get("/api/export")
    def export_user_data(
        request: Request,
        format: str = Query(default="json"),
        user: dict[str, Any] = Depends(_current_user),
    ) -> Response:
        fmt = (format or "json").strip().lower()
        if fmt not in {"json", "csv"}:
            raise HTTPException(status_code=400, detail="Unsupported export format. Use 'json' or 'csv'.")
        uid = user["id"]
        tz = _user_tz(request, uid)
        now_utc = datetime.now(UTC).replace(microsecond=0)
        today_str = today_iso_in_tz(tz)
        exported_at = now_utc.isoformat().replace("+00:00", "Z")
        headers = {
            "Content-Disposition": f'attachment; filename="health-export-{today_str}.{fmt}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        }

        entries = db.list_entries(uid, limit=2000)
        vitals = db.list_vitals(uid, limit=3000)

        if fmt == "json":
            payload = {
                "schema_version": 1,
                "app": "health",
                "exported_at": exported_at,
                "user": {"id": uid, "email": user["email"]},
                "data": {
                    "profile": db.get_profile(uid),
                    "entries": entries,
                    "vitals": vitals,
                    "meds": db.list_meds(uid),
                    "med_events": db.list_med_events(uid, limit=2000),
                    "labs": db.list_labs(uid, limit=1000),
                    "interventions": db.list_interventions(uid),
                    "intervention_checkins": db.list_intervention_checkins(uid),
                    "protocols": db.list_protocols(uid),
                    "weekly_reviews": db.list_weekly_reviews(uid, limit=100),
                },
            }
            return JSONResponse(content=payload, headers=headers)

        # Tabular CSV combining user entries & vitals (newest first)
        csv_fields = [
            "record_kind",
            "id",
            "local_date",
            "timestamp",
            "type",
            "title",
            "tags",
            "kcal",
            "protein_g",
            "fiber_g",
            "sodium_mg",
            "duration_min",
            "caffeine_mg",
            "std_drinks",
            "weight_lb",
            "systolic",
            "diastolic",
            "pulse",
            "sleep_hours",
            "sleep_quality",
            "energy",
            "mood",
            "stress",
            "notes",
        ]
        rows: list[dict[str, Any]] = []
        for e in entries:
            m = e.get("metrics") or {}
            rows.append(
                {
                    "record_kind": "entry",
                    "id": e["id"],
                    "local_date": e["local_date"],
                    "timestamp": e.get("occurred_at") or e["local_date"],
                    "type": e["entry_type"],
                    "title": e["title"],
                    "tags": ",".join(e.get("tags") or []),
                    "kcal": m.get("kcal", ""),
                    "protein_g": m.get("protein_g", ""),
                    "fiber_g": m.get("fiber_g", ""),
                    "sodium_mg": m.get("sodium_mg", ""),
                    "duration_min": m.get("duration_min", ""),
                    "caffeine_mg": m.get("caffeine_mg", ""),
                    "std_drinks": m.get("std_drinks", ""),
                    "weight_lb": "",
                    "systolic": "",
                    "diastolic": "",
                    "pulse": "",
                    "sleep_hours": "",
                    "sleep_quality": "",
                    "energy": "",
                    "mood": "",
                    "stress": "",
                    "notes": e.get("notes", ""),
                }
            )
        for v in vitals:
            rows.append(
                {
                    "record_kind": "vital",
                    "id": v["id"],
                    "local_date": v["local_date"],
                    "timestamp": v.get("recorded_at") or v["local_date"],
                    "type": v["vital_type"],
                    "title": "",
                    "tags": "",
                    "kcal": "",
                    "protein_g": "",
                    "fiber_g": "",
                    "sodium_mg": "",
                    "duration_min": "",
                    "caffeine_mg": "",
                    "std_drinks": "",
                    "weight_lb": "" if v.get("weight_lb") is None else v["weight_lb"],
                    "systolic": "" if v.get("systolic") is None else v["systolic"],
                    "diastolic": "" if v.get("diastolic") is None else v["diastolic"],
                    "pulse": "" if v.get("pulse") is None else v["pulse"],
                    "sleep_hours": "" if v.get("sleep_hours") is None else v["sleep_hours"],
                    "sleep_quality": "" if v.get("sleep_quality") is None else v["sleep_quality"],
                    "energy": "" if v.get("energy") is None else v["energy"],
                    "mood": "" if v.get("mood") is None else v["mood"],
                    "stress": "" if v.get("stress") is None else v["stress"],
                    "notes": v.get("notes", ""),
                }
            )
        rows.sort(key=lambda r: str(r["timestamp"]), reverse=True)
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=csv_fields)
        writer.writeheader()
        writer.writerows(rows)
        return Response(content=buf.getvalue(), media_type="text/csv; charset=utf-8", headers=headers)

    # ── Omni-Log (Text + Screenshot / Lab PDF + Offline Queue Sync) ───────────

    async def _process_omni_submission(
        *,
        user: dict[str, Any],
        text: str,
        local_date: str = "",
        occurred_at: str = "",
        file_bytes: bytes | None = None,
        file_name: str = "",
        keep_lab_file: bool = False,
        use_ai: bool = True,
        request: Request | None = None,
    ) -> dict[str, Any]:
        uid = user["id"]
        profile = db.get_profile(uid)
        tz = resolve_request_tz(request, pinned_tz=profile.get("timezone"))
        client_ref_dt: datetime | None = None
        if occurred_at:
            try:
                client_ref_dt = datetime.fromisoformat(occurred_at.strip()[:16])
            except ValueError:
                client_ref_dt = None
        elif local_date:
            try:
                d_parsed = date.fromisoformat(local_date.strip()[:10])
                now_tz = now_in_tz(tz)
                client_ref_dt = datetime(d_parsed.year, d_parsed.month, d_parsed.day, now_tz.hour, now_tz.minute)
            except ValueError:
                client_ref_dt = None

        inf_date, inf_occ, _ = infer_local_datetime(text, tz_name=tz, ref_dt=client_ref_dt)
        eff_date = inf_date[:10] if client_ref_dt is not None else (local_date or inf_date)[:10]
        eff_occ = inf_occ if client_ref_dt is not None else (occurred_at or inf_occ)

        has_file = bool(file_bytes)
        ext = Path(file_name or "").suffix.lower()
        is_pdf = ext == ".pdf"
        is_image = has_file and not is_pdf
        if has_file and len(file_bytes or b"") > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=400, detail="Uploaded file exceeds 12 MB limit.")
        if is_image and ext not in ALLOWED_IMAGE_EXTS:
            ext = ".png"

        lab_text = ""
        if is_pdf and file_bytes:
            try:
                lab_text = extract_pdf_text(file_bytes)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"Could not read PDF: {exc}") from exc

        # Fast-path deterministic parse if text-only & pure vitals (e.g. "BP 126/80, 183.4 lbs")
        local_parsed = parse_quick_local(text, tz_name=tz, ref_dt=client_ref_dt) if text.strip() else {
            "entries": [],
            "vitals": [],
            "med_events": [],
            "labs": [],
            "needs_ai": False,
            "summary": "",
        }
        batch_id = new_id("bat")
        used_ai = False
        ai_error = ""
        final_parsed: dict[str, Any] | None = None

        should_call_ai = use_ai and (has_file or local_parsed.get("needs_ai"))
        if should_call_ai:
            auth_mode = agy.auth_mode_for_role(user["role"])
            _check_usage_limits(db, cfg, user, auth_mode)
            active_meds = [m for m in db.list_meds(uid) if m.get("active")]
            img_fname = f"upload{ext}" if is_image else ""
            scanned_pdf_fname = "upload.pdf" if (is_pdf and file_bytes and not lab_text.strip()) else ""
            prompt = build_omni_parse_prompt(
                text=text,
                default_date=eff_date,
                default_occurred_at=eff_occ,
                timezone=tz,
                units=profile.get("units") or "us",
                active_meds=active_meds,
                has_image=is_image,
                image_filename=img_fname,
                has_lab_text=bool(lab_text),
                lab_text=lab_text,
                pdf_filename=scanned_pdf_fname,
            )
            res = await agy.run_omni_parse(
                job_id=batch_id,
                user_id=uid,
                user_role=user["role"],
                prompt=prompt,
                image_bytes=file_bytes if is_image else None,
                image_filename=img_fname,
                lab_text=lab_text,
                pdf_bytes=file_bytes if scanned_pdf_fname else None,
                pdf_filename=scanned_pdf_fname,
            )
            if res.get("usage"):
                db.record_usage(
                    uid,
                    workflow="omni_parse",
                    model=str(res.get("model") or cfg.parse_model),
                    auth_mode=str(res.get("auth_mode") or auth_mode),
                    usage=res.get("usage"),
                )
            if res.get("ok") and res.get("parsed"):
                used_ai = True
                default_src = "ai_screenshot" if has_file else "ai_text"
                final_parsed = sanitize_parsed_payload(
                    res["parsed"],
                    default_date=eff_date,
                    default_occurred_at=eff_occ,
                    default_source=default_src,
                    raw_input=text or (f"Screenshot: {file_name}" if file_name else "Screenshot"),
                )
                # Preserve explicit BP vitals parsed locally if AI omitted them or produced empty BP
                local_bp = [v for v in (local_parsed.get("vitals") or []) if v.get("vital_type") == "bp"]
                has_ai_bp = any(v.get("vital_type") == "bp" for v in (final_parsed.get("vitals") or []))
                if local_bp and not has_ai_bp and re.search(r"(?i)\b(?:bp|blood\s*pressure)\b", text or ""):
                    final_parsed["vitals"].extend(local_bp)
            else:
                ai_error = str(res.get("error") or "AI parser unavailable")

        if final_parsed is None:
            if has_file and not text.strip():
                raise HTTPException(
                    status_code=502,
                    detail=f"Could not extract data from screenshot/file ({ai_error or 'AI parser unavailable'}).",
                )
            final_parsed = local_parsed

        # Keep attachment ONLY if user opted in AND it produced lab results (otherwise auto-purged!)
        saved_lab_file = ""
        if keep_lab_file and file_bytes and (final_parsed.get("labs") or is_pdf):
            safe_ext = ext if ext in (ALLOWED_IMAGE_EXTS | {".pdf"}) else ".bin"
            saved_lab_file = f"{batch_id}{safe_ext}"
            (cfg.user_labs_dir(uid) / saved_lab_file).write_bytes(file_bytes)

        committed = _commit_parsed_items(
            db, uid, final_parsed, batch_id=batch_id, attachment_name=saved_lab_file
        )
        for v in committed.get("vitals") or []:
            vt = v.get("vital_type")
            vdate = str(v.get("local_date") or eff_date)[:10]
            if vt == "checkin" and v.get("energy") is not None:
                _fire_push_mark_done(uid, "evening", vdate)
            elif vt in {"bp", "weight"} and (
                v.get("time_of_day") == "am" or str(v.get("recorded_at") or "")[11:13] < "12"
            ):
                _fire_push_mark_done(uid, "morning", vdate)
        total_saved = (
            len(committed["entries"])
            + len(committed["vitals"])
            + len(committed["med_events"])
            + len(committed["labs"])
        )
        if total_saved > 0:
            _fire_push_daily_summary(uid, tz)
        summary_txt = final_parsed.get("summary") or ""
        if has_file and total_saved == 0:
            logger.warning(
                "Omni-Log upload %s (%s) produced 0 saved items (used_ai=%s)",
                batch_id,
                file_name,
                used_ai,
            )
            summary_txt = "No structured items could be extracted from that file."
        return {
            "ok": True,
            "batch_id": batch_id,
            "used_ai": used_ai,
            "ai_fallback_reason": ai_error if not used_ai and should_call_ai else "",
            "screenshot_purged": bool(has_file and not saved_lab_file),
            "summary": summary_txt,
            "created": committed,
        }

    @app.post("/api/omni-log")
    async def omni_log(
        request: Request,
        text: str = Form(default=""),
        local_date: str = Form(default=""),
        occurred_at: str = Form(default=""),
        keep_lab_file: bool = Form(default=False),
        use_ai: bool = Form(default=True),
        file: UploadFile | None = File(default=None),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        file_bytes: bytes | None = None
        file_name = ""
        if file is not None and file.filename:
            file_bytes = await file.read()
            file_name = file.filename
        if not text.strip() and not file_bytes:
            raise HTTPException(status_code=400, detail="Enter some text or attach/paste a screenshot.")
        return await _process_omni_submission(
            user=user,
            text=text,
            local_date=local_date,
            occurred_at=occurred_at,
            file_bytes=file_bytes,
            file_name=file_name,
            keep_lab_file=keep_lab_file,
            use_ai=use_ai,
            request=request,
        )

    @app.post("/api/omni-log/batch-sync")
    async def omni_log_batch_sync(
        request: Request,
        req: BatchSyncRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        for item in req.items:
            file_bytes: bytes | None = None
            file_name = item.image_name or ""
            if item.image_data_url and "," in item.image_data_url:
                header, b64 = item.image_data_url.split(",", 1)
                try:
                    file_bytes = base64.b64decode(b64)
                    if not file_name:
                        m = re.search(r"image/(\w+)", header)
                        file_name = f"queued.{m.group(1) if m else 'png'}"
                except Exception:
                    file_bytes = None
            try:
                res = await _process_omni_submission(
                    user=user,
                    text=item.text,
                    local_date=item.local_date,
                    occurred_at=item.occurred_at,
                    file_bytes=file_bytes,
                    file_name=file_name,
                    keep_lab_file=item.keep_lab_file,
                    use_ai=True,
                    request=request,
                )
                results.append({"client_id": item.client_id, "ok": True, **res})
            except Exception as exc:
                results.append({"client_id": item.client_id, "ok": False, "error": str(exc)})
        return {"ok": True, "results": results}

    # ── Entries CRUD ──────────────────────────────────────────────────────────

    @app.get("/api/entries")
    def list_entries(
        start_date: str | None = None,
        end_date: str | None = None,
        entry_type: str | None = None,
        needs_review: bool = False,
        search: str = "",
        limit: int = Query(default=200, ge=1, le=1000),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        items = db.list_entries(
            user["id"],
            start_date=start_date,
            end_date=end_date,
            entry_type=entry_type,
            needs_review_only=needs_review,
            search=search,
            limit=limit,
        )
        return {"entries": items}

    @app.post("/api/entries")
    def create_entry(
        request: Request, req: EntryCreateRequest, user: dict[str, Any] = Depends(_current_user)
    ) -> dict[str, Any]:
        tz = _user_tz(request, user["id"])
        data = req.model_dump()
        if not data.get("local_date"):
            data["local_date"] = today_iso_in_tz(tz)
        created = db.create_entry(user["id"], data)
        _fire_push_daily_summary(user["id"], tz)
        return created

    @app.patch("/api/entries/{entry_id}")
    def update_entry(
        request: Request, entry_id: str, req: EntryUpdateRequest, user: dict[str, Any] = Depends(_current_user)
    ) -> dict[str, Any]:
        updated = db.update_entry(user["id"], entry_id, req.model_dump(exclude_none=True))
        if not updated:
            raise HTTPException(status_code=404, detail="Entry not found.")
        _fire_push_daily_summary(user["id"], _user_tz(request, user["id"]))
        return updated

    @app.delete("/api/entries/{entry_id}")
    def delete_entry(
        request: Request, entry_id: str, user: dict[str, Any] = Depends(_current_user)
    ) -> dict[str, bool]:
        if not db.delete_entry(user["id"], entry_id):
            raise HTTPException(status_code=404, detail="Entry not found.")
        _fire_push_daily_summary(user["id"], _user_tz(request, user["id"]))
        return {"ok": True}

    # ── Vitals CRUD ───────────────────────────────────────────────────────────

    @app.get("/api/vitals")
    def list_vitals(
        start_date: str | None = None,
        end_date: str | None = None,
        vital_type: str | None = None,
        limit: int = Query(default=200, ge=1, le=1000),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        return {
            "vitals": db.list_vitals(
                user["id"], start_date=start_date, end_date=end_date, vital_type=vital_type, limit=limit
            )
        }

    @app.post("/api/vitals")
    def create_vital(
        request: Request, req: VitalCreateRequest, user: dict[str, Any] = Depends(_current_user)
    ) -> dict[str, Any]:
        if req.vital_type == "bp" and (req.systolic is None or req.diastolic is None):
            raise HTTPException(
                status_code=400,
                detail="Blood pressure readings require both systolic and diastolic values.",
            )
        tz = _user_tz(request, user["id"])
        today_s = today_iso_in_tz(tz)
        if req.vital_type == "checkin":
            ld = (req.local_date or today_s)[:10]
            rec = req.recorded_at or f"{ld}T12:00"
            row = db.upsert_daily_checkin(
                user["id"],
                local_date=ld,
                recorded_at=rec,
                energy=req.energy,
                mood=req.mood,
                stress=req.stress,
                notes=req.notes,
            )
            if req.energy is not None:
                _fire_push_mark_done(user["id"], "evening", ld)
            _fire_push_daily_summary(user["id"], tz)
            return row
        data = req.model_dump()
        if not data.get("local_date"):
            data["local_date"] = today_s
        row = db.create_vital(user["id"], data)
        if req.vital_type in {"bp", "weight"} and (
            req.time_of_day == "am" or str(row.get("recorded_at") or "")[11:13] < "12"
        ):
            _fire_push_mark_done(user["id"], "morning", str(row["local_date"])[:10])
        _fire_push_daily_summary(user["id"], tz)
        return row

    @app.patch("/api/vitals/{vital_id}")
    def update_vital(
        request: Request, vital_id: str, req: VitalUpdateRequest, user: dict[str, Any] = Depends(_current_user)
    ) -> dict[str, Any]:
        updated = db.update_vital(user["id"], vital_id, req.model_dump(exclude_none=True))
        if not updated:
            raise HTTPException(status_code=404, detail="Vital not found.")
        _fire_push_daily_summary(user["id"], _user_tz(request, user["id"]))
        return updated

    @app.delete("/api/vitals/{vital_id}")
    def delete_vital(
        request: Request, vital_id: str, user: dict[str, Any] = Depends(_current_user)
    ) -> dict[str, bool]:
        if not db.delete_vital(user["id"], vital_id):
            raise HTTPException(status_code=404, detail="Vital not found.")
        _fire_push_daily_summary(user["id"], _user_tz(request, user["id"]))
        return {"ok": True}

    # ── Medications & Supplements ─────────────────────────────────────────────

    @app.get("/api/meds")
    def list_meds(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {
            "meds": db.list_meds(user["id"]),
            "recent_events": db.list_med_events(user["id"], limit=500),
        }

    @app.post("/api/meds")
    def create_med(
        request: Request, req: MedCreateRequest, user: dict[str, Any] = Depends(_current_user)
    ) -> dict[str, Any]:
        data = req.model_dump()
        if not data.get("started_on"):
            data["started_on"] = today_iso_in_tz(_user_tz(request, user["id"]))
        return db.create_med(user["id"], data)

    async def _read_extract_upload(
        file: UploadFile | None,
        text: str,
        empty_detail: str,
    ) -> tuple[bytes, str, str]:
        file_bytes = b""
        mime_type = ""
        filename = ""
        if file is not None and (file.filename or file.content_type):
            filename = str(file.filename or "")
            file_bytes = await file.read()
            if len(file_bytes) > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="File exceeds 12 MB limit.")
            if file_bytes:
                mime_type = resolve_media_mime(file.content_type or "", filename)
        if not file_bytes and not text.strip():
            raise HTTPException(status_code=400, detail=empty_detail)
        return file_bytes, mime_type, filename

    def _get_extractor_method(method_name: str) -> Any:
        fn = getattr(extractor, method_name, None)
        if fn is not None:
            return fn
        return getattr(GeminiMedExtractor(cfg), method_name)

    @app.post("/api/meds/extract")
    async def extract_med_from_photo(
        file: UploadFile | None = File(default=None),
        text: str = Form(default=""),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        file_bytes, mime_type, filename = await _read_extract_upload(
            file, text, "Attach/paste a bottle photo or label text first."
        )

        auth_mode = agy.auth_mode_for_role(user["role"])
        _check_usage_limits(db, cfg, user, auth_mode)
        try:
            res = await asyncio.to_thread(
                extractor.extract,
                raw_bytes=file_bytes,
                mime_type=mime_type,
                filename=filename,
                snippet_text=text,
            )
        except (MedExtractionError, ExtractionError) as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        if res.get("usage"):
            db.record_usage(
                user["id"],
                workflow="med_extract",
                model=str(res.get("model") or "gemini-helium"),
                auth_mode="api_key",
                usage=res.get("usage"),
            )
        return {
            "ok": True,
            "extracted": res.get("extracted") or {},
            "model": str(res.get("model") or "gemini-helium"),
            "photo_purged": bool(file_bytes),
        }

    @app.patch("/api/meds/{med_id}")
    def update_med(
        med_id: str, req: MedUpdateRequest, user: dict[str, Any] = Depends(_current_user)
    ) -> dict[str, Any]:
        updated = db.update_med(user["id"], med_id, req.model_dump(exclude_none=True))
        if not updated:
            raise HTTPException(status_code=404, detail="Medication not found.")
        return updated

    @app.delete("/api/meds/{med_id}")
    def delete_med(med_id: str, user: dict[str, Any] = Depends(_current_user)) -> dict[str, bool]:
        if not db.delete_med(user["id"], med_id):
            raise HTTPException(status_code=404, detail="Medication not found.")
        return {"ok": True}

    @app.post("/api/meds/log-stack")
    def log_med_stack(
        request: Request, req: MedStackLogRequest, user: dict[str, Any] = Depends(_current_user)
    ) -> dict[str, Any]:
        tz = _user_tz(request, user["id"])
        ld = req.local_date or today_iso_in_tz(tz)
        taken_at = req.taken_at or f"{ld}T08:00"
        events = db.log_med_stack(
            user["id"],
            schedule_slot=req.schedule_slot,
            schedule_day=req.schedule_day,
            local_date=ld,
            taken_at=taken_at,
        )
        if req.schedule_slot == "morning" and events:
            _fire_push_mark_done(user["id"], "morning", ld)
        _fire_push_daily_summary(user["id"], tz)
        return {"ok": True, "events": events}

    @app.post("/api/med-events")
    def create_med_event(
        request: Request, req: MedEventCreateRequest, user: dict[str, Any] = Depends(_current_user)
    ) -> dict[str, Any]:
        tz = _user_tz(request, user["id"])
        data = req.model_dump()
        if not data.get("local_date"):
            data["local_date"] = today_iso_in_tz(tz)
        ev = db.log_med_event(user["id"], data)
        _fire_push_daily_summary(user["id"], tz)
        return ev

    @app.delete("/api/med-events/{event_id}")
    def delete_med_event(
        request: Request, event_id: str, user: dict[str, Any] = Depends(_current_user)
    ) -> dict[str, bool]:
        if not db.delete_med_event(user["id"], event_id):
            raise HTTPException(status_code=404, detail="Med event not found.")
        _fire_push_daily_summary(user["id"], _user_tz(request, user["id"]))
        return {"ok": True}

    # ── Labs ──────────────────────────────────────────────────────────────────

    @app.get("/api/labs")
    def list_labs(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {"labs": db.list_labs(user["id"])}

    @app.post("/api/labs")
    def create_lab(
        request: Request, req: LabCreateRequest, user: dict[str, Any] = Depends(_current_user)
    ) -> dict[str, Any]:
        data = req.model_dump()
        if not data.get("test_date"):
            data["test_date"] = today_iso_in_tz(_user_tz(request, user["id"]))
        return db.create_lab(user["id"], data)

    @app.post("/api/labs/extract")
    async def extract_lab_from_input(
        file: UploadFile | None = File(default=None),
        text: str = Form(default=""),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        file_bytes, mime_type, filename = await _read_extract_upload(
            file, text, "Attach/paste a MyChart screenshot, lab PDF, or lab text first."
        )
        auth_mode = agy.auth_mode_for_role(user["role"])
        _check_usage_limits(db, cfg, user, auth_mode)
        try:
            res = await asyncio.to_thread(
                _get_extractor_method("extract_lab"),
                raw_bytes=file_bytes,
                mime_type=mime_type,
                filename=filename,
                snippet_text=text,
            )
        except (MedExtractionError, ExtractionError) as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        if res.get("usage"):
            db.record_usage(
                user["id"],
                workflow="lab_extract",
                model=str(res.get("model") or "gemini-helium"),
                auth_mode="api_key",
                usage=res.get("usage"),
            )
        return {
            "ok": True,
            "extracted": res.get("extracted") or {},
            "items": res.get("items") or [],
            "model": str(res.get("model") or "gemini-helium"),
            "photo_purged": bool(file_bytes),
        }

    @app.patch("/api/labs/{lab_id}")
    def update_lab(
        lab_id: str, req: LabUpdateRequest, user: dict[str, Any] = Depends(_current_user)
    ) -> dict[str, Any]:
        updated = db.update_lab(user["id"], lab_id, req.model_dump(exclude_none=True))
        if not updated:
            raise HTTPException(status_code=404, detail="Lab result not found.")
        return updated

    @app.delete("/api/labs/{lab_id}")
    def delete_lab(lab_id: str, user: dict[str, Any] = Depends(_current_user)) -> dict[str, bool]:
        if not db.delete_lab(user["id"], lab_id):
            raise HTTPException(status_code=404, detail="Lab result not found.")
        return {"ok": True}

    @app.get("/api/labs/files/{filename}")
    def get_lab_file(filename: str, user: dict[str, Any] = Depends(_current_user)) -> FileResponse:
        safe_name = Path(filename).name
        target = (cfg.user_labs_dir(user["id"]) / safe_name).resolve()
        if target.parent != cfg.user_labs_dir(user["id"]).resolve() or not target.is_file():
            raise HTTPException(status_code=404, detail="Lab file not found.")
        return FileResponse(target)

    # ── Interventions & Playbook ──────────────────────────────────────────────

    @app.get("/api/interventions")
    def list_interventions(request: Request, user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        uid = user["id"]
        profile = db.get_profile(uid)
        tz = _user_tz(request, uid, profile)
        dash = compute_dashboard(
            profile=profile,
            entries=db.list_entries(uid, limit=1500),
            vitals=db.list_vitals(uid, limit=2000),
            meds=db.list_meds(uid),
            med_events=db.list_med_events(uid, limit=1500),
            labs=db.list_labs(uid, limit=100),
            interventions=db.list_interventions(uid),
            checkins=db.list_intervention_checkins(uid),
            days=90,
            today=today_in_tz(tz),
        )
        return {
            "interventions": dash["interventions"],
            "regression_alerts": dash["regression_alerts"],
        }

    @app.post("/api/interventions")
    def create_intervention(
        request: Request,
        req: InterventionCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        data = req.model_dump()
        start_s = data.get("start_date") or today_iso_in_tz(_user_tz(request, user["id"]))
        data["start_date"] = start_s
        if not data.get("planned_end_date") and data.get("status") in {"testing", "idea"}:
            data["planned_end_date"] = (
                date.fromisoformat(start_s) + timedelta(days=int(data.get("duration_days") or 14))
            ).isoformat()
        return db.create_intervention(user["id"], data)

    @app.post("/api/interventions/extract")
    async def extract_intervention_from_input(
        file: UploadFile | None = File(default=None),
        text: str = Form(default=""),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        file_bytes, mime_type, filename = await _read_extract_upload(
            file, text, "Paste doctor advice, a screenshot, or a habit idea first."
        )
        auth_mode = agy.auth_mode_for_role(user["role"])
        _check_usage_limits(db, cfg, user, auth_mode)
        try:
            res = await asyncio.to_thread(
                _get_extractor_method("extract_intervention"),
                raw_bytes=file_bytes,
                mime_type=mime_type,
                filename=filename,
                snippet_text=text,
            )
        except (MedExtractionError, ExtractionError) as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        if res.get("usage"):
            db.record_usage(
                user["id"],
                workflow="intervention_extract",
                model=str(res.get("model") or "gemini-helium"),
                auth_mode="api_key",
                usage=res.get("usage"),
            )
        return {
            "ok": True,
            "extracted": res.get("extracted") or {},
            "model": str(res.get("model") or "gemini-helium"),
            "photo_purged": bool(file_bytes),
        }

    @app.patch("/api/interventions/{intervention_id}")
    def update_intervention(
        request: Request,
        intervention_id: str,
        req: InterventionUpdateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        tz = _user_tz(request, user["id"])
        updated = db.update_intervention(
            user["id"],
            intervention_id,
            req.model_dump(exclude_none=True),
            today_date=today_in_tz(tz),
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Intervention not found.")
        return updated

    @app.delete("/api/interventions/{intervention_id}")
    def delete_intervention(
        intervention_id: str, user: dict[str, Any] = Depends(_current_user)
    ) -> dict[str, bool]:
        if not db.delete_intervention(user["id"], intervention_id):
            raise HTTPException(status_code=404, detail="Intervention not found.")
        return {"ok": True}

    @app.post("/api/interventions/{intervention_id}/checkin")
    def checkin_intervention(
        request: Request,
        intervention_id: str,
        req: InterventionCheckinRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        ld = (req.local_date or today_iso_in_tz(_user_tz(request, user["id"])))[:10]
        if req.status == "clear":
            db.delete_intervention_checkin(user["id"], intervention_id, ld)
            return {"ok": True, "cleared": True}
        try:
            row = db.upsert_intervention_checkin(
                user["id"],
                intervention_id,
                local_date=ld,
                status=req.status if req.status in {"done", "missed", "partial"} else "done",
                source="manual",
                notes=req.notes,
            )
            return {"ok": True, "checkin": row}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Intervention not found.") from exc

    @app.post("/api/interventions/{intervention_id}/graduate")
    def graduate_intervention(
        intervention_id: str,
        req: InterventionGraduateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        existing = db.get_intervention(user["id"], intervention_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Intervention not found.")
        updates: dict[str, Any] = {"status": "playbook"}
        if req.proven_effect_summary.strip():
            updates["proven_effect_summary"] = req.proven_effect_summary.strip()
        if req.outcome_notes.strip():
            updates["outcome_notes"] = req.outcome_notes.strip()
        updated = db.update_intervention(user["id"], intervention_id, updates)
        return {"ok": True, "intervention": updated}

    # ── Saved Protocols & Reference Guides ────────────────────────────────────

    @app.get("/api/protocols")
    def list_protocols(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {"protocols": db.list_protocols(user["id"])}

    @app.post("/api/protocols")
    def create_protocol(
        req: ProtocolCreateRequest, user: dict[str, Any] = Depends(_current_user)
    ) -> dict[str, Any]:
        return db.create_protocol(user["id"], req.model_dump())

    @app.post("/api/protocols/extract")
    async def extract_protocol_from_input(
        file: UploadFile | None = File(default=None),
        text: str = Form(default=""),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        file_bytes, mime_type, filename = await _read_extract_upload(
            file, text, "Attach/paste a discharge sheet, handout photo, or guide text first."
        )
        auth_mode = agy.auth_mode_for_role(user["role"])
        _check_usage_limits(db, cfg, user, auth_mode)
        try:
            res = await asyncio.to_thread(
                _get_extractor_method("extract_protocol"),
                raw_bytes=file_bytes,
                mime_type=mime_type,
                filename=filename,
                snippet_text=text,
            )
        except (MedExtractionError, ExtractionError) as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        if res.get("usage"):
            db.record_usage(
                user["id"],
                workflow="protocol_extract",
                model=str(res.get("model") or "gemini-helium"),
                auth_mode="api_key",
                usage=res.get("usage"),
            )
        return {
            "ok": True,
            "extracted": res.get("extracted") or {},
            "model": str(res.get("model") or "gemini-helium"),
            "photo_purged": bool(file_bytes),
        }

    @app.patch("/api/protocols/{protocol_id}")
    def update_protocol(
        protocol_id: str,
        req: ProtocolUpdateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        updated = db.update_protocol(user["id"], protocol_id, req.model_dump(exclude_none=True))
        if not updated:
            raise HTTPException(status_code=404, detail="Protocol not found.")
        return updated

    @app.delete("/api/protocols/{protocol_id}")
    def delete_protocol(
        protocol_id: str, user: dict[str, Any] = Depends(_current_user)
    ) -> dict[str, bool]:
        if not db.delete_protocol(user["id"], protocol_id):
            raise HTTPException(status_code=404, detail="Protocol not found.")
        return {"ok": True}

    # ── AI Health Advisor & Weekly Review ─────────────────────────────────────

    @app.get("/api/advisor/threads")
    def list_threads(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {"threads": db.list_threads(user["id"])}

    @app.post("/api/advisor/threads")
    def create_thread(
        req: ThreadCreateRequest, user: dict[str, Any] = Depends(_current_user)
    ) -> dict[str, Any]:
        return db.create_thread(user["id"], req.title)

    @app.get("/api/advisor/threads/{thread_id}")
    def get_thread_detail(
        thread_id: str, user: dict[str, Any] = Depends(_current_user)
    ) -> dict[str, Any]:
        th = db.get_thread(user["id"], thread_id)
        if not th:
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {
            "thread": th,
            "messages": db.list_messages(user["id"], thread_id),
            "proposals": db.list_proposals(user["id"], thread_id),
        }

    @app.delete("/api/advisor/threads/{thread_id}")
    def delete_thread(thread_id: str, user: dict[str, Any] = Depends(_current_user)) -> dict[str, bool]:
        if not db.delete_thread(user["id"], thread_id):
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {"ok": True}

    @app.post("/api/advisor/cancel")
    async def cancel_advisor(user: dict[str, Any] = Depends(_current_user)) -> dict[str, bool]:
        cancelled = await agy.cancel(user["id"])
        return {"ok": True, "cancelled": cancelled}

    @app.post("/api/advisor/threads/{thread_id}/chat")
    async def chat_advisor(
        request: Request,
        thread_id: str,
        req: ChatRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> StreamingResponse:
        uid = user["id"]
        th = db.get_thread(uid, thread_id)
        if not th:
            raise HTTPException(status_code=404, detail="Thread not found.")
        auth_mode = agy.auth_mode_for_role(user["role"])
        _check_usage_limits(db, cfg, user, auth_mode)

        prior_msgs = db.list_messages(uid, thread_id)
        is_followup = bool(th.get("conversation_id") and prior_msgs)
        if not prior_msgs:
            short_title = req.message.strip().splitlines()[0][:64]
            db.update_thread(uid, thread_id, title=short_title or "Health Advisor")

        db.add_message(uid, thread_id, role="user", content=req.message.strip())
        profile = db.get_profile(uid)
        tz = _user_tz(request, uid, profile)
        ws, dashboard = _export_user_workspace(db, cfg, uid, tz_name=tz)
        prompt = build_advisor_prompt(
            user_message=req.message.strip(),
            profile=profile,
            dashboard=dashboard,
            is_followup=is_followup,
            custom_prompt=load_custom_prompt(cfg.data_dir),
        )
        model = cfg.resolve_auto_model(user["role"], "chat") if req.model in {"", "auto"} else req.model
        effort = cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort
        turn_id = new_id("trn")

        async def _stream():
            sanitizer = StreamingProposalSanitizer("health-proposal")
            async for ev in agy.run_turn(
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
                    # If user replied in today's Evening Check-In thread without needing a pending log card, mark done
                    if (
                        th.get("kind") == "daily_checkin"
                        and is_followup
                        and not any(p["action"] == "log_checkin_items" for p in saved_props)
                    ):
                        db.mark_checkin_thread_completed(uid, thread_id)
                        _fire_push_mark_done(uid, "evening", str(th.get("checkin_date") or dashboard["today"]))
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
        request: Request,
        proposal_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        prop = db.get_proposal(uid, proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        if prop["status"] == "applied":
            return {"ok": True, "proposal": prop, "result": {}}

        tz = _user_tz(request, uid)
        today_dt = today_in_tz(tz)
        action = prop["action"]
        payload = prop.get("payload") or {}
        result: dict[str, Any] = {}

        if action in {"start_experiment", "save_experiment_idea"}:
            start_s = str(payload.get("start_date") or today_dt.isoformat())[:10]
            dur = max(3, min(180, int(payload.get("duration_days") or 14)))
            iv_data: dict[str, Any] = {
                "title": str(payload.get("title") or prop["title"]),
                "rule_text": str(payload.get("rule_text") or payload.get("title") or prop["title"]),
                "hypothesis": str(payload.get("hypothesis") or prop["summary"]),
                "status": "idea" if action == "save_experiment_idea" else "testing",
                "target_metric": str(payload.get("target_metric") or "sleep_hours"),
                "target_direction": str(payload.get("target_direction") or "higher"),
                "auto_detect_rule": str(payload.get("auto_detect_rule") or ""),
                "start_date": start_s,
                "planned_end_date": (date.fromisoformat(start_s) + timedelta(days=dur)).isoformat(),
                "duration_days": dur,
            }
            if payload.get("outcome_lag_days") is not None and payload.get("outcome_lag_days") != "":
                iv_data["outcome_lag_days"] = max(0, min(3, int(payload["outcome_lag_days"])))
            result["intervention"] = db.create_intervention(uid, iv_data)
        elif action == "save_protocol":
            result["protocol"] = db.create_protocol(
                uid,
                {
                    "title": str(payload.get("title") or prop["title"]),
                    "when_to_use": str(payload.get("when_to_use") or prop["summary"]),
                    "body_md": str(payload.get("body_md") or payload.get("body") or prop["summary"]),
                    "tags": payload.get("tags") if payload.get("tags") is not None else [],
                    "source": "advisor",
                },
            )
        elif action == "graduate_intervention":
            iid = str(payload.get("intervention_id") or "")
            updated = db.update_intervention(
                uid,
                iid,
                {
                    "status": "playbook",
                    "proven_effect_summary": str(payload.get("proven_effect_summary") or prop["summary"]),
                    "outcome_notes": str(payload.get("outcome_notes") or ""),
                },
            )
            if not updated:
                raise HTTPException(status_code=404, detail="Target intervention not found.")
            result["intervention"] = updated
        elif action == "update_intervention":
            iid = str(payload.get("intervention_id") or "")
            upd = {
                k: payload[k]
                for k in ("status", "outcome_notes", "proven_effect_summary", "rule_text", "outcome_lag_days")
                if k in payload
            }
            if upd.get("status") == "testing":
                existing_iv = db.get_intervention(uid, iid)
                if existing_iv and existing_iv.get("status") == "idea":
                    today_s = today_dt.isoformat()
                    upd.setdefault("start_date", today_s)
                    upd.setdefault("planned_end_date", (today_dt + timedelta(days=14)).isoformat())
            updated = db.update_intervention(uid, iid, upd, today_date=today_dt)
            if not updated:
                raise HTTPException(status_code=404, detail="Target intervention not found.")
            result["intervention"] = updated
        elif action == "add_doctor_question":
            q = str(payload.get("question") or prop["summary"] or prop["title"]).strip()
            prof = db.get_profile(uid)
            qs = list(prof.get("doctor_questions") or [])
            if q and q not in qs:
                qs.append(q)
                result["profile"] = db.update_profile(uid, {"doctor_questions": qs})
        elif action == "update_health_notes":
            prof = db.get_profile(uid)
            if payload.get("health_notes") is not None:
                new_notes = str(payload["health_notes"]).strip()
            else:
                add_txt = str(payload.get("append_note") or prop["summary"]).strip()
                existing = (prof.get("health_notes") or "").strip()
                new_notes = f"{existing}\n- {add_txt}".strip() if existing else add_txt
            result["profile"] = db.update_profile(uid, {"health_notes": new_notes})
        elif action == "add_med_regimen":
            result["med"] = db.create_med(
                uid,
                {
                    "name": str(payload.get("name") or prop["title"]),
                    "kind": str(payload.get("kind") or "supplement"),
                    "dose": str(payload.get("dose") or ""),
                    "schedule_slot": str(payload.get("schedule_slot") or "morning"),
                    "schedule_day": str(payload.get("schedule_day") or ""),
                    "notes": str(payload.get("notes") or prop["summary"]),
                },
            )
        elif action == "log_checkin_items":
            now_local = now_in_tz(tz)
            eff_date = str(payload.get("local_date") or today_dt.isoformat())[:10]
            eff_occ = f"{eff_date}T{now_local.strftime('%H:%M')}"
            raw_vitals = list(payload.get("vitals") or []) if isinstance(payload.get("vitals"), list) else []
            non_checkin_vitals = [v for v in raw_vitals if isinstance(v, dict) and v.get("vital_type") != "checkin"]
            inline_checkins = [v for v in raw_vitals if isinstance(v, dict) and v.get("vital_type") == "checkin"]

            sanitized = sanitize_parsed_payload(
                {
                    "entries": payload.get("entries") if isinstance(payload.get("entries"), list) else [],
                    "vitals": non_checkin_vitals,
                    "med_events": payload.get("med_events") if isinstance(payload.get("med_events"), list) else [],
                    "labs": payload.get("labs") if isinstance(payload.get("labs"), list) else [],
                    "summary": prop["summary"],
                },
                default_date=eff_date,
                default_occurred_at=eff_occ,
                default_source="advisor_checkin",
                raw_input=prop["title"],
            )
            committed = _commit_parsed_items(db, uid, sanitized, batch_id=new_id("chk"))

            # Subjective 1-5 daily check-in (from top-level payload.checkin or vital_type=checkin)
            chk_obj = payload.get("checkin") if isinstance(payload.get("checkin"), dict) else None
            if not chk_obj and inline_checkins:
                chk_obj = inline_checkins[-1]
            saved_checkin = None
            if chk_obj:
                def _clamp_1_5(val: Any) -> int | None:
                    if val is None or val == "":
                        return None
                    try:
                        return max(1, min(5, int(round(float(val)))))
                    except (TypeError, ValueError):
                        return None

                ce = _clamp_1_5(chk_obj.get("energy"))
                cm = _clamp_1_5(chk_obj.get("mood"))
                cs = _clamp_1_5(chk_obj.get("stress"))
                cn = str(chk_obj.get("notes") or "")[:500]
                if ce is not None or cm is not None or cs is not None or cn:
                    saved_checkin = db.upsert_daily_checkin(
                        uid,
                        local_date=eff_date,
                        recorded_at=eff_occ,
                        energy=ce,
                        mood=cm,
                        stress=cs,
                        notes=cn,
                    )

            # Medication stack check-offs (e.g. ["evening", "bedtime"])
            logged_stack_events: list[dict[str, Any]] = []
            raw_stacks = payload.get("med_stacks") if isinstance(payload.get("med_stacks"), list) else []
            for slot_item in raw_stacks:
                if isinstance(slot_item, dict):
                    slot_name = str(slot_item.get("schedule_slot") or slot_item.get("slot") or "").strip().lower()
                    sched_day = str(slot_item.get("schedule_day") or "").strip().lower()
                else:
                    slot_name = str(slot_item or "").strip().lower()
                    sched_day = ""
                if slot_name in {"morning", "evening", "bedtime", "with_meals", "weekly"}:
                    logged_stack_events.extend(
                        db.log_med_stack(
                            uid,
                            schedule_slot=slot_name,
                            schedule_day=sched_day,
                            local_date=eff_date,
                            taken_at=eff_occ,
                        )
                    )

            # Habit / Experiment check-offs (by intervention_id or title fallback)
            logged_habit_checkins: list[dict[str, Any]] = []
            raw_iv_checkins = (
                payload.get("intervention_checkins")
                if isinstance(payload.get("intervention_checkins"), list)
                else []
            )
            if raw_iv_checkins:
                all_ivs = db.list_interventions(uid)
                by_id = {iv["id"]: iv for iv in all_ivs}
                by_title = {iv["title"].strip().lower(): iv for iv in all_ivs}
                for ic in raw_iv_checkins:
                    if not isinstance(ic, dict):
                        continue
                    target_iv = by_id.get(str(ic.get("intervention_id") or "").strip())
                    if not target_iv and ic.get("title"):
                        target_iv = by_title.get(str(ic["title"]).strip().lower())
                    if not target_iv:
                        continue
                    st_val = str(ic.get("status") or "done").strip().lower()
                    if st_val not in {"done", "missed", "partial"}:
                        st_val = "done"
                    logged_habit_checkins.append(
                        db.upsert_intervention_checkin(
                            uid,
                            target_iv["id"],
                            local_date=eff_date,
                            status=st_val,
                            source="advisor_checkin",
                            notes=str(ic.get("notes") or "")[:300],
                        )
                    )

            # Mark check-in complete and ping Cloudflare Worker to skip tonight's push
            db.mark_checkin_thread_completed(uid, prop["thread_id"])
            today_chk_thr = db.get_checkin_thread(uid, eff_date)
            if today_chk_thr:
                db.mark_checkin_thread_completed(uid, today_chk_thr["id"])
            _fire_push_mark_done(uid, "evening", eff_date)
            _fire_push_daily_summary(uid, tz)

            result["logged"] = {
                **committed,
                "checkin": saved_checkin,
                "med_stack_events": logged_stack_events,
                "intervention_checkins": logged_habit_checkins,
            }
        elif action == "set_nudge":
            nudge_text = str(payload.get("text") or prop["summary"] or prop["title"]).strip()[:140]
            prefill = str(payload.get("prefill") or "").strip()[:60]
            exp = str(payload.get("expires_on") or "").strip()[:10]
            if not exp:
                try:
                    days_n = max(1, min(60, int(payload.get("days") or 7)))
                except (TypeError, ValueError):
                    days_n = 7
                exp = (today_dt + timedelta(days=days_n)).isoformat()
            if nudge_text:
                result["nudge"] = db.add_nudge_note(
                    uid,
                    text=nudge_text,
                    prefill=prefill,
                    expires_on=exp,
                    source="advisor",
                )

        updated_prop = db.set_proposal_status(uid, proposal_id, "applied")
        return {"ok": True, "proposal": updated_prop, "result": result}

    @app.post("/api/advisor/proposals/{proposal_id}/dismiss")
    def dismiss_proposal(
        proposal_id: str, user: dict[str, Any] = Depends(_current_user)
    ) -> dict[str, Any]:
        updated = db.set_proposal_status(user["id"], proposal_id, "dismissed")
        if not updated:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        return {"ok": True, "proposal": updated}

    @app.get("/api/weekly-reviews")
    def list_weekly_reviews(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {"reviews": db.list_weekly_reviews(user["id"])}

    @app.post("/api/weekly-reviews/generate")
    async def generate_weekly_review(
        request: Request, user: dict[str, Any] = Depends(_current_user)
    ) -> StreamingResponse:
        uid = user["id"]
        auth_mode = agy.auth_mode_for_role(user["role"])
        _check_usage_limits(db, cfg, user, auth_mode)
        profile = db.get_profile(uid)
        tz = _user_tz(request, uid, profile)
        ws, dashboard = _export_user_workspace(db, cfg, uid, tz_name=tz)
        prompt = build_weekly_review_prompt(
            profile=profile,
            dashboard=dashboard,
            custom_prompt=load_custom_prompt(cfg.data_dir),
        )
        model = cfg.resolve_auto_model(user["role"], "heavy")
        effort = cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort
        turn_id = new_id("wrev")

        async def _stream():
            sanitizer = StreamingProposalSanitizer("health-proposal")
            async for ev in agy.run_turn(
                scope_key=f"{uid}:review",
                turn_id=turn_id,
                user_id=uid,
                user_role=user["role"],
                workspace_dir=ws,
                prompt=prompt,
                model=model,
                effort=effort,
                active_tab="trends",
            ):
                if ev["type"] == "delta":
                    safe_content, prop_ev = sanitizer.feed_snapshot(ev.get("content") or "")
                    yield _sse_event({"type": "delta", "content": safe_content})
                    if prop_ev:
                        yield _sse_event({"type": "proposal_building", **prop_ev})
                elif ev["type"] == "done":
                    clean_md, raw_proposals = extract_proposals_from_response(ev.get("content") or "")
                    review = db.create_weekly_review(
                        uid,
                        week_end_date=dashboard["today"],
                        content=clean_md,
                        model=str(ev.get("model") or model),
                    )
                    # If the review emitted proposals, attach them to a thread so they can be 1-click applied!
                    saved_props = []
                    proposal_thread_id = ""
                    if raw_proposals:
                        th = db.create_thread(uid, f"Weekly Review ({dashboard['today']})")
                        proposal_thread_id = th["id"]
                        msg = db.add_message(
                            uid, th["id"], role="assistant", content=clean_md, model=str(ev.get("model") or model)
                        )
                        saved_props = db.create_proposals(uid, th["id"], msg["id"], raw_proposals)
                    db.record_usage(
                        uid,
                        workflow="weekly_review",
                        model=str(ev.get("model") or model),
                        auth_mode=str(ev.get("auth_mode") or auth_mode),
                        usage=ev.get("usage"),
                    )
                    yield _sse_event(
                        {
                            "type": "done",
                            "review": review,
                            "proposals": saved_props,
                            "proposal_thread_id": proposal_thread_id,
                        }
                    )
                else:
                    yield _sse_event(ev)

        return StreamingResponse(_stream(), media_type="text/event-stream")

    @app.post("/api/advisor/daily-checkin")
    async def start_daily_checkin(
        request: Request,
        req: DailyCheckinRequest | None = None,
        user: dict[str, Any] = Depends(_current_user),
    ) -> StreamingResponse:
        body = req or DailyCheckinRequest()
        uid = user["id"]
        profile = db.get_profile(uid)
        tz = _user_tz(request, uid, profile)
        now_local = now_in_tz(tz)
        today_str = now_local.date().isoformat()

        if body.force_new:
            th = db.create_thread(
                uid,
                title=f"Evening Check-In ({today_str})",
                kind="daily_checkin",
                checkin_date=today_str,
            )
            existing_msgs: list[dict[str, Any]] = []
        else:
            th, _ = db.get_or_create_checkin_thread(uid, today_str)
            existing_msgs = db.list_messages(uid, th["id"])

        if existing_msgs:
            async def _reuse_stream():
                yield _sse_event(
                    {
                        "type": "reused",
                        "thread": th,
                        "messages": existing_msgs,
                        "proposals": db.list_proposals(uid, th["id"]),
                    }
                )

            return StreamingResponse(_reuse_stream(), media_type="text/event-stream")

        auth_mode = agy.auth_mode_for_role(user["role"])
        _check_usage_limits(db, cfg, user, auth_mode)
        db.add_message(uid, th["id"], role="user", content="Evening Check-In")
        ws, dashboard = _export_user_workspace(db, cfg, uid, tz_name=tz)
        prompt = build_daily_checkin_prompt(
            profile=profile,
            dashboard=dashboard,
            current_time_str=now_local.strftime("%H:%M"),
            custom_prompt=load_custom_prompt(cfg.data_dir),
        )
        model = cfg.resolve_auto_model(user["role"], "chat") if body.model in {"", "auto"} else body.model
        effort = cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort
        turn_id = new_id("dchk")

        async def _stream():
            yield _sse_event({"type": "thread", "thread": th})
            sanitizer = StreamingProposalSanitizer("health-proposal")
            async for ev in agy.run_turn(
                scope_key=uid,
                turn_id=turn_id,
                user_id=uid,
                user_role=user["role"],
                workspace_dir=ws,
                prompt=prompt,
                model=model,
                effort=effort,
                active_tab="today",
            ):
                if ev["type"] == "delta":
                    safe_content, prop_ev = sanitizer.feed_snapshot(ev.get("content") or "")
                    yield _sse_event({"type": "delta", "content": safe_content})
                    if prop_ev:
                        yield _sse_event({"type": "proposal_building", **prop_ev})
                elif ev["type"] == "done":
                    clean_md, raw_proposals = extract_proposals_from_response(ev.get("content") or "")
                    msg = db.add_message(
                        uid,
                        th["id"],
                        role="assistant",
                        content=clean_md,
                        steps=ev.get("steps") or [],
                        model=str(ev.get("model") or model),
                    )
                    db.update_thread(uid, th["id"], conversation_id=str(ev.get("conversation_id") or ""))
                    saved_props = (
                        db.create_proposals(uid, th["id"], msg["id"], raw_proposals) if raw_proposals else []
                    )
                    db.record_usage(
                        uid,
                        workflow="daily_checkin",
                        model=str(ev.get("model") or model),
                        auth_mode=str(ev.get("auth_mode") or auth_mode),
                        usage=ev.get("usage"),
                    )
                    yield _sse_event(
                        {
                            "type": "done",
                            "thread": th,
                            "message": msg,
                            "proposals": saved_props,
                            "duration_seconds": ev.get("duration_seconds", 0),
                        }
                    )
                else:
                    yield _sse_event(ev)

        return StreamingResponse(_stream(), media_type="text/event-stream")

    @app.delete("/api/nudges/{nudge_id}")
    def delete_nudge(nudge_id: str, user: dict[str, Any] = Depends(_current_user)) -> dict[str, bool]:
        if not db.delete_nudge_note(user["id"], nudge_id):
            raise HTTPException(status_code=404, detail="Nudge not found.")
        return {"ok": True}

    # ── Web Push Notifications (routed through shared Cloudflare Worker) ──────

    @app.get("/api/push/settings")
    def get_push_settings(request: Request, user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        uid = user["id"]
        prefs = db.get_push_preferences(uid)
        subs = db.list_push_subscriptions(uid)
        pruned_expired = 0
        lister = getattr(push, "list_active_sub_ids", None)
        if push.configured and subs and callable(lister):
            active_ids = lister(user_id=uid)
            if active_ids is not None:
                for s in subs:
                    sid = str(s.get("sub_id") or "")
                    if sid and sid not in active_ids:
                        db.delete_push_subscription(uid, sub_id=sid)
                        pruned_expired += 1
                if pruned_expired:
                    subs = db.list_push_subscriptions(uid)
        tz = _user_tz(request, uid)
        return {
            "configured": push.configured,
            "vapid_public_key": cfg.vapid_public_key if push.configured else "",
            "effective_timezone": tz,
            "preferences": prefs,
            "subscriptions_count": len(subs),
            "pruned_expired": pruned_expired,
            "devices": [
                {
                    "sub_id": s["sub_id"],
                    "device_label": s.get("device_label") or "Browser device",
                    "updated_at": s["updated_at"],
                }
                for s in subs
            ],
        }

    @app.post("/api/push/subscribe")
    def subscribe_push(
        request: Request,
        req: PushSubscribeRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        if not req.endpoint.strip().startswith("https://"):
            raise HTTPException(status_code=400, detail="Push endpoint must use HTTPS.")
        uid = user["id"]
        tz = _user_tz(request, uid)
        sub_id = subscription_id_for_endpoint(req.endpoint)
        sub = db.upsert_push_subscription(
            uid,
            sub_id=sub_id,
            endpoint=req.endpoint.strip(),
            p256dh=req.p256dh.strip(),
            auth=req.auth.strip(),
            device_label=req.device_label.strip(),
        )
        prefs = db.get_push_preferences(uid)
        synced = False
        if push.configured:
            try:
                push.sync_subscription(user_id=uid, sub=sub, prefs=prefs, timezone=tz)
                synced = True
            except PushClientError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            _fire_push_daily_summary(uid, tz)
        return {
            "ok": True,
            "sub_id": sub_id,
            "synced": synced,
            "subscriptions_count": len(db.list_push_subscriptions(uid)),
        }

    @app.put("/api/push/preferences")
    def update_push_preferences(
        request: Request,
        req: PushPreferencesRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        tz = _user_tz(request, uid)
        prefs = db.update_push_preferences(uid, req.model_dump(exclude_none=True))
        subs = db.list_push_subscriptions(uid)
        synced_count = 0
        if push.configured and subs:
            for sub in subs:
                try:
                    push.sync_subscription(user_id=uid, sub=sub, prefs=prefs, timezone=tz)
                    synced_count += 1
                except PushClientError as exc:
                    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            _fire_push_daily_summary(uid, tz)
        return {
            "ok": True,
            "preferences": prefs,
            "synced_count": synced_count,
            "subscriptions_count": len(subs),
        }

    @app.delete("/api/push/subscribe")
    def unsubscribe_push(
        endpoint: str = Query(default=""),
        sub_id: str = Query(default=""),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        removed_ids = db.delete_push_subscription(uid, endpoint=endpoint.strip(), sub_id=sub_id.strip())
        for sid in removed_ids:
            push.delete_subscription(sub_id=sid)
        return {
            "ok": True,
            "removed": len(removed_ids),
            "subscriptions_count": len(db.list_push_subscriptions(uid)),
        }

    @app.post("/api/push/test")
    def send_test_push(
        request: Request,
        req: PushTestRequest | None = None,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        subs = db.list_push_subscriptions(uid)
        if not subs:
            raise HTTPException(
                status_code=400,
                detail="No subscribed device yet. Enable notifications on this device first.",
            )
        target_sub_id = (req.sub_id if req else "").strip()
        tz = _user_tz(request, uid)
        _, rundown = _compute_live_evening_rundown(uid, tz)
        try:
            res = push.send_test(
                user_id=uid,
                sub_id=target_sub_id,
                title="Evening Health Check-In",
                body=rundown,
            )
        except PushClientError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        # Clean up any locally stored subscriptions reported expired by push service
        for item in res.get("results") or []:
            if isinstance(item, dict) and item.get("expired") and item.get("sub_id"):
                db.delete_push_subscription(uid, sub_id=str(item["sub_id"]))
        return {"ok": bool(res.get("ok")), **res}

    return app
