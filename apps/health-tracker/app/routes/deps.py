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
from email.parser import BytesParser
from email.policy import default as email_default_policy
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import HTTPException, Request, Response
from starlette.datastructures import UploadFile

from app.analytics import build_daily_series, build_evening_push_rundown, compute_dashboard
from app.config import Settings
from app.db import Database
from app.extractor import GeminiMedExtractor
from app.parsers import now_in_tz
from toolbox_core.auth import DEFAULT_SESSION_MAX_AGE, TokenSigner
from toolbox_core.config import touch_activity
from toolbox_core.gemini_extract import resolve_media_mime
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.tz import resolve_request_tz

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


def get_current_user(request: Request) -> dict[str, Any]:
    return request.app.state.current_user(request)


def public_config_payload(cfg: Settings) -> dict[str, Any]:
    return {
        "google_oauth_client_id": cfg.google_oauth_client_id,
        "dev_bypass_enabled": bool(cfg.dev_bypass_email and not cfg.secure_cookies),
        "wake_origin": cfg.wake_origin,
        "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
        "sentry_environment": cfg.sentry_environment,
        "sentry_release": cfg.sentry_release,
    }


def touch_app_activity(settings: Settings) -> None:
    touch_activity(settings.activity_touch_path, data_dir=settings.data_dir)


def set_session_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
        path="/",
    )


def user_tz(request: Request, db: Database, uid: str, profile: dict[str, Any] | None = None) -> str:
    prof = profile if profile is not None else db.get_profile(uid)
    return resolve_request_tz(request, pinned_tz=prof.get("timezone"))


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
    """Parse JSON, form-urlencoded, or multipart requests with stdlib fallback when python-multipart is absent."""
    content_type = (request.headers.get("content-type") or "").lower()
    fields: dict[str, str] = {}
    file_bytes = b""
    mime_type = ""
    filename = ""

    if not content_type:
        raw_body = await request.body()
        if raw_body.strip():
            try:
                body = json.loads(raw_body.decode("utf-8", errors="replace"))
                if isinstance(body, dict):
                    for k, v in body.items():
                        if v is not None:
                            fields[str(k)] = str(v)
            except ValueError:
                pass
        return fields, file_bytes, mime_type, filename

    if "application/json" in content_type:
        try:
            body = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON request body.") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Request body must be a JSON object.")
        for k, v in body.items():
            if v is not None:
                fields[str(k)] = str(v)
        return fields, file_bytes, mime_type, filename

    if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        try:
            form = await request.form()
            for key, value in form.multi_items():
                if isinstance(value, UploadFile):
                    if not file_bytes:
                        raw_filename = str(value.filename or "")
                        raw_mime = str(value.content_type or "")
                        if raw_filename or raw_mime:
                            file_bytes = await value.read()
                            filename = raw_filename
                            mime_type = raw_mime
                else:
                    fields[str(key)] = str(value)
            return fields, file_bytes, mime_type, filename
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
                        if isinstance(raw_disp, tuple):
                            disp_name = str(raw_disp[2] or "").strip()
                        else:
                            disp_name = str(raw_disp or "").strip()
                        part_filename = part.get_filename() or ""
                        raw_payload = part.get_payload(decode=True)
                        payload = raw_payload if isinstance(raw_payload, bytes) else b""
                        if part_filename or disp_name.lower() in {"file", "image", "media"}:
                            if not file_bytes:
                                file_bytes = payload
                                mime_type = part.get_content_type() or ""
                                filename = part_filename
                        elif disp_name:
                            fields[disp_name] = payload.decode("utf-8", errors="replace")
            else:
                parsed = parse_qs(raw_body.decode("utf-8", errors="replace"), keep_blank_values=True)
                for k, vals in parsed.items():
                    fields[str(k)] = str(vals[0] if vals else "")
            return fields, file_bytes, mime_type, filename

    raise HTTPException(
        status_code=415,
        detail="Unsupported Content-Type. Send application/json or multipart/form-data.",
    )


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
    return {
        "entries": created_entries,
        "vitals": created_vitals,
        "med_events": created_med_events,
        "labs": created_labs,
    }


def sse_event(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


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
