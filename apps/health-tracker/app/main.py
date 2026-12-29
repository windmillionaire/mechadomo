from __future__ import annotations

import asyncio
import base64
import csv
import io
import json
import logging
import re
import threading
from collections.abc import AsyncIterator, Callable
from datetime import UTC, date, datetime, timedelta
from email.parser import BytesParser
from email.policy import default as email_default_policy
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.agent_runner import DockerAgyRunner, HealthAgentRunner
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
from app.proposals import (
    ALLOWED_HEALTH_PROPOSAL_ACTIONS,
    PROPOSAL_FENCE_TAG,
    HealthProposalContext,
    build_proposal_registry,
)
from app.push_client import PushClientError, WorkerPushClient, subscription_id_for_endpoint
from app.tz import resolve_request_tz, today_in_tz, today_iso_in_tz, validate_tz
from toolbox_core.agent_runner import ToolboxAgentRunner, format_recovery_transcript
from toolbox_core.auth import check_queue_owner, healthz_response, install_origin_csrf_middleware
from toolbox_core.bootstrap import register_bootstrap_routes
from toolbox_core.config import touch_activity
from toolbox_core.csv_safe import sanitize_csv_dict
from toolbox_core.gemini_extract import ExtractionError, resolve_media_mime
from toolbox_core.overrides import load_custom_prompt
from toolbox_core.proposals import ProposalError, ProposalUndoExpiredError, normalize_proposal
from toolbox_core.ui import mount_app_static, mount_toolbox_ui, sw_response, toolbox_ui_head_tags

logger = logging.getLogger("health_tracker.main")

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_UPLOAD_BYTES = 12 * 1024 * 1024
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".heif"}
_RAW_IMAGE_CONSENT_DETAIL = (
    "Raw medical screenshots and scanned (image-only) PDFs cannot be text-scrubbed locally. "
    "Confirm 'allow_raw_image=true' to send this raw image/PDF to Gemini."
)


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
    client_id: str = Field(default="", max_length=200)
    text: str = ""
    local_date: str = ""
    occurred_at: str = ""
    image_data_url: str = ""
    image_name: str = ""
    keep_lab_file: bool = False
    allow_raw_image: bool = False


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


class ApplyProposalRequest(BaseModel):
    proposal_id: str = ""
    id: str = ""
    title: str = ""
    action: str = ""
    summary: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


class BatchApplyProposalsRequest(BaseModel):
    proposal_ids: list[str] = Field(default_factory=list)
    proposals: list[dict[str, Any]] = Field(default_factory=list)


class DismissProposalsRequest(BaseModel):
    proposal_id: str = ""
    proposal_ids: list[str] = Field(default_factory=list)
    reason: str = ""


_HEALTH_SW_EXTRA_JS = r"""
const SHARE_CACHE = "health-tracker-share-v1";
const MAX_SHARE_FILES = 10;
const MAX_SHARE_BYTES = 12 * 1024 * 1024;
const ALLOWED_SHARE_IMG_RE = /\.(png|jpe?g|webp|gif|heic|heif)$/i;

self.__TOOLBOX_SW__.cacheableApiPaths = [
  "/api/dashboard",
  "/api/entries",
  "/api/vitals",
  "/api/meds",
  "/api/labs",
  "/api/interventions",
  "/api/protocols",
];
self.__TOOLBOX_SW__.extraKeepCaches = [SHARE_CACHE];
self.__TOOLBOX_SW__.offlineHeader = "X-Health-Offline-Cache";
self.__TOOLBOX_SW__.offlineMessage = "Server asleep or offline; quick-log items will queue locally.";

self.addEventListener("message", (event) => {
  const msg = (event && event.data) || {};
  if (msg.type === "CLEAR_USER_CACHES") {
    event.waitUntil(caches.delete(SHARE_CACHE));
  }
});

// ── Web Push Notification Display & Tap Routing ──────────────────────────────

self.addEventListener("push", (event) => {
  let data = {
    title: "Health Tracker",
    body: "Tap for today's rundown & energy check-in.",
    url: "/#tab=today&checkin=1",
    tag: "health-reminder",
    icon: "/static/icon-192.png",
    badge: "/static/badge-96.png",
    rule_id: "evening",
  };
  if (event.data) {
    try {
      const parsed = event.data.json();
      if (parsed && typeof parsed === "object") {
        data = { ...data, ...parsed };
      }
    } catch {
      try {
        const txt = event.data.text();
        if (txt) data.body = txt;
      } catch {
        /* use default */
      }
    }
  }
  const options = {
    body: String(data.body || ""),
    icon: String(data.icon || "/static/icon-192.png"),
    badge: String(data.badge || "/static/badge-96.png"),
    tag: String(data.tag || "health-reminder"),
    renotify: true,
    data: {
      url: String(data.url || "/#tab=today&checkin=1"),
      rule_id: String(data.rule_id || ""),
    },
  };
  event.waitUntil(self.registration.showNotification(String(data.title || "Health Tracker"), options));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const rawUrl = (event.notification.data && event.notification.data.url) || "/#tab=today&checkin=1";
  const targetUrl = new URL(rawUrl, self.location.origin).href;
  const wantsCheckin = rawUrl.includes("checkin=1");

  event.waitUntil((async () => {
    const windowClients = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const client of windowClients) {
      if (client.url.startsWith(self.location.origin)) {
        try {
          await client.focus();
          client.postMessage({
            type: wantsCheckin ? "OPEN_DAILY_CHECKIN" : "OPEN_URL",
            url: targetUrl,
          });
          return;
        } catch {
          // Fall through to openWindow
        }
      }
    }
    if (self.clients.openWindow) {
      await self.clients.openWindow(targetUrl);
    }
  })());
});

self.__TOOLBOX_SW__.onPushSubscriptionChange = async (event) => {
  try {
    let sub = event.newSubscription || null;
    if (!sub) {
      const appServerKey = event.oldSubscription?.options?.applicationServerKey;
      if (!appServerKey) return;
      sub = await self.registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: appServerKey,
      });
    }
    const json = sub.toJSON();
    if (!json?.endpoint || !json?.keys?.p256dh || !json?.keys?.auth) return;
    await fetch("/api/push/subscribe", {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        endpoint: json.endpoint,
        p256dh: json.keys.p256dh,
        auth: json.keys.auth,
        device_label: "PWA (auto-refreshed)",
      }),
    });
  } catch {
    /* app will also self-heal on next open */
  }
};

// ── Android Web Share Target (Image Screenshots -> Omni-Log) ─────────────────

function formatLocalIsoDate(d) {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function formatLocalIsoDatetime(d) {
  return `${formatLocalIsoDate(d)}T${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function inferImageMime(name, rawType) {
  const t = String(rawType || "").toLowerCase().trim();
  if (t.startsWith("image/")) return t;
  const n = String(name || "").toLowerCase();
  if (n.endsWith(".jpg") || n.endsWith(".jpeg")) return "image/jpeg";
  if (n.endsWith(".webp")) return "image/webp";
  if (n.endsWith(".gif")) return "image/gif";
  if (n.endsWith(".heic")) return "image/heic";
  if (n.endsWith(".heif")) return "image/heif";
  return "image/png";
}

function isAllowedImageFile(file) {
  if (!file || typeof file !== "object" || typeof file.size !== "number" || file.size <= 0) {
    return false;
  }
  const type = String(file.type || "").toLowerCase();
  const name = String(file.name || "");
  return type.startsWith("image/") || ALLOWED_SHARE_IMG_RE.test(name);
}

function isCrossSiteShareAttempt(request) {
  if (request.mode !== "navigate") return true;
  const secFetchSite = String(request.headers.get("sec-fetch-site") || "").toLowerCase();
  if (secFetchSite === "cross-site") return true;
  const ref = String(request.referrer || "").trim();
  if (ref) {
    try {
      if (new URL(ref).origin !== self.location.origin) return true;
    } catch {
      return true;
    }
  }
  return false;
}

function shareRedirect(path) {
  return Response.redirect(new URL(path, self.location.origin).href, 303);
}

async function handleShareTargetPost(request) {
  if (isCrossSiteShareAttempt(request)) {
    return shareRedirect("/#tab=today");
  }
  const sharedAt = new Date();
  const sharedAtMs = sharedAt.getTime();
  const sharedAtIso = sharedAt.toISOString();
  const localDate = formatLocalIsoDate(sharedAt);
  const occurredAt = formatLocalIsoDatetime(sharedAt);
  try {
    const formData = await request.formData();
    let candidates = formData.getAll("images");
    if (!candidates.length) {
      candidates = [];
      for (const val of formData.values()) {
        if (val && typeof val === "object" && typeof val.arrayBuffer === "function") {
          candidates.push(val);
        }
      }
    }
    const accepted = [];
    let skippedTooLarge = 0;
    let truncatedCount = 0;
    for (const item of candidates) {
      if (!isAllowedImageFile(item)) continue;
      if (item.size > MAX_SHARE_BYTES) {
        skippedTooLarge += 1;
        continue;
      }
      if (accepted.length >= MAX_SHARE_FILES) {
        truncatedCount += 1;
        continue;
      }
      accepted.push(item);
    }
    if (!accepted.length) {
      const reason = skippedTooLarge > 0 ? "too_large" : "no_image";
      return shareRedirect(`/?share_error=${reason}#tab=today`);
    }
    const shareId = `shr_${sharedAtMs}_${Math.random().toString(36).slice(2, 8)}`;
    const cache = await caches.open(SHARE_CACHE);
    const fileMeta = [];
    for (let i = 0; i < accepted.length; i += 1) {
      const file = accepted[i];
      const mime = inferImageMime(file.name, file.type);
      const ext = mime === "image/jpeg" ? "jpg" : mime === "image/webp" ? "webp" : "png";
      const safeName = String(file.name || "").trim() || `shared_screenshot_${i + 1}.${ext}`;
      const fileKey = `/_share-cache/${shareId}/file/${i}`;
      await cache.put(
        fileKey,
        new Response(file, {
          headers: { "Content-Type": mime, "Cache-Control": "no-store" },
        }),
      );
      fileMeta.push({
        key: fileKey,
        name: safeName,
        type: mime,
        size: file.size,
        last_modified: Number.isFinite(file.lastModified) && file.lastModified > 0 ? file.lastModified : sharedAtMs,
      });
    }
    const payloadMeta = {
      share_id: shareId,
      shared_at_ms: sharedAtMs,
      shared_at_iso: sharedAtIso,
      local_date: localDate,
      occurred_at: occurredAt,
      file_count: fileMeta.length,
      skipped_too_large: skippedTooLarge,
      truncated_count: truncatedCount,
      files: fileMeta,
    };
    await cache.put(
      `/_share-cache/${shareId}/meta`,
      new Response(JSON.stringify(payloadMeta), {
        headers: { "Content-Type": "application/json", "Cache-Control": "no-store" },
      }),
    );
    return shareRedirect(`/?share_id=${encodeURIComponent(shareId)}#tab=today`);
  } catch {
    return shareRedirect("/?share_error=read_failed#tab=today");
  }
}

self.__TOOLBOX_SW__.extraFetchHandler = (event) => {
  const req = event.request;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return false;
  if (req.method === "POST" && url.pathname === "/share-target") {
    event.respondWith(handleShareTargetPost(req));
    return true;
  }
  return false;
};
"""


def _parse_bool_flag(raw: Any, default: bool = False) -> bool:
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


async def _parse_form_or_json_request(request: Request) -> tuple[dict[str, str], bytes, str, str]:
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
                if hasattr(value, "read"):
                    if not file_bytes:
                        raw_filename = str(getattr(value, "filename", "") or "")
                        raw_mime = str(getattr(value, "content_type", "") or "")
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
                        disp_name = (part.get_param("name", header="content-disposition") or "").strip()
                        part_filename = part.get_filename() or ""
                        payload = part.get_payload(decode=True) or b""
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
    proposal_undo_window_seconds: float = 10.0,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    agy = runner or HealthAgentRunner(cfg, proposal_registry=proposal_registry)
    extractor = med_extractor or GeminiMedExtractor(cfg)
    push = push_client or WorkerPushClient(cfg, app_key="health")

    app = FastAPI(title="Health Tracker", docs_url=None, redoc_url=None)
    mount_toolbox_ui(app)
    static_url = mount_app_static(app, STATIC_DIR)

    app.state.settings = cfg
    app.state.db = db
    app.state.runner = agy
    app.state.proposal_registry = proposal_registry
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

    def _public_config_payload() -> dict[str, Any]:
        return {
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "dev_bypass_enabled": bool(cfg.dev_bypass_email and not cfg.secure_cookies),
            "wake_origin": cfg.wake_origin,
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
        }

    def _capabilities_for_user(user: dict[str, Any]) -> dict[str, Any]:
        return {
            "push_configured": push.configured,
            "gemini_configured": bool(cfg.gemini_api_key),
            "admin_subscription_active": user.get("role") == "admin" and cfg.admin_auth_mode != "api_key",
        }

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
        check_queue_owner(request, user["id"])
        return user

    # ── Shared Bootstrap & Auth Boundaries (/api/bootstrap, /api/me, /api/auth/me) ──

    register_bootstrap_routes(
        app,
        app_key="health",
        get_current_user=_current_user,
        capabilities=_capabilities_for_user,
        extra_builder=lambda _user: {"config": _public_config_payload()},
        suite_builder=lambda user: get_suite_apps_for_user(
            email=user["email"],
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="health",
            base_domain=cfg.base_domain,
            user_role=str(user.get("role") or ""),
        ),
        also_auth_me=True,
        allowlist_file=cfg.allowlist_file,
        wake_origin=cfg.wake_origin,
        base_domain=cfg.base_domain,
    )

    # ── Healthz & Static / PWA Shell ──────────────────────────────────────────

    @app.get("/healthz")
    def healthz() -> Response:
        return healthz_response(wake_origin=cfg.wake_origin)

    @app.get("/", response_class=HTMLResponse)
    def index_page() -> HTMLResponse:
        head_block = toolbox_ui_head_tags("health", include_advisor=True, include_importmap=True)
        raw_html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        rendered = raw_html.replace("<!-- TOOLBOX_UI_HEAD -->", head_block)
        rendered = rendered.replace('href="/static/styles.css"', f'href="{static_url("styles.css")}"')
        rendered = rendered.replace('src="/static/app.js"', f'src="{static_url("app.js")}"')
        return HTMLResponse(rendered, headers={"Cache-Control": "no-store"})

    @app.get("/manifest.json")
    def manifest_json() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "manifest.json",
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/sw.js")
    def service_worker_js() -> Response:
        return sw_response(
            "health",
            app_static_dir=STATIC_DIR,
            extra_precache=[
                "/",
                "/manifest.json",
                "/static/icon.svg",
                "/static/icon-192.png",
                "/static/icon-512.png",
                "/static/badge-96.png",
                static_url("styles.css"),
                static_url("charts.js"),
                static_url("offline_queue.js"),
                static_url("app.js"),
            ],
            extra_routes_js=_HEALTH_SW_EXTRA_JS,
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

    @app.get("/api/public-config")
    def public_config() -> dict[str, Any]:
        return _public_config_payload()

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
        writer.writerows(sanitize_csv_dict(r) for r in rows)
        return Response(content=buf.getvalue(), media_type="text/csv; charset=utf-8", headers=headers)

    # ── Omni-Log (Text + Screenshot / Lab PDF + Offline Queue Sync) ───────────

    async def _process_omni_submission(
        *,
        user: dict[str, Any],
        client_id: str = "",
        text: str,
        local_date: str = "",
        occurred_at: str = "",
        file_bytes: bytes | None = None,
        file_name: str = "",
        keep_lab_file: bool = False,
        allow_raw_image: bool = False,
        use_ai: bool = True,
        request: Request | None = None,
    ) -> dict[str, Any]:
        uid = user["id"]
        if len(client_id) > 200:
            raise HTTPException(status_code=400, detail="Invalid client ID.")
        if client_id and (prior := db.get_omni_receipt(uid, client_id)):
            return prior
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
        if has_file and ext not in (ALLOWED_IMAGE_EXTS | {".pdf"}):
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file type '{ext or '(none)'}'. Upload a PNG, JPEG, WebP, GIF, HEIC image or PDF.",
            )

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
            scanned_pdf_fname = "upload.pdf" if (is_pdf and file_bytes and not lab_text.strip()) else ""
            if (is_image or scanned_pdf_fname) and not allow_raw_image:
                raise HTTPException(status_code=400, detail=_RAW_IMAGE_CONSENT_DETAIL)
            auth_mode = agy.auth_mode_for_role(user["role"])
            _check_usage_limits(db, cfg, user, auth_mode)
            active_meds = [m for m in db.list_meds(uid) if m.get("active")]
            img_fname = f"upload{ext}" if is_image else ""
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

        # Never hold a write transaction across AI/network awaits. Recheck
        # under the write lock for a racing request from another tab.
        saved_lab_file = ""
        try:
            with db.transaction():
                if client_id and (prior := db.get_omni_receipt(uid, client_id)):
                    return prior
                # Keep attachment ONLY if user opted in AND it produced lab results (otherwise auto-purged!)
                if keep_lab_file and file_bytes and (final_parsed.get("labs") or is_pdf):
                    safe_ext = ext if ext in (ALLOWED_IMAGE_EXTS | {".pdf"}) else ".bin"
                    saved_lab_file = f"{batch_id}{safe_ext}"
                    (cfg.user_labs_dir(uid) / saved_lab_file).write_bytes(file_bytes)

                committed = _commit_parsed_items(
                    db, uid, final_parsed, batch_id=batch_id, attachment_name=saved_lab_file
                )
                total_saved = (
                    len(committed["entries"])
                    + len(committed["vitals"])
                    + len(committed["med_events"])
                    + len(committed["labs"])
                )
                summary_txt = final_parsed.get("summary") or ""
                if has_file and total_saved == 0:
                    logger.warning(
                        "Omni-Log upload %s (%s) produced 0 saved items (used_ai=%s)",
                        batch_id,
                        file_name,
                        used_ai,
                    )
                    summary_txt = "No structured items could be extracted from that file."
                result = {
                    "ok": True,
                    "batch_id": batch_id,
                    "used_ai": used_ai,
                    "ai_fallback_reason": ai_error if not used_ai and should_call_ai else "",
                    "screenshot_purged": bool(has_file and not saved_lab_file),
                    "summary": summary_txt,
                    "created": committed,
                }
                if client_id:
                    db.save_omni_receipt(uid, client_id, result)
        except Exception:
            if saved_lab_file:
                (cfg.user_labs_dir(uid) / saved_lab_file).unlink(missing_ok=True)
            raise
        for v in committed.get("vitals") or []:
            vt = v.get("vital_type")
            vdate = str(v.get("local_date") or eff_date)[:10]
            if vt == "checkin" and v.get("energy") is not None:
                _fire_push_mark_done(uid, "evening", vdate)
            elif vt in {"bp", "weight"} and (
                v.get("time_of_day") == "am" or str(v.get("recorded_at") or "")[11:13] < "12"
            ):
                _fire_push_mark_done(uid, "morning", vdate)
        if total_saved > 0:
            _fire_push_daily_summary(uid, tz)
        return result

    @app.post("/api/omni-log")
    async def omni_log(
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        fields, raw_bytes, _mime, raw_filename = await _parse_form_or_json_request(request)
        text = str(fields.get("text") or "")
        local_date = str(fields.get("local_date") or "")
        occurred_at = str(fields.get("occurred_at") or "")
        keep_lab_file = _parse_bool_flag(fields.get("keep_lab_file"), default=False)
        allow_raw_image = _parse_bool_flag(
            fields.get("allow_raw_image"),
            default=_parse_bool_flag(request.query_params.get("allow_raw_image"), default=False),
        )
        use_ai = _parse_bool_flag(fields.get("use_ai"), default=True)
        file_bytes: bytes | None = raw_bytes if (raw_bytes and raw_filename) else (raw_bytes or None)
        file_name = raw_filename
        if not text.strip() and not file_bytes:
            raise HTTPException(status_code=400, detail="Enter some text or attach/paste a screenshot.")
        return await _process_omni_submission(
            user=user,
            client_id=str(fields.get("client_id") or ""),
            text=text,
            local_date=local_date,
            occurred_at=occurred_at,
            file_bytes=file_bytes,
            file_name=file_name,
            keep_lab_file=keep_lab_file,
            allow_raw_image=allow_raw_image,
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
                    client_id=item.client_id,
                    text=item.text,
                    local_date=item.local_date,
                    occurred_at=item.occurred_at,
                    file_bytes=file_bytes,
                    file_name=file_name,
                    keep_lab_file=item.keep_lab_file,
                    allow_raw_image=item.allow_raw_image,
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

    async def _read_extract_request(
        request: Request,
        empty_detail: str,
    ) -> tuple[bytes, str, str, str, bool]:
        fields, file_bytes, raw_mime, filename = await _parse_form_or_json_request(request)
        text = str(fields.get("text") or "")
        allow_raw_image = _parse_bool_flag(
            fields.get("allow_raw_image"),
            default=_parse_bool_flag(request.query_params.get("allow_raw_image"), default=False),
        )
        if len(file_bytes) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="File exceeds 12 MB limit.")
        mime_type = resolve_media_mime(raw_mime, filename) if file_bytes else ""
        if not file_bytes and not text.strip():
            raise HTTPException(status_code=400, detail=empty_detail)
        return file_bytes, mime_type, filename, text, allow_raw_image

    def _get_extractor_method(method_name: str) -> Any:
        fn = getattr(extractor, method_name, None)
        if fn is not None:
            return fn
        return getattr(GeminiMedExtractor(cfg), method_name)

    @app.post("/api/meds/extract")
    async def extract_med_from_photo(
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        file_bytes, mime_type, filename, text, allow_raw_image = await _read_extract_request(
            request, "Attach/paste a bottle photo or label text first."
        )
        if file_bytes and not allow_raw_image:
            raise HTTPException(status_code=400, detail=_RAW_IMAGE_CONSENT_DETAIL)

        _check_usage_limits(db, cfg, user, "api_key")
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
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        file_bytes, mime_type, filename, text, allow_raw_image = await _read_extract_request(
            request, "Attach/paste a MyChart screenshot, lab PDF, or lab text first."
        )
        is_pdf = bool(file_bytes) and (
            mime_type == "application/pdf" or Path(filename or "").suffix.lower() == ".pdf"
        )
        send_bytes = file_bytes
        send_mime = mime_type
        send_filename = filename
        send_text = text

        if is_pdf:
            try:
                scrubbed_text = extract_pdf_text(file_bytes)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"Could not read PDF: {exc}") from exc
            if scrubbed_text.strip():
                # Digital PDF: locally scrubbed text only — send ZERO raw PDF bytes to Gemini.
                send_bytes = b""
                send_mime = ""
                send_filename = ""
                send_text = f"{text.strip()}\n\n{scrubbed_text}".strip() if text.strip() else scrubbed_text
            elif not allow_raw_image:
                raise HTTPException(status_code=400, detail=_RAW_IMAGE_CONSENT_DETAIL)
        elif file_bytes and not allow_raw_image:
            raise HTTPException(status_code=400, detail=_RAW_IMAGE_CONSENT_DETAIL)

        _check_usage_limits(db, cfg, user, "api_key")
        try:
            res = await asyncio.to_thread(
                _get_extractor_method("extract_lab"),
                raw_bytes=send_bytes,
                mime_type=send_mime,
                filename=send_filename,
                snippet_text=send_text,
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
        disp_name = safe_name.replace('"', "").replace("\r", "").replace("\n", "")
        return FileResponse(
            target,
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": f'attachment; filename="{disp_name}"',
            },
        )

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
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        file_bytes, mime_type, filename, text, allow_raw_image = await _read_extract_request(
            request, "Paste doctor advice, a screenshot, or a habit idea first."
        )
        if file_bytes and not allow_raw_image:
            raise HTTPException(status_code=400, detail=_RAW_IMAGE_CONSENT_DETAIL)
        _check_usage_limits(db, cfg, user, "api_key")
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
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        file_bytes, mime_type, filename, text, allow_raw_image = await _read_extract_request(
            request, "Attach/paste a discharge sheet, handout photo, or guide text first."
        )
        if file_bytes and not allow_raw_image:
            raise HTTPException(status_code=400, detail=_RAW_IMAGE_CONSENT_DETAIL)
        _check_usage_limits(db, cfg, user, "api_key")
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

    def _make_proposal_ctx(
        uid: str,
        tz: str,
        *,
        title: str = "",
        summary: str = "",
        thread_id: str = "",
    ) -> HealthProposalContext:
        def _on_checkin_logged(u: str, eff_date: str, eff_tz: str) -> None:
            _fire_push_mark_done(u, "evening", eff_date)
            _fire_push_daily_summary(u, eff_tz)

        return HealthProposalContext(
            user_id=uid,
            db=db,
            tz=tz,
            today_dt=today_in_tz(tz),
            proposal_title=title,
            proposal_summary=summary,
            thread_id=thread_id,
            commit_parsed_items_fn=_commit_parsed_items,
            on_checkin_logged=_on_checkin_logged,
        )

    def _persist_proposal_envelope(uid: str, envelope: dict[str, Any]) -> dict[str, Any]:
        pid = str(envelope.get("id") or "").strip()
        if not pid:
            return envelope
        updated = db.update_proposal_record(
            uid,
            pid,
            status=str(envelope.get("status") or "pending"),
            applied_at=envelope.get("applied_at"),
            undo_payload=envelope.get("undo_payload"),
            meta=envelope.get("meta"),
        )
        return updated if updated is not None else envelope

    async def _stream_agent_events(
        *,
        scope_key: str,
        turn_id: str,
        user_id: str,
        user_role: str,
        workspace_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
        active_tab: str = "",
        fallback_prompt: str | Callable[[], str] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Stream normalized advisor events across ToolboxAgentRunner.stream_turn and test FakeRunners."""
        if hasattr(agy, "stream_turn") and callable(agy.stream_turn):
            acc_clean = ""
            stream_kwargs: dict[str, Any] = {
                "prompt": prompt,
                "scope_id": scope_key,
                "turn_id": turn_id,
                "user_id": user_id,
                "user_role": user_role,
                "workspace_dir": workspace_dir,
                "conversation_id": conversation_id,
                "model": model,
                "effort": effort,
                "active_tab": active_tab,
            }
            if fallback_prompt is not None and isinstance(agy, ToolboxAgentRunner):
                stream_kwargs["fallback_prompt"] = fallback_prompt
            async for ev in agy.stream_turn(**stream_kwargs):
                etype = ev.get("type")
                if etype == "text_delta":
                    chunk = str(ev.get("text") or "")
                    if chunk:
                        acc_clean += chunk
                        yield {"type": "delta", "text": chunk, "content": acc_clean}
                elif etype in {"tool_start", "tool_end"}:
                    yield {"type": "step", "step": ev.get("step") or ev}
                elif etype == "done":
                    raw_props = [
                        p
                        for p in (ev.get("proposals") or [])
                        if isinstance(p, dict) and p.get("action") in ALLOWED_HEALTH_PROPOSAL_ACTIONS
                    ]
                    yield {
                        **ev,
                        "clean_text": str(ev.get("clean_text") if ev.get("clean_text") is not None else acc_clean),
                        "proposals": raw_props,
                    }
                else:
                    yield ev
            return

        # Backwards-compatible adapter for unit-test FakeRunner classes implementing run_turn()
        sanitizer = StreamingProposalSanitizer(PROPOSAL_FENCE_TAG)
        async for ev in agy.run_turn(
            scope_key=scope_key,
            turn_id=turn_id,
            user_id=user_id,
            user_role=user_role,
            workspace_dir=workspace_dir,
            prompt=prompt,
            conversation_id=conversation_id,
            model=model,
            effort=effort,
            active_tab=active_tab,
        ):
            etype = ev.get("type")
            if etype == "delta":
                safe_content, prop_ev = sanitizer.feed_snapshot(ev.get("content") or "")
                yield {"type": "delta", "content": safe_content}
                if prop_ev:
                    yield {"type": "proposal_building", **prop_ev}
            elif etype == "done":
                clean_md, raw_props = extract_proposals_from_response(ev.get("content") or "")
                yield {**ev, "clean_text": clean_md, "proposals": raw_props}
            else:
                yield ev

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

        def _build_recovery_prompt() -> str:
            full_prompt = build_advisor_prompt(
                user_message=req.message.strip(),
                profile=profile,
                dashboard=dashboard,
                is_followup=False,
                custom_prompt=load_custom_prompt(cfg.data_dir),
            )
            transcript = format_recovery_transcript(prior_msgs)
            return f"{transcript}\n\n{full_prompt}" if transcript else full_prompt

        async def _stream():
            async for ev in _stream_agent_events(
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
                fallback_prompt=_build_recovery_prompt,
            ):
                if ev["type"] == "done":
                    clean_md = str(ev.get("clean_text") or "")
                    raw_proposals = list(ev.get("proposals") or [])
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
                            "model": str(ev.get("model") or model),
                            "duration_seconds": ev.get("duration_seconds", 0),
                            "elapsed_ms": ev.get("elapsed_ms", 0),
                        }
                    )
                else:
                    yield _sse_event(ev)

        return StreamingResponse(
            _stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def _apply_one_proposal_envelope(
        request: Request,
        uid: str,
        prop: dict[str, Any],
        *,
        thread_id: str = "",
    ) -> dict[str, Any]:
        if prop.get("status") == "applied":
            return {
                "ok": True,
                "proposal": prop,
                "result": {},
                "summary": str((prop.get("meta") or {}).get("result_summary") or prop.get("summary") or ""),
                "undoable": bool((prop.get("meta") or {}).get("undoable")),
                "undo_window_seconds": float((prop.get("meta") or {}).get("undo_window_seconds") or 0.0),
                "refresh_hints": list((prop.get("meta") or {}).get("refresh_hints") or []),
            }
        tz = _user_tz(request, uid)
        ctx = _make_proposal_ctx(
            uid,
            tz,
            title=str(prop.get("title") or ""),
            summary=str(prop.get("summary") or ""),
            thread_id=thread_id or str(prop.get("thread_id") or ""),
        )
        try:
            res = proposal_registry.apply_one(prop, context=ctx, raise_on_error=True)
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        updated_prop = _persist_proposal_envelope(uid, res["proposal"])
        return {
            "ok": True,
            "proposal": updated_prop,
            "result": dict(res.get("data") or {}),
            "summary": str(res.get("summary") or ""),
            "undoable": bool(res.get("undoable")),
            "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
            "refresh_hints": list(res.get("refresh_hints") or []),
        }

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
        return _apply_one_proposal_envelope(request, uid, prop)

    @app.post("/api/advisor/apply-proposal")
    def apply_proposal_canonical(
        request: Request,
        body: ApplyProposalRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        lookup_id = (body.proposal_id or body.id or "").strip()
        stored = db.get_proposal(uid, lookup_id) if lookup_id else None
        if stored is not None:
            envelope = stored
        else:
            raw: dict[str, Any] = {"action": body.action.strip(), "payload": body.payload or {}}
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
        return _apply_one_proposal_envelope(request, uid, envelope)

    @app.post("/api/advisor/proposals/batch-apply")
    def batch_apply_proposals(
        request: Request,
        body: BatchApplyProposalsRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        targets: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for pid in body.proposal_ids:
            clean_pid = str(pid or "").strip()
            if not clean_pid or clean_pid in seen_ids:
                continue
            found = db.get_proposal(uid, clean_pid)
            if found is not None:
                targets.append(found)
                seen_ids.add(clean_pid)
        for raw_prop in body.proposals:
            if not isinstance(raw_prop, dict):
                continue
            pid = str(raw_prop.get("id") or "").strip()
            if pid and pid in seen_ids:
                continue
            stored = db.get_proposal(uid, pid) if pid else None
            targets.append(stored if stored is not None else raw_prop)
            if pid:
                seen_ids.add(pid)
        if not targets:
            raise HTTPException(status_code=400, detail="No proposals provided to apply.")

        tz = _user_tz(request, uid)
        applied: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        hints: list[str] = []
        for item in targets:
            if item.get("status") != "pending":
                skipped.append(item)
                continue
            ctx = _make_proposal_ctx(
                uid,
                tz,
                title=str(item.get("title") or ""),
                summary=str(item.get("summary") or ""),
                thread_id=str(item.get("thread_id") or ""),
            )
            res = proposal_registry.apply_one(item, context=ctx, raise_on_error=False)
            persisted = _persist_proposal_envelope(uid, res["proposal"])
            if res.get("ok"):
                applied.append(persisted)
                for h in res.get("refresh_hints") or ():
                    if h not in hints:
                        hints.append(h)
            else:
                failed.append(persisted)
        return {
            "ok": len(failed) == 0,
            "applied": applied,
            "failed": failed,
            "skipped": skipped,
            "count": len(applied),
            "refresh_hints": hints,
        }

    @app.post("/api/advisor/proposals/dismiss")
    def dismiss_proposals_batch(
        body: DismissProposalsRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        ids = [str(pid).strip() for pid in body.proposal_ids if str(pid).strip()]
        if body.proposal_id.strip():
            ids.insert(0, body.proposal_id.strip())
        ids = list(dict.fromkeys(ids))
        if not ids:
            raise HTTPException(status_code=400, detail="No proposal_id provided to dismiss.")
        dismissed: list[dict[str, Any]] = []
        for pid in ids:
            stored = db.get_proposal(uid, pid)
            if stored is None or stored.get("status") != "pending":
                continue
            res = proposal_registry.dismiss_one(stored, reason=body.reason)
            persisted = _persist_proposal_envelope(uid, res["proposal"])
            dismissed.append(persisted)
        return {"ok": True, "dismissed": dismissed, "count": len(dismissed)}

    @app.post("/api/advisor/proposals/{proposal_id}/dismiss")
    def dismiss_proposal(
        proposal_id: str, user: dict[str, Any] = Depends(_current_user)
    ) -> dict[str, Any]:
        uid = user["id"]
        stored = db.get_proposal(uid, proposal_id)
        if not stored:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        if stored.get("status") == "pending":
            res = proposal_registry.dismiss_one(stored)
            updated = _persist_proposal_envelope(uid, res["proposal"])
        else:
            updated = db.set_proposal_status(uid, proposal_id, "dismissed") or stored
        return {"ok": True, "proposal": updated}

    @app.post("/api/advisor/proposals/{proposal_id}/undo")
    def undo_proposal(
        request: Request,
        proposal_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        stored = db.get_proposal(uid, proposal_id)
        if not stored:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        tz = _user_tz(request, uid)
        ctx = _make_proposal_ctx(
            uid,
            tz,
            title=str(stored.get("title") or ""),
            summary=str(stored.get("summary") or ""),
            thread_id=str(stored.get("thread_id") or ""),
        )
        try:
            res = proposal_registry.undo_applied(stored, context=ctx)
        except ProposalUndoExpiredError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        updated = _persist_proposal_envelope(uid, res["proposal"])
        return {
            "ok": True,
            "proposal": updated,
            "summary": str(res.get("summary") or ""),
            "refresh_hints": list(res.get("refresh_hints") or []),
            "data": dict(res.get("data") or {}),
        }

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
            async for ev in _stream_agent_events(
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
                if ev["type"] == "done":
                    clean_md = str(ev.get("clean_text") or "")
                    raw_proposals = list(ev.get("proposals") or [])
                    review = db.create_weekly_review(
                        uid,
                        week_end_date=dashboard["today"],
                        content=clean_md,
                        model=str(ev.get("model") or model),
                    )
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
            async for ev in _stream_agent_events(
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
                if ev["type"] == "done":
                    clean_md = str(ev.get("clean_text") or "")
                    raw_proposals = list(ev.get("proposals") or [])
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
                            "model": str(ev.get("model") or model),
                            "duration_seconds": ev.get("duration_seconds", 0),
                            "elapsed_ms": ev.get("elapsed_ms", 0),
                        }
                    )
                else:
                    yield _sse_event(ev)

        return StreamingResponse(
            _stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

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
