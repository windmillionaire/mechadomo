"""Shared FastAPI route dependencies and runtime helpers for Health Tracker."""

from __future__ import annotations

import atexit
import csv
import json
import logging
import threading
import time
import weakref
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as wait_futures
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request, Response

from app.analytics import build_daily_series, build_evening_push_rundown, compute_dashboard
from app.config import Settings
from app.db import Database
from app.extractor import GeminiMedExtractor
from app.parsers import now_in_tz
from toolbox_core.auth import DEFAULT_SESSION_MAX_AGE, TokenSigner, is_dev_bypass_allowed
from toolbox_core.config import check_usage_budget, touch_activity
from toolbox_core.gemini_extract import resolve_media_mime
from toolbox_core.preferences import SuitePrefsDB, effective_suite_tz
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.tz import resolve_request_tz
from toolbox_core.uploads import parse_multipart_or_json

logger = logging.getLogger("health_tracker.routes")

SESSION_COOKIE = "health_tracker_session"
SESSION_MAX_AGE = DEFAULT_SESSION_MAX_AGE
MAX_UPLOAD_BYTES = 12 * 1024 * 1024
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".heif"}
RAW_IMAGE_CONSENT_DETAIL = (
    "Raw medical screenshots and scanned (image-only) PDFs cannot be text-scrubbed locally. "
    "Confirm 'allow_raw_image=true' to send this raw image/PDF to Gemini."
)


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Database:
    return request.app.state.db


def get_suite_prefs_db(request: Request) -> SuitePrefsDB | None:
    prefs_db = getattr(request.app.state, "suite_prefs_db", None)
    return prefs_db if isinstance(prefs_db, SuitePrefsDB) else None


def get_runner(request: Request) -> Any:
    return request.app.state.runner


def get_extractor(request: Request) -> Any:
    return request.app.state.med_extractor


def get_push(request: Request) -> Any:
    push = request.app.state.push_client
    dispatcher = getattr(request.app.state, "push_dispatcher", None)
    if dispatcher is not None and push is not None:
        bind_push_dispatcher(push, dispatcher)
    return push


def get_push_dispatcher(request: Request) -> PushBackgroundDispatcher:
    dispatcher = getattr(request.app.state, "push_dispatcher", None)
    if isinstance(dispatcher, PushBackgroundDispatcher):
        return dispatcher
    return _DEFAULT_PUSH_DISPATCHER


def get_signer(request: Request) -> TokenSigner:
    return request.app.state.signer


def get_proposal_registry(request: Request) -> ProposalRegistry:
    return request.app.state.proposal_registry


def get_current_user(request: Request, response: Response) -> dict[str, Any]:
    return request.app.state.current_user(request, response)


def public_config_payload(cfg: Settings, *, request: Request | None = None) -> dict[str, Any]:
    dev_bypass = is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request)
    return {
        "google_oauth_client_id": cfg.google_oauth_client_id,
        "dev_bypass_enabled": dev_bypass,
        "dev_bypass_active": dev_bypass,
        "wake_origin": cfg.wake_origin,
        "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
        "sentry_environment": cfg.sentry_environment,
        "sentry_release": cfg.sentry_release,
    }


def touch_app_activity(settings: Settings) -> None:
    touch_activity(settings.activity_touch_path, data_dir=settings.data_dir)


def _user_email_for_uid(db: Database, uid: str, user: dict[str, Any] | None = None) -> str:
    if isinstance(user, dict) and user.get("email"):
        return str(user["email"]).strip().lower()
    row = db.get_user(uid)
    return str(row.get("email") or "").strip().lower() if row else ""


def get_effective_profile(
    request: Request,
    db: Database,
    uid: str,
    *,
    user: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return user profile synced with cross-app ``suite_prefs.units`` when suite prefs are newer."""
    prof = db.get_profile(uid)
    prefs_db = get_suite_prefs_db(request)
    if prefs_db is None:
        return prof
    email = _user_email_for_uid(db, uid, user=user)
    if not email:
        return prof
    sp = prefs_db.get_prefs(email)
    sp_updated = str(sp.get("updated_at") or "")
    prof_updated = str(prof.get("updated_at") or "")
    sp_units = str(sp.get("units") or "").strip().lower()
    if sp_updated and sp_units in {"us", "metric"} and (not prof_updated or sp_updated > prof_updated):
        if prof.get("units") != sp_units:
            prof = {**prof, "units": sp_units}
    return prof


def user_tz(
    request: Request,
    db: Database,
    uid: str,
    profile: dict[str, Any] | None = None,
    *,
    user: dict[str, Any] | None = None,
) -> str:
    prof = profile if profile is not None else db.get_profile(uid)
    suite_tz: str | None = None
    prefs_db = get_suite_prefs_db(request)
    if prefs_db is not None:
        email = _user_email_for_uid(db, uid, user=user)
        if email:
            suite_tz = effective_suite_tz(prefs_db.get_prefs(email))
    return resolve_request_tz(request, pinned_tz=prof.get("timezone"), suite_tz=suite_tz)


def parse_bool_flag(raw: Any, default: bool = False) -> bool:
    if isinstance(raw, bool):
        return raw
    if raw is None or raw == "":
        return default
    val = str(raw).strip().lower()
    if val in {"0", "false", "no", "off"}:
        return False
    if val in {"1", "true", "yes", "on"}:
        return True
    return default


async def parse_form_or_json_request(request: Request) -> tuple[dict[str, str], bytes, str, str]:
    """Parse JSON, form-urlencoded, or multipart requests via capped streaming parser."""
    parsed = await parse_multipart_or_json(
        request,
        max_file_bytes=MAX_UPLOAD_BYTES,
        max_total_bytes=MAX_UPLOAD_BYTES + 512 * 1024,
        max_files=4,
        allow_json=True,
        file_field_hints=("file", "image", "media"),
    )
    fields = {k: vals[-1] for k, vals in parsed.fields.items() if vals}
    upload = parsed.first_file()
    if upload is None:
        return fields, b"", "", ""
    return fields, upload.data, upload.content_type, upload.filename


async def read_extract_request(
    request: Request,
    empty_detail: str,
) -> tuple[bytes, str, str, str, bool]:
    fields, file_bytes, raw_mime, filename = await parse_form_or_json_request(request)
    text = str(fields.get("text") or "")
    allow_raw_image = parse_bool_flag(
        fields.get("allow_raw_image"),
        default=parse_bool_flag(request.query_params.get("allow_raw_image"), default=False),
    )
    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds 12 MB limit.")
    mime_type = resolve_media_mime(raw_mime, filename) if file_bytes else ""
    if not file_bytes and not text.strip():
        raise HTTPException(status_code=400, detail=empty_detail)
    return file_bytes, mime_type, filename, text, allow_raw_image


def get_extractor_method(request: Request, method_name: str) -> Any:
    extractor = get_extractor(request)
    fn = getattr(extractor, method_name, None)
    if fn is not None:
        return fn
    return getattr(GeminiMedExtractor(get_settings(request)), method_name)


def check_usage_limits(db: Database, settings: Settings, user: dict[str, Any], auth_mode: str) -> None:
    if auth_mode != "api_key":
        return

    def _usage_for(email_or_none: str | None) -> dict[str, Any]:
        usage = db.monthly_usage(None if email_or_none is None else user["id"])
        return {
            "total_tokens": usage["total_tokens"],
            "cost_usd": usage["total_usd"],
        }

    check_usage_budget(settings, user, _usage_for)


def commit_parsed_items(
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

    trackers_by_id = {t["id"]: t for t in db.list_trackers(user_id)}
    trackers_by_key = {str(t["key"]).lower(): t for t in trackers_by_id.values()}
    created_tracker_logs = []
    for tl in parsed.get("tracker_logs") or []:
        tid = str(tl.get("tracker_id") or "").strip()
        tkey = str(tl.get("tracker_key") or "").strip().lower()
        trk = trackers_by_id.get(tid) or trackers_by_key.get(tkey)
        if not trk:
            continue
        created_tracker_logs.append(db.create_tracker_log(user_id, trk["id"], tl))

    return {
        "entries": created_entries,
        "vitals": created_vitals,
        "med_events": created_med_events,
        "labs": created_labs,
        "tracker_logs": created_tracker_logs,
    }


def sse_event(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def sanitize_user_ai_error(raw_error: object, *, context: str = "advisor") -> str:
    """Log raw AI/sandbox/infrastructure errors server-side and return a calm user-facing message."""
    raw = str(raw_error or "").strip()
    if raw:
        logger.warning("AI %s failure (redacted from client response): %s", context, raw[:800])
    lower = raw.lower()
    if "timed out" in lower or "timeout" in lower:
        if context == "omni_fallback":
            return "AI parsing timed out"
        return "The AI request timed out. Please try again."
    if "budget" in lower or "monthly limit" in lower or "usage limit" in lower:
        if context == "omni_fallback":
            return "monthly AI usage limit reached"
        return "Monthly AI usage limit reached. Check usage in Settings."
    if "rate limit" in lower or "too many requests" in lower:
        if context == "omni_fallback":
            return "AI service is temporarily busy"
        return "AI service is temporarily busy. Please try again shortly."
    if context == "weekly_review":
        return "AI review is unavailable right now. Check server AI configuration."
    if context == "omni_fallback":
        return "AI parsing is unavailable right now"
    if context == "omni_file":
        return "Could not extract data from that file. AI extraction is unavailable right now."
    return "AI Advisor is unavailable right now. Check server AI configuration."


class PushBackgroundDispatcher:
    """Bounded, coalescing background executor for fire-and-forget Web Push syncs."""

    def __init__(self, *, max_workers: int = 2) -> None:
        self._max_workers = max(1, int(max_workers))
        self._lock = threading.Lock()
        self._executor: ThreadPoolExecutor | None = None
        self._closed = False
        self._summary_jobs: dict[tuple[str, str], dict[str, Any]] = {}
        self._pending_futures: set[Future[Any]] = set()

    @property
    def max_workers(self) -> int:
        return self._max_workers

    @property
    def is_shutdown(self) -> bool:
        with self._lock:
            return self._closed

    def _ensure_executor_locked(self) -> ThreadPoolExecutor | None:
        if self._closed:
            return None
        if self._executor is None:
            self._executor = ThreadPoolExecutor(
                max_workers=self._max_workers,
                thread_name_prefix="health-push",
            )
        return self._executor

    def _on_future_done(self, fut: Future[Any]) -> None:
        with self._lock:
            self._pending_futures.discard(fut)

    def reopen(self) -> None:
        """Allow reuse if an app lifespan starts again after shutdown."""
        with self._lock:
            if self._closed:
                self._closed = False
                self._executor = None

    def submit_mark_done(self, push: Any, uid: str, slot: str, local_date: str) -> bool:
        if not getattr(push, "configured", False):
            return False
        day = str(local_date)[:10]

        def _task() -> None:
            try:
                push.mark_done_safe(user_id=uid, slot=slot, local_date=day)
            except Exception as exc:
                logger.debug("Push mark-done ping skipped (%s): %s", slot, exc)

        with self._lock:
            executor = self._ensure_executor_locked()
            if executor is None:
                return False
            try:
                fut = executor.submit(_task)
            except RuntimeError:
                return False
            self._pending_futures.add(fut)
        fut.add_done_callback(self._on_future_done)
        return True

    def submit_daily_summary(self, db: Database, push: Any, uid: str, tz_name: str) -> bool:
        updater = getattr(push, "update_daily_summary_safe", None)
        if not getattr(push, "configured", False) or not callable(updater):
            return False
        if not db.list_push_subscriptions(uid):
            return False

        local_date = now_in_tz(tz_name).date().isoformat()
        key = (uid, local_date)

        with self._lock:
            if self._closed:
                return False
            existing = self._summary_jobs.get(key)
            if existing is not None:
                existing["args"] = (db, push, tz_name)
                if existing["state"] == "running":
                    existing["rerun"] = True
                return True
            executor = self._ensure_executor_locked()
            if executor is None:
                return False
            self._summary_jobs[key] = {
                "state": "queued",
                "rerun": False,
                "args": (db, push, tz_name),
            }
            try:
                fut = executor.submit(self._run_daily_summary, key)
            except RuntimeError:
                self._summary_jobs.pop(key, None)
                return False
            self._pending_futures.add(fut)
        fut.add_done_callback(self._on_future_done)
        return True

    def _run_daily_summary(self, key: tuple[str, str]) -> None:
        uid = key[0]
        while True:
            with self._lock:
                job = self._summary_jobs.get(key)
                if job is None:
                    return
                job["state"] = "running"
                job["rerun"] = False
                cur_db, cur_push, cur_tz = job["args"]

            try:
                updater = getattr(cur_push, "update_daily_summary_safe", None)
                if getattr(cur_push, "configured", False) and callable(updater):
                    today_s, rundown = compute_live_evening_rundown(cur_db, uid, cur_tz)
                    updater(
                        user_id=uid,
                        slot="evening",
                        local_date=today_s,
                        title="Evening Health Check-In",
                        body=rundown,
                    )
            except Exception as exc:
                logger.debug("Push daily-summary computation skipped: %s", exc)

            with self._lock:
                job = self._summary_jobs.get(key)
                if job is None or not job["rerun"] or self._closed:
                    self._summary_jobs.pop(key, None)
                    return

    def flush(self, *, timeout: float | None = 5.0) -> None:
        """Wait for currently pending background push jobs to finish."""
        deadline = None if timeout is None else (time.monotonic() + timeout)
        while True:
            with self._lock:
                pending = list(self._pending_futures)
            if not pending:
                return
            remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
            wait_futures(pending, timeout=remaining)
            if deadline is not None and time.monotonic() >= deadline:
                return

    def shutdown(self, *, wait: bool = True, timeout: float = 5.0) -> None:
        """Stop accepting new jobs and shut down the bounded thread pool cleanly."""
        with self._lock:
            self._closed = True
            for job in self._summary_jobs.values():
                job["rerun"] = False
            executor = self._executor
            self._executor = None
            pending = list(self._pending_futures)
        if executor is None:
            return
        if wait and pending:
            wait_futures(pending, timeout=max(0.0, timeout))
        still_running = any(not f.done() for f in pending)
        executor.shutdown(wait=wait and not still_running, cancel_futures=still_running or not wait)


_PUSH_DISPATCHER_REGISTRY_LOCK = threading.Lock()
_PUSH_CLIENT_DISPATCHERS: weakref.WeakKeyDictionary[Any, PushBackgroundDispatcher] = weakref.WeakKeyDictionary()
_DEFAULT_PUSH_DISPATCHER = PushBackgroundDispatcher(max_workers=2)
atexit.register(_DEFAULT_PUSH_DISPATCHER.shutdown, wait=False)


def bind_push_dispatcher(push: Any, dispatcher: PushBackgroundDispatcher) -> None:
    """Associate a push client instance with an app-scoped ``PushBackgroundDispatcher``."""
    try:
        with _PUSH_DISPATCHER_REGISTRY_LOCK:
            _PUSH_CLIENT_DISPATCHERS[push] = dispatcher
    except TypeError:
        pass


def resolve_push_dispatcher(
    push: Any,
    dispatcher: PushBackgroundDispatcher | None = None,
) -> PushBackgroundDispatcher:
    if dispatcher is not None:
        return dispatcher
    try:
        with _PUSH_DISPATCHER_REGISTRY_LOCK:
            bound = _PUSH_CLIENT_DISPATCHERS.get(push)
            if bound is not None:
                return bound
    except TypeError:
        pass
    return _DEFAULT_PUSH_DISPATCHER


def fire_push_mark_done(
    push: Any,
    uid: str,
    slot: str,
    local_date: str,
    *,
    dispatcher: PushBackgroundDispatcher | None = None,
) -> None:
    resolve_push_dispatcher(push, dispatcher).submit_mark_done(push, uid, slot, local_date)


def compute_live_evening_rundown(db: Database, uid: str, tz_name: str) -> tuple[str, str]:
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
        trackers=db.list_trackers(uid),
        tracker_logs=db.list_tracker_logs(uid, limit=400),
        daily_checkin=db.get_daily_checkin(uid, today_s),
        days=14,
        today=ref_today,
        local_hour=now_local.hour,
        checkin_thread=checkin_thread,
        checkin_thread_msg_count=checkin_msg_cnt,
    )
    return today_s, build_evening_push_rundown(dash)


def fire_push_daily_summary(
    db: Database,
    push: Any,
    uid: str,
    tz_name: str,
    *,
    dispatcher: PushBackgroundDispatcher | None = None,
) -> None:
    resolve_push_dispatcher(push, dispatcher).submit_daily_summary(db, push, uid, tz_name)


def export_user_workspace(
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
    trackers = db.list_trackers(user_id)
    tracker_logs = db.list_tracker_logs(user_id, limit=2000)
    now_local = now_in_tz(tz_name)
    ref_today = now_local.date()
    today_s = ref_today.isoformat()
    checkin_thread = db.get_checkin_thread(user_id, today_s)
    checkin_msg_cnt = len(db.list_messages(user_id, checkin_thread["id"])) if checkin_thread else 0
    daily_checkin = db.get_daily_checkin(user_id, today_s)

    dashboard = compute_dashboard(
        profile=profile,
        entries=entries,
        vitals=vitals,
        meds=meds,
        med_events=med_events,
        labs=labs,
        interventions=interventions,
        checkins=checkins,
        trackers=trackers,
        tracker_logs=tracker_logs,
        daily_checkin=daily_checkin,
        days=90,
        today=ref_today,
        local_hour=now_local.hour,
        checkin_thread=checkin_thread,
        checkin_thread_msg_count=checkin_msg_cnt,
    )
    dashboard["effective_timezone"] = tz_name
    daily = build_daily_series(
        entries,
        vitals,
        med_events,
        trackers=trackers,
        tracker_logs=tracker_logs,
        days=180,
        end_date=ref_today,
    )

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
        "dose_mg",
        "amount",
        "unit",
        "substance_name",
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
                    "dose_mg": m.get("dose_mg", ""),
                    "amount": m.get("amount", ""),
                    "unit": m.get("unit", ""),
                    "substance_name": m.get("substance_name", ""),
                    "severity_1_5": m.get("severity_1_5", ""),
                    "confidence": e.get("confidence", ""),
                    "notes": e.get("notes", ""),
                }
            )

    # 3. vitals.csv (clinical vitals only; legacy checkin rows remain in /api/export)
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
        "notes",
    ]
    with (ws / "vitals.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=vital_fields)
        writer.writeheader()
        for v in vitals:
            if v.get("vital_type") == "checkin":
                continue
            writer.writerow({k: v.get(k, "") for k in vital_fields})

    # 4. Custom trackers definitions & timestamped tracker_logs.csv
    trackers_by_id = {t["id"]: t for t in trackers}
    (ws / "custom_trackers.json").write_text(json.dumps(trackers, indent=2), encoding="utf-8")
    tlog_fields = ["id", "tracker_id", "tracker_key", "tracker_label", "local_date", "occurred_at", "value_num", "unit", "note", "source"]
    with (ws / "tracker_logs.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=tlog_fields)
        writer.writeheader()
        for tl in tracker_logs:
            tmeta = trackers_by_id.get(tl["tracker_id"]) or {}
            writer.writerow(
                {
                    "id": tl["id"],
                    "tracker_id": tl["tracker_id"],
                    "tracker_key": tmeta.get("key", ""),
                    "tracker_label": tmeta.get("label", ""),
                    "local_date": tl["local_date"],
                    "occurred_at": tl["occurred_at"],
                    "value_num": tl["value_num"],
                    "unit": tmeta.get("unit", ""),
                    "note": tl.get("note", ""),
                    "source": tl.get("source", ""),
                }
            )

    # 5. JSON files for regimen-linked trials, meds/labs, profile
    linked_eval = [
        iv for iv in (dashboard.get("interventions") or []) if str(iv.get("regimen_id") or "").strip()
    ]
    linked_ids = {iv["id"] for iv in linked_eval}
    (ws / "interventions.json").write_text(
        json.dumps(
            {
                "evaluated": linked_eval,
                "regression_alerts": [
                    r for r in (dashboard.get("regression_alerts") or []) if r.get("intervention_id") in linked_ids
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (ws / "meds_and_labs.json").write_text(
        json.dumps(
            {
                "regimen": meds,
                "dose_history": db.list_med_dose_history(user_id),
                "recent_med_events": med_events[:300],
                "labs": labs,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    exported_profile = {**profile, "effective_timezone": tz_name}
    if not exported_profile.get("timezone"):
        exported_profile["timezone"] = tz_name
    (ws / "profile.json").write_text(json.dumps(exported_profile, indent=2), encoding="utf-8")
    return ws, dashboard
