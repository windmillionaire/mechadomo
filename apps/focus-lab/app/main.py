from __future__ import annotations

import asyncio
import csv
import io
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
from pydantic import BaseModel, Field

from app.agent_runner import DockerCoachRunner, FocusAgentRunner
from app.analytics import (
    CONTEXT_TAG_LABELS,
    ENERGY_LABELS,
    FOCUS_LABELS,
    MED_FEEL_LABELS,
    MOOD_LABELS,
    build_analytics_bundle,
    build_prescriber_summary_markdown,
    suggest_tags_from_history,
)
from app.auth import SESSION_COOKIE, SESSION_MAX_AGE, AuthError, TokenSigner, verify_google_credential
from app.catalog import CATALOG_BY_KEY, EFFORTS, EXPERIMENT_CATALOG, GOALS, deal_experiments, normalize_effort
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import VALID_MED_EVENTS, FocusDB, new_id, utc_now_iso
from app.extractor import MAX_EXTRACT_BYTES, FocusExtractor
from app.prompts import StreamingProposalSanitizer, build_advisor_prompt, extract_proposals_from_response
from app.proposals import FocusProposalContext, build_proposal_registry
from app.tz import resolve_request_tz, today_in_tz, today_iso_in_tz, validate_tz
from toolbox_core.agent_runner import (
    ToolboxAgentRunner,
    format_recovery_transcript,
    format_sse_event,
)
from toolbox_core.auth import check_queue_owner, healthz_response, install_origin_csrf_middleware
from toolbox_core.bootstrap import register_bootstrap_routes
from toolbox_core.config import touch_activity
from toolbox_core.csv_safe import sanitize_csv_row
from toolbox_core.gemini_extract import ExtractionError, resolve_media_mime
from toolbox_core.overrides import load_custom_prompt
from toolbox_core.proposals import ProposalError, ProposalUndoExpiredError, normalize_proposal
from toolbox_core.ui import (
    manifest_response,
    mount_app_static,
    mount_toolbox_ui,
    sw_response,
    toolbox_ui_head_tags,
)

logger = logging.getLogger("focus.main")

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class GoogleAuthRequest(BaseModel):
    credential: str = Field(min_length=10)


class ProfilePatchRequest(BaseModel):
    timezone: str | None = None
    med_name: str | None = None
    med_typical_dose: str | None = None
    notes: str | None = None


class DailyLogRequest(BaseModel):
    focus: int | None = None
    mood: int | None = None
    energy: int | None = None
    med_status: str = ""
    med_time_slot: str = ""
    med_feel_tags: list[str] = Field(default_factory=list)
    context_tags: list[str] = Field(default_factory=list)
    note: str = ""


class PulseMedEvent(BaseModel):
    med_id: str = ""
    med_name: str = ""
    med_type: str = ""
    event: str = ""


class PulseCreateRequest(BaseModel):
    local_date: str = ""
    occurred_at: str = ""
    time_label: str = ""
    tz: str = ""
    focus: int | None = None
    mood: int | None = None
    energy: int | None = None
    med_event: str = ""
    med_id: str = ""
    med_name: str = ""
    med_events: list[PulseMedEvent] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    activity: str = ""
    note: str = ""
    client_id: str = ""


class PulsePatchRequest(BaseModel):
    local_date: str | None = None
    occurred_at: str | None = None
    time_label: str | None = None
    focus: int | None = None
    mood: int | None = None
    energy: int | None = None
    med_event: str | None = None
    med_id: str | None = None
    med_name: str | None = None
    med_events: list[PulseMedEvent] | None = None
    tags: list[str] | None = None
    activity: str | None = None
    note: str | None = None


class TagCreateRequest(BaseModel):
    label: str = Field(min_length=1, max_length=40)
    slug: str = ""
    category: str = "context"


class TagPatchRequest(BaseModel):
    label: str = Field(min_length=1, max_length=40)
    category: str | None = None


class FacetsPatchRequest(BaseModel):
    facets: dict[str, Any] = Field(default_factory=dict)
    show_meds: bool | None = None
    continuity: str = "mapped"
    value_maps: dict[str, Any] | None = None


class MedicationCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    dose: str = ""
    med_type: str = "stimulant"
    notes: str = ""


class MedicationPatchRequest(BaseModel):
    name: str | None = None
    dose: str | None = None
    med_type: str | None = None
    active: bool | None = None
    notes: str | None = None


class CatalogIdeaCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=140)
    rule_text: str = ""
    why_it_helps: str = ""
    goal: str = "custom"
    effort: str = "low"
    target_days: int = 7


class ExperimentCreateRequest(BaseModel):
    catalog_key: str = ""
    title: str = ""
    rule_text: str = ""
    why_it_helps: str = ""
    goal: str = "custom"
    effort: str = ""
    lift: str = ""
    status: str = "active"
    start_date: str = ""
    target_days: int = 7


class ExperimentPatchRequest(BaseModel):
    title: str | None = None
    rule_text: str | None = None
    why_it_helps: str | None = None
    goal: str | None = None
    effort: str | None = None
    lift: str | None = None
    status: str | None = None
    start_date: str | None = None
    target_days: int | None = None
    verdict_helped: str | None = None
    verdict_effort: str | None = None
    verdict_note: str | None = None
    rotate_days: int | None = None
    rotate_after_date: str | None = None


class ExperimentCheckinRequest(BaseModel):
    local_date: str = ""
    status: str = "done"
    note: str = ""


class OfflineSyncItem(BaseModel):
    kind: str
    client_id: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


class OfflineSyncRequest(BaseModel):
    items: list[OfflineSyncItem] = Field(default_factory=list)


class AdvisorThreadCreateRequest(BaseModel):
    title: str = "Advisor"


class AdvisorChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=3000)
    today: str = ""
    model: str = "auto"
    active_tab: str = ""


class ApplyProposalPayload(BaseModel):
    proposal_id: str = ""
    id: str = ""
    action: str = ""
    action_type: str = ""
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


async def _parse_extract_request(
    request: Request,
    *,
    empty_detail: str,
) -> tuple[bytes, str, str, str, str]:
    """Parse JSON, form-urlencoded, or multipart extract requests (stdlib fallback if python-multipart absent)."""
    content_type = (request.headers.get("content-type") or "").lower()
    text = ""
    mode = "experiment"
    file_bytes = b""
    mime_type = ""
    filename = ""

    if "application/json" in content_type or not content_type:
        try:
            body = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON request body.") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Request body must be a JSON object.")
        text = str(body.get("text") or "")
        mode = str(body.get("mode") or "experiment")
    elif "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        try:
            form = await request.form()
            text = str(form.get("text") or "")
            mode = str(form.get("mode") or "experiment")
            upload = form.get("file") or form.get("image") or form.get("media")
            if upload is not None and hasattr(upload, "read"):
                filename = str(getattr(upload, "filename", "") or "")
                raw_ct = str(getattr(upload, "content_type", "") or "")
                raw_data = await upload.read()
                if raw_data:
                    if len(raw_data) > MAX_EXTRACT_BYTES:
                        raise HTTPException(status_code=413, detail="File exceeds 12 MB limit.")
                    file_bytes = bytes(raw_data)
                    mime_type = resolve_media_mime(raw_ct, filename)
        except (RuntimeError, AssertionError):
            raw_body = await request.body()
            if "application/x-www-form-urlencoded" in content_type:
                parsed_qs = parse_qs(raw_body.decode("utf-8", errors="replace"), keep_blank_values=True)
                text = (parsed_qs.get("text") or [""])[0]
                mode = (parsed_qs.get("mode") or ["experiment"])[0]
            else:
                raw_ct_hdr = request.headers.get("content-type") or ""
                msg = BytesParser(policy=email_default_policy).parsebytes(
                    f"Content-Type: {raw_ct_hdr}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1")
                    + raw_body
                )
                for part in msg.iter_parts():
                    field_name = part.get_param("name", header="content-disposition")
                    if not field_name:
                        continue
                    part_filename = part.get_filename()
                    part_bytes = part.get_payload(decode=True) or b""
                    if part_filename or field_name in {"file", "image", "media"}:
                        if part_bytes:
                            if len(part_bytes) > MAX_EXTRACT_BYTES:
                                raise HTTPException(status_code=413, detail="File exceeds 12 MB limit.") from None
                            file_bytes = part_bytes
                            filename = str(part_filename or "")
                            mime_type = resolve_media_mime(part.get_content_type() or "", filename)
                    elif field_name == "text":
                        text = part_bytes.decode("utf-8", errors="replace")
                    elif field_name == "mode":
                        mode = part_bytes.decode("utf-8", errors="replace")
    else:
        raise HTTPException(status_code=415, detail="Unsupported content type for extraction.")

    if not file_bytes and not text.strip():
        raise HTTPException(status_code=400, detail=empty_detail)
    return file_bytes, mime_type, filename, text, mode


def _sse_event(payload: dict[str, Any]) -> str:
    return format_sse_event(payload)


def _validate_date(raw: str | None, fallback: str | None = None) -> str:
    val = (raw or "").strip()[:10]
    if val and DATE_RE.match(val):
        try:
            date.fromisoformat(val)
            return val
        except ValueError:
            pass
    return fallback or date.today().isoformat()


def _touch_activity(settings: Settings) -> None:
    touch_activity(settings.activity_touch_path, data_dir=settings.data_dir)


def _check_usage_limits(db: FocusDB, cfg: Settings, user: dict[str, Any], auth_mode: str) -> None:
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
            raise HTTPException(status_code=429, detail="Monthly Advisor token budget reached for your account.")
        if member_usd > 0 and user_usage["total_usd"] >= member_usd:
            raise HTTPException(status_code=429, detail="Monthly Advisor spend budget reached for your account.")
    if app_tok > 0 or app_usd > 0:
        app_usage = db.monthly_usage(None)
        if app_tok > 0 and app_usage["total_tokens"] >= app_tok:
            raise HTTPException(status_code=429, detail="Monthly Advisor token budget reached for this app.")
        if app_usd > 0 and app_usage["total_usd"] >= app_usd:
            raise HTTPException(status_code=429, detail="Monthly Advisor spend budget reached for this app.")


def _export_user_workspace(
    db: FocusDB,
    cfg: Settings,
    user_id: str,
    today_str: str,
    window_days: int = 30,
    tz_name: str = "UTC",
) -> tuple[Path, dict[str, Any]]:
    ws = cfg.user_workspace_dir(user_id)
    since = (date.fromisoformat(today_str) - timedelta(days=max(60, window_days))).isoformat()
    daily_logs = db.list_daily_logs(user_id, since_date=since, limit=120)
    pulses = db.list_pulses(user_id, since_date=since, limit=1000)
    experiments = db.list_experiments(user_id)
    checkins = db.list_experiment_checkins(user_id, since_date=since)
    profile = db.get_profile(user_id)
    facet_config = db.get_facet_config(user_id)
    user_tags = db.list_user_tags(user_id)
    medications = db.list_medications(user_id)
    custom_ideas = db.list_custom_ideas(user_id)
    analytics = build_analytics_bundle(
        daily_logs=daily_logs,
        pulses=pulses,
        experiments=experiments,
        checkins=checkins,
        today_str=today_str,
        window_days=window_days,
        user_tags=user_tags,
        medications=medications,
        facet_config=facet_config,
        tz_name=tz_name,
    )
    dismissed_slugs = db.list_dismissed_tag_suggestions(user_id)
    tag_suggestions = suggest_tags_from_history(
        pulses=pulses,
        existing_tag_slugs={t["slug"] for t in user_tags} | dismissed_slugs,
    )
    snapshot = {
        "exported_today": today_str,
        "effective_timezone": tz_name,
        "profile": {
            "timezone": profile["timezone"] or tz_name,
            "pinned_timezone": profile["timezone"],
            "med_name": profile["med_name"],
            "med_typical_dose": profile["med_typical_dose"],
            "notes": profile["notes"],
        },
        "facet_config": facet_config,
        "medications": medications,
        "user_tags": user_tags,
        "tag_suggestions": tag_suggestions,
        "custom_ideas": custom_ideas,
        "analytics": analytics,
        "entries": pulses[:200],
        "experiment_checkins": checkins[:200],
        "legacy_daily_logs": daily_logs[:60],
        "available_catalog_keys": [item["key"] for item in EXPERIMENT_CATALOG] + [i["key"] for i in custom_ideas],
    }
    (ws / "focus_snapshot.json").write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
    return ws, analytics


def create_focus_app(
    settings: Settings | None = None,
    *,
    coach_runner: DockerCoachRunner | Any | None = None,
    extractor: Any = None,
    proposal_undo_window_seconds: float = 10.0,
) -> FastAPI:
    cfg = settings or load_settings()
    db = FocusDB(cfg.db_path)
    signer = TokenSigner(cfg.app_secret_key)
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    coach = coach_runner or FocusAgentRunner(cfg, proposal_registry=proposal_registry)
    ext = extractor or FocusExtractor(cfg)

    app = FastAPI(title="Focus Lab", docs_url=None, redoc_url=None)
    install_origin_csrf_middleware(
        app,
        get_allowed_origins=lambda: (
            cfg.app_origin,
            "http://127.0.0.1:8130",
            "http://localhost:8130",
        ),
    )
    static_dir = Path(__file__).resolve().parent / "static"
    mount_toolbox_ui(app)
    static_url = mount_app_static(app, static_dir)

    def _public_config() -> dict[str, Any]:
        return {
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "wake_origin": cfg.wake_origin,
            "base_domain": cfg.base_domain,
            "has_wake_hub": cfg.has_wake_hub,
            "dev_bypass_enabled": bool(cfg.dev_bypass_email and not cfg.secure_cookies),
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
            "advisor_enabled": bool(cfg.gemini_api_key or cfg.admin_auth_mode == "antigravity"),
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

    def _resolve_session_user(request: Request) -> dict[str, Any] | None:
        token = request.cookies.get(SESSION_COOKIE)
        if not token:
            return None
        payload = signer.verify_session(token)
        if not payload:
            return None
        user = db.get_user(str(payload["uid"]))
        if not user:
            return None
        live_role = cfg.role_for_email(user["email"])
        if not live_role:
            return None
        if live_role != user["role"]:
            user = db.upsert_user(
                email=user["email"],
                name=user["name"],
                picture=user["picture"],
                role=live_role,
            )
        return user

    def _current_user(request: Request) -> dict[str, Any]:
        user = _resolve_session_user(request)
        if not user:
            raise HTTPException(status_code=401, detail="Sign in required.")
        _touch_activity(cfg)
        check_queue_owner(request, user["id"])
        return user

    # ── Health & App Shell ───────────────────────────────────────────────────

    @app.get("/healthz")
    def healthz() -> Response:
        return healthz_response(wake_origin=cfg.wake_origin)

    @app.get("/")
    def index() -> HTMLResponse:
        head_tags = toolbox_ui_head_tags("focus", include_advisor=True, include_importmap=True)
        raw_html = (static_dir / "index.html").read_text(encoding="utf-8")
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
            static_dir / "icon.svg",
            media_type="image/svg+xml",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/manifest.json")
    def manifest() -> Response:
        return manifest_response(static_dir / "manifest.json", static_url)

    @app.get("/sw.js")
    def service_worker() -> Response:
        return sw_response(
            "focus",
            app_static_dir=static_dir,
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
                '"/api/dashboard", "/api/pulses", "/api/catalog/deal", "/api/catalog/all", "/api/experiments"'
                '];\n'
                'self.__TOOLBOX_SW__.offlineHeader = "X-Focus-Offline-Cache";'
            ),
        )

    # ── Auth & Canonical Bootstrap ───────────────────────────────────────────

    def _suite_for_user(user: dict[str, Any]) -> dict[str, Any]:
        return get_suite_apps_for_user(
            email=user["email"],
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="focus",
            base_domain=cfg.base_domain,
            user_role=user.get("role", ""),
        )

    def _capabilities_for_user(user: dict[str, Any]) -> dict[str, Any]:
        return {
            "advisor": bool(cfg.gemini_api_key or cfg.admin_auth_mode == "antigravity"),
            "extract": bool(cfg.gemini_api_key),
            "offline": True,
            "is_admin": str(user.get("role") or "") == "admin",
        }

    register_bootstrap_routes(
        app,
        app_key="focus",
        get_current_user=_current_user,
        suite_builder=_suite_for_user,
        capabilities=_capabilities_for_user,
        extra_builder=lambda _u: {"config": _public_config()},
        also_auth_me=True,
    )

    @app.get("/api/public-config")
    def public_config() -> dict[str, Any]:
        return {
            **_public_config(),
            "app_key": "focus",
            "app_name": "Focus Lab",
        }

    @app.post("/api/auth/google")
    def auth_google(req: GoogleAuthRequest) -> JSONResponse:
        try:
            info = verify_google_credential(req.credential, cfg)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        user = db.upsert_user(
            email=info["email"],
            name=info["name"],
            picture=info["picture"],
            role=info["role"],
        )
        _touch_activity(cfg)
        resp = JSONResponse(
            {
                "ok": True,
                "user": {
                    "id": user["id"],
                    "email": user["email"],
                    "name": user["name"],
                    "picture": user["picture"],
                    "role": user["role"],
                },
                "suite": _suite_for_user(user),
            }
        )
        _set_session_cookie(resp, user)
        return resp

    @app.post("/api/auth/dev-login")
    def auth_dev_login() -> JSONResponse:
        if cfg.secure_cookies or not cfg.dev_bypass_email:
            raise HTTPException(status_code=404, detail="Dev bypass is disabled.")
        role = cfg.role_for_email(cfg.dev_bypass_email) or "admin"
        user = db.upsert_user(
            email=cfg.dev_bypass_email,
            name="Local Dev",
            picture="",
            role=role,
        )
        resp = JSONResponse(
            {
                "ok": True,
                "user": {
                    "id": user["id"],
                    "email": user["email"],
                    "name": user["name"],
                    "picture": user["picture"],
                    "role": user["role"],
                },
                "suite": _suite_for_user(user),
            }
        )
        _set_session_cookie(resp, user)
        return resp

    @app.post("/api/auth/logout")
    def auth_logout() -> JSONResponse:
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(SESSION_COOKIE, path="/")
        return resp

    # ── Profile ──────────────────────────────────────────────────────────────

    def _user_tz(request: Request, uid: str, profile: dict[str, Any] | None = None) -> str:
        prof = profile if profile is not None else db.get_profile(uid)
        return resolve_request_tz(request, pinned_tz=prof.get("timezone"))

    @app.get("/api/profile")
    def get_profile(request: Request, user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        prof = db.get_profile(user["id"])
        return {"profile": {**prof, "effective_timezone": _user_tz(request, user["id"], prof)}}

    @app.patch("/api/profile")
    def patch_profile(
        request: Request,
        req: ProfilePatchRequest,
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
        return {"profile": {**prof, "effective_timezone": _user_tz(request, user["id"], prof)}}

    @app.get("/api/facets")
    def get_facets(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {"facet_config": db.get_facet_config(user["id"])}

    @app.patch("/api/facets")
    def patch_facets(
        req: FacetsPatchRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        raw = req.model_dump(exclude_unset=True)
        updates: dict[str, Any] = {}
        if "facets" in raw:
            updates["facets"] = raw["facets"]
        if "show_meds" in raw:
            updates["show_meds"] = raw["show_meds"]
        updated = db.update_facet_config(
            user["id"],
            updates,
            continuity=req.continuity,
            value_maps=req.value_maps,
        )
        return {"facet_config": updated}

    @app.post("/api/facets/reset")
    def reset_facets(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {"facet_config": db.reset_facet_config(user["id"])}

    # ── Dashboard & Daily Check-In ───────────────────────────────────────────

    @app.get("/api/dashboard")
    def get_dashboard(
        request: Request,
        today: str = Query(default=""),
        window_days: int = Query(default=30, ge=7, le=90),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        profile = db.get_profile(uid)
        tz = _user_tz(request, uid, profile)
        today_str = _validate_date(today, fallback=today_iso_in_tz(tz))
        since = (date.fromisoformat(today_str) - timedelta(days=max(60, window_days))).isoformat()

        daily_logs = db.list_daily_logs(uid, since_date=since, limit=120)
        pulses = db.list_pulses(uid, since_date=since, limit=1000)
        experiments = db.list_experiments(uid)
        checkins = db.list_experiment_checkins(uid, since_date=since)

        today_log = db.get_daily_log(uid, today_str)
        today_pulses = db.list_pulses(uid, local_date=today_str, limit=50)
        all_user_tags = db.list_user_tags(uid, include_inactive=True)
        active_tags = [t for t in all_user_tags if int(t.get("active") or 0) == 1]
        has_hidden_defaults = any(
            t.get("source") == "default" and int(t.get("active") or 0) == 0 for t in all_user_tags
        )
        medications = db.list_medications(uid)
        facet_config = db.get_facet_config(uid)
        dismissed_slugs = db.list_dismissed_tag_suggestions(uid)
        tag_suggestions = suggest_tags_from_history(
            pulses=pulses,
            existing_tag_slugs={t["slug"] for t in active_tags} | dismissed_slugs,
        )
        recent_activities = db.list_recent_activities(uid, limit=24)
        analytics = build_analytics_bundle(
            daily_logs=daily_logs,
            pulses=pulses,
            experiments=experiments,
            checkins=checkins,
            today_str=today_str,
            window_days=window_days,
            user_tags=active_tags,
            medications=medications,
            facet_config=facet_config,
            tz_name=tz,
        )

        f_cfg = facet_config["facets"]
        return {
            "today": today_str,
            "effective_timezone": tz,
            "today_log": today_log,
            "today_pulses": today_pulses,
            "recent_daily_logs": daily_logs[:14],
            "recent_activities": recent_activities,
            "user_tags": active_tags,
            "tag_suggestions": tag_suggestions,
            "has_hidden_defaults": has_hidden_defaults,
            "medications": medications,
            "facet_config": facet_config,
            "analytics": analytics,
            "profile": {**profile, "effective_timezone": tz},
            "meta": {
                "goals": GOALS,
                "efforts": EFFORTS,
                "focus_labels": {int(k): v for k, v in f_cfg["focus"]["options"].items()} if f_cfg.get("focus") else FOCUS_LABELS,
                "mood_labels": {int(k): v for k, v in f_cfg["mood"]["options"].items()} if f_cfg.get("mood") else MOOD_LABELS,
                "energy_labels": {int(k): v for k, v in f_cfg["energy"]["options"].items()} if f_cfg.get("energy") else ENERGY_LABELS,
                "context_tags": CONTEXT_TAG_LABELS,
                "med_feel_tags": MED_FEEL_LABELS,
            },
        }

    @app.put("/api/daily/{local_date}")
    def put_daily_log(
        request: Request,
        local_date: str,
        req: DailyLogRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        tz = _user_tz(request, user["id"])
        day = _validate_date(local_date, fallback=today_iso_in_tz(tz))
        saved = db.upsert_daily_log(user["id"], day, req.model_dump())
        return {"daily_log": saved}

    # ── Anytime Moment Pulses ────────────────────────────────────────────────

    @app.get("/api/pulses")
    def list_pulses(
        request: Request,
        local_date: str = Query(default=""),
        days: int = Query(default=14, ge=1, le=90),
        today: str = Query(default=""),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        tz = _user_tz(request, uid)
        today_fb = today_iso_in_tz(tz)
        if local_date:
            items = db.list_pulses(uid, local_date=_validate_date(local_date, fallback=today_fb))
        else:
            ref_today = date.fromisoformat(_validate_date(today, fallback=today_fb))
            since = (ref_today - timedelta(days=days - 1)).isoformat()
            items = db.list_pulses(uid, since_date=since, limit=1000)
        return {"pulses": items}

    @app.post("/api/pulses")
    def create_pulse(
        request: Request,
        req: PulseCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        tz = _user_tz(request, user["id"])
        data = req.model_dump()
        data["local_date"] = _validate_date(req.local_date, fallback=today_iso_in_tz(tz))
        data["tz"] = validate_tz(req.tz) or tz
        # Server assigns authoritative timestamp unless supplied by an offline queued capture
        if not str(data.get("occurred_at") or "").strip():
            data.pop("occurred_at", None)
        has_valid_med_events = any(
            str(ev.get("event") or "").strip().lower() in (VALID_MED_EVENTS - {""})
            for ev in (data.get("med_events") or [])
            if isinstance(ev, dict)
        )
        has_valid_med_event = str(data.get("med_event") or "").strip().lower() in (VALID_MED_EVENTS - {""})
        if (
            data["focus"] is None
            and data["mood"] is None
            and data["energy"] is None
            and not has_valid_med_event
            and not has_valid_med_events
            and not data["tags"]
            and not str(data["activity"]).strip()
            and not str(data["note"]).strip()
        ):
            raise HTTPException(status_code=400, detail="Select at least one facet, tag, activity, or note.")
        saved = db.create_pulse(user["id"], data)
        return {"pulse": saved}

    @app.patch("/api/pulses/{pulse_id}")
    def patch_pulse(
        pulse_id: str,
        req: PulsePatchRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        updates = req.model_dump(exclude_unset=True)
        if "local_date" in updates and updates["local_date"] is not None:
            updates["local_date"] = _validate_date(str(updates["local_date"]))
        try:
            updated = db.update_pulse(user["id"], pulse_id, updates)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not updated:
            raise HTTPException(status_code=404, detail="Moment not found.")
        return {"pulse": updated}

    @app.delete("/api/pulses/{pulse_id}")
    def delete_pulse(
        pulse_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, bool]:
        if not db.delete_pulse(user["id"], pulse_id):
            raise HTTPException(status_code=404, detail="Moment not found.")
        return {"ok": True}

    # ── Custom Context Tags & Suggestions ────────────────────────────────────

    @app.get("/api/tags")
    def get_tags(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        uid = user["id"]
        all_tags = db.list_user_tags(uid, include_inactive=True)
        active_tags = [t for t in all_tags if int(t.get("active") or 0) == 1]
        has_hidden = any(t.get("source") == "default" and int(t.get("active") or 0) == 0 for t in all_tags)
        pulses = db.list_pulses(uid, limit=250)
        dismissed_slugs = db.list_dismissed_tag_suggestions(uid)
        suggestions = suggest_tags_from_history(
            pulses=pulses,
            existing_tag_slugs={t["slug"] for t in active_tags} | dismissed_slugs,
        )
        return {
            "tags": active_tags,
            "suggestions": suggestions,
            "dismissed_suggestions": sorted(dismissed_slugs),
            "has_hidden_defaults": has_hidden,
        }

    @app.post("/api/tags")
    def create_tag(
        req: TagCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        try:
            tag = db.add_user_tag(
                user["id"],
                label=req.label,
                slug=req.slug,
                category=req.category,
                source="user",
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"tag": tag}

    @app.patch("/api/tags/{slug}")
    def patch_tag(
        slug: str,
        req: TagPatchRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        try:
            updated = db.rename_user_tag(
                user["id"],
                old_slug=slug,
                new_label=req.label,
                category=req.category,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not updated:
            raise HTTPException(status_code=404, detail="Tag not found.")
        return {"tag": updated}

    @app.delete("/api/tags/{slug}")
    def delete_tag(
        slug: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, bool]:
        if not db.remove_user_tag(user["id"], slug):
            raise HTTPException(status_code=404, detail="Tag not found.")
        return {"ok": True}

    @app.post("/api/tags/restore")
    def restore_tags(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {"tags": db.restore_default_tags(user["id"])}

    @app.post("/api/tags/suggestions/{slug}/dismiss")
    def dismiss_tag_suggestion(
        slug: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        try:
            clean = db.dismiss_tag_suggestion(user["id"], slug)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "slug": clean}

    @app.delete("/api/tags/suggestions/{slug}/dismiss")
    def undismiss_tag_suggestion(
        slug: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, bool]:
        db.undismiss_tag_suggestion(user["id"], slug)
        return {"ok": True}

    # ── Medications ──────────────────────────────────────────────────────────

    @app.get("/api/medications")
    def list_medications(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {"medications": db.list_medications(user["id"])}

    @app.post("/api/medications")
    def create_medication(
        req: MedicationCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        try:
            med = db.create_medication(user["id"], req.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"medication": med}

    @app.post("/api/medications/extract")
    async def extract_medication_from_input(
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        file_bytes, mime_type, filename, text, _mode = await _parse_extract_request(
            request, empty_detail="Attach/paste a bottle photo or label text first."
        )
        auth_mode = coach.auth_mode_for_role(user["role"])
        _check_usage_limits(db, cfg, user, auth_mode)
        try:
            res = await asyncio.to_thread(
                ext.extract_medication,
                raw_bytes=file_bytes,
                mime_type=mime_type,
                filename=filename,
                snippet_text=text,
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        return {
            "ok": True,
            "extracted": res.get("extracted") or {},
            "model": str(res.get("model") or "gemini-helium"),
            "photo_purged": bool(file_bytes),
        }

    @app.patch("/api/medications/{med_id}")
    def patch_medication(
        med_id: str,
        req: MedicationPatchRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        updated = db.update_medication(user["id"], med_id, req.model_dump(exclude_none=True))
        if not updated:
            raise HTTPException(status_code=404, detail="Medication not found.")
        return {"medication": updated}

    @app.delete("/api/medications/{med_id}")
    def delete_medication(
        med_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, bool]:
        if not db.delete_medication(user["id"], med_id):
            raise HTTPException(status_code=404, detail="Medication not found.")
        return {"ok": True}

    # ── Offline Queue Batch Sync ─────────────────────────────────────────────

    @app.post("/api/offline/sync")
    def sync_offline(
        request: Request,
        req: OfflineSyncRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        tz = _user_tz(request, uid)
        today_fb = today_iso_in_tz(tz)
        synced: list[str] = []
        errors: list[dict[str, str]] = []
        for item in req.items[:50]:
            try:
                p = item.payload
                if item.kind == "daily_log":
                    day = _validate_date(str(p.get("local_date") or ""), fallback=today_fb)
                    db.upsert_daily_log(uid, day, p)
                elif item.kind == "pulse":
                    pulse_payload = dict(p)
                    pulse_payload["local_date"] = _validate_date(
                        str(p.get("local_date") or ""), fallback=today_fb
                    )
                    pulse_payload["tz"] = validate_tz(str(p.get("tz") or "")) or tz
                    if item.client_id and not pulse_payload.get("client_id"):
                        pulse_payload["client_id"] = item.client_id
                    db.create_pulse(uid, pulse_payload)
                elif item.kind == "experiment_checkin":
                    eid = str(p.get("experiment_id") or "")
                    day = _validate_date(str(p.get("local_date") or ""), fallback=today_fb)
                    status = str(p.get("status") or "done")
                    if status == "clear":
                        db.delete_experiment_checkin(uid, eid, day)
                    else:
                        db.upsert_experiment_checkin(uid, eid, day, status, str(p.get("note") or ""))
                synced.append(item.client_id)
            except Exception as exc:
                errors.append({"client_id": item.client_id, "error": str(exc)})
        return {"synced": synced, "errors": errors}

    # ── Experiment Catalog Dealer & CRUD ─────────────────────────────────────

    @app.get("/api/catalog/deal")
    def get_catalog_deal(
        request: Request,
        goal: str = Query(default="all"),
        effort: str = Query(default=""),
        lift: str = Query(default=""),
        exclude: str = Query(default=""),
        count: int = Query(default=3, ge=1, le=6),
        today: str = Query(default=""),
        window_days: int = Query(default=30, ge=7, le=90),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        tz = _user_tz(request, uid)
        experiments = db.list_experiments(uid)
        existing = {
            str(e["catalog_key"])
            for e in experiments
            if e.get("catalog_key")
        }
        custom_ideas = db.list_custom_ideas(uid)
        today_str = _validate_date(today, fallback=today_iso_in_tz(tz))
        since = (date.fromisoformat(today_str) - timedelta(days=max(60, window_days))).isoformat()
        analytics = build_analytics_bundle(
            daily_logs=db.list_daily_logs(uid, since_date=since, limit=120),
            pulses=db.list_pulses(uid, since_date=since, limit=1000),
            experiments=experiments,
            checkins=db.list_experiment_checkins(uid, since_date=since),
            today_str=today_str,
            window_days=window_days,
            user_tags=db.list_user_tags(uid),
            medications=db.list_medications(uid),
            facet_config=db.get_facet_config(uid),
            tz_name=tz,
        )
        excluded = {k.strip() for k in exclude.split(",") if k.strip()}
        chosen_effort = (effort or lift or "low_medium").strip().lower()
        result = deal_experiments(
            existing_catalog_keys=existing,
            goal=goal.strip().lower(),
            effort=chosen_effort,
            exclude_keys=excluded,
            count=count,
            custom_ideas=custom_ideas,
            analytics=analytics,
        )
        return {**result, "goals": GOALS, "efforts": EFFORTS}

    @app.get("/api/catalog/all")
    def get_catalog_all(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        uid = user["id"]
        existing = {
            str(e["catalog_key"]): e["status"]
            for e in db.list_experiments(uid)
            if e.get("catalog_key")
        }
        custom_ideas = db.list_custom_ideas(uid)
        items = [
            {
                **idea,
                "effort": normalize_effort(idea.get("effort")),
                "is_custom": True,
                "user_status": existing.get(idea["key"], ""),
            }
            for idea in custom_ideas
        ] + [
            {**item, "is_custom": False, "source": "builtin", "user_status": existing.get(item["key"], "")}
            for item in EXPERIMENT_CATALOG
        ]
        return {"items": items, "goals": GOALS, "efforts": EFFORTS}

    @app.post("/api/catalog/ideas")
    def create_catalog_idea(
        req: CatalogIdeaCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        try:
            idea = db.create_custom_idea(user["id"], {**req.model_dump(), "source": "user"})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"idea": idea}

    @app.delete("/api/catalog/ideas/{idea_id}")
    def delete_catalog_idea(
        idea_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, bool]:
        if not db.delete_custom_idea(user["id"], idea_id):
            raise HTTPException(status_code=404, detail="Idea not found.")
        return {"ok": True}

    @app.get("/api/experiments")
    def list_experiments(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {"experiments": db.list_experiments(user["id"])}

    @app.post("/api/experiments")
    def create_experiment(
        request: Request,
        req: ExperimentCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        tz = _user_tz(request, uid)
        data = req.model_dump()
        tpl: dict[str, Any] | None = None
        if req.catalog_key:
            if req.catalog_key in CATALOG_BY_KEY:
                tpl = CATALOG_BY_KEY[req.catalog_key]
            else:
                tpl = next((i for i in db.list_custom_ideas(uid) if i["key"] == req.catalog_key), None)
        if tpl:
            data["title"] = req.title.strip() or tpl["title"]
            data["rule_text"] = req.rule_text.strip() or tpl["rule_text"]
            data["why_it_helps"] = req.why_it_helps.strip() or tpl.get("why_it_helps", "")
            data["goal"] = tpl["goal"]
            data["effort"] = normalize_effort(tpl.get("effort"))
            data["target_days"] = req.target_days or tpl.get("target_days", 7)
        else:
            data["effort"] = normalize_effort(req.effort or req.lift or "low")
        if not str(data.get("title") or "").strip():
            raise HTTPException(status_code=400, detail="Experiment title is required.")
        data["start_date"] = _validate_date(req.start_date, fallback=today_iso_in_tz(tz))
        created = db.create_experiment(uid, data)
        return {"experiment": created}

    @app.post("/api/experiments/extract")
    async def extract_experiment_from_input(
        request: Request,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        file_bytes, mime_type, filename, text, mode = await _parse_extract_request(
            request, empty_detail="Paste a therapy note, ADHD tip screenshot, or idea first."
        )
        auth_mode = coach.auth_mode_for_role(user["role"])
        _check_usage_limits(db, cfg, user, auth_mode)
        clean_mode = "habit" if str(mode or "").strip().lower() == "habit" else "experiment"
        try:
            res = await asyncio.to_thread(
                ext.extract_experiment,
                raw_bytes=file_bytes,
                mime_type=mime_type,
                filename=filename,
                snippet_text=text,
                mode=clean_mode,
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        return {
            "ok": True,
            "extracted": res.get("extracted") or {},
            "model": str(res.get("model") or "gemini-helium"),
            "photo_purged": bool(file_bytes),
        }

    @app.patch("/api/experiments/{experiment_id}")
    def patch_experiment(
        request: Request,
        experiment_id: str,
        req: ExperimentPatchRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        tz = _user_tz(request, user["id"])
        today_dt = today_in_tz(tz)
        updates = req.model_dump(exclude_none=True)
        if "start_date" in updates:
            updates["start_date"] = _validate_date(updates["start_date"], fallback=today_dt.isoformat())
        updated = db.update_experiment(user["id"], experiment_id, updates, today_date=today_dt)
        if not updated:
            raise HTTPException(status_code=404, detail="Experiment not found.")
        return {"experiment": updated}

    @app.delete("/api/experiments/{experiment_id}")
    def delete_experiment(
        experiment_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, bool]:
        if not db.delete_experiment(user["id"], experiment_id):
            raise HTTPException(status_code=404, detail="Experiment not found.")
        return {"ok": True}

    @app.put("/api/experiments/{experiment_id}/checkin")
    def put_experiment_checkin(
        request: Request,
        experiment_id: str,
        req: ExperimentCheckinRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        tz = _user_tz(request, user["id"])
        day = _validate_date(req.local_date, fallback=today_iso_in_tz(tz))
        saved = db.upsert_experiment_checkin(user["id"], experiment_id, day, req.status, req.note)
        if not saved:
            raise HTTPException(status_code=404, detail="Experiment not found.")
        return {"checkin": saved}

    @app.delete("/api/experiments/{experiment_id}/checkin/{local_date}")
    def delete_experiment_checkin(
        request: Request,
        experiment_id: str,
        local_date: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, bool]:
        tz = _user_tz(request, user["id"])
        db.delete_experiment_checkin(
            user["id"], experiment_id, _validate_date(local_date, fallback=today_iso_in_tz(tz))
        )
        return {"ok": True}

    # ── Prescriber / Doctor Visit Summary ────────────────────────────────────

    @app.get("/api/summary/prescriber")
    def get_prescriber_summary(
        request: Request,
        today: str = Query(default=""),
        window_days: int = Query(default=30, ge=7, le=90),
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        profile = db.get_profile(uid)
        tz = _user_tz(request, uid, profile)
        today_str = _validate_date(today, fallback=today_iso_in_tz(tz))
        since = (date.fromisoformat(today_str) - timedelta(days=max(60, window_days))).isoformat()
        daily_logs = db.list_daily_logs(uid, since_date=since, limit=120)
        pulses = db.list_pulses(uid, since_date=since, limit=1000)
        experiments = db.list_experiments(uid)
        checkins = db.list_experiment_checkins(uid, since_date=since)
        facet_config = db.get_facet_config(uid)
        user_tags = db.list_user_tags(uid)
        medications = db.list_medications(uid)
        analytics = build_analytics_bundle(
            daily_logs=daily_logs,
            pulses=pulses,
            experiments=experiments,
            checkins=checkins,
            today_str=today_str,
            window_days=window_days,
            user_tags=user_tags,
            medications=medications,
            facet_config=facet_config,
            tz_name=tz,
        )
        markdown = build_prescriber_summary_markdown(
            profile=profile,
            analytics=analytics,
            daily_logs=daily_logs,
            pulses=pulses,
            medications=medications,
            facet_config=facet_config,
        )
        return {
            "today": today_str,
            "window_days": window_days,
            "markdown": markdown,
            "mood_watch": analytics["mood_watch"],
        }

    # ── Data Portability Export (§5.10) ──────────────────────────────────────

    @app.get("/api/export")
    def export_user_data(
        request: Request,
        format: str = Query(default="json"),
        user: dict[str, Any] = Depends(_current_user),
    ) -> Response:
        uid = user["id"]
        fmt = (format or "json").strip().lower()
        if fmt not in {"json", "csv"}:
            raise HTTPException(status_code=400, detail="Unsupported export format. Use 'json' or 'csv'.")

        tz = _user_tz(request, uid)
        today_local = today_iso_in_tz(tz)
        pulses = db.list_pulses(uid, limit=10000)

        if fmt == "csv":
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(
                [
                    "id",
                    "local_date",
                    "occurred_at",
                    "time_label",
                    "tz",
                    "focus",
                    "mood",
                    "energy",
                    "med_event",
                    "med_name",
                    "med_events",
                    "tags",
                    "activity",
                    "note",
                ]
            )
            for p in pulses:
                med_events_csv = "; ".join(
                    f"{e['med_name']}:{e['event']}" if e.get("med_name") else str(e.get("event") or "")
                    for e in (p.get("med_events") or [])
                    if isinstance(e, dict) and e.get("event")
                )
                writer.writerow(
                    sanitize_csv_row(
                        [
                            p.get("id", ""),
                            p.get("local_date", ""),
                            p.get("occurred_at", ""),
                            p.get("time_label", ""),
                            p.get("tz", ""),
                            "" if p.get("focus") is None else p["focus"],
                            "" if p.get("mood") is None else p["mood"],
                            "" if p.get("energy") is None else p["energy"],
                            p.get("med_event", ""),
                            p.get("med_name", ""),
                            med_events_csv,
                            ",".join(p.get("tags") or []),
                            p.get("activity", ""),
                            p.get("note", ""),
                        ]
                    )
                )
            return Response(
                content=buf.getvalue().encode("utf-8"),
                media_type="text/csv; charset=utf-8",
                headers={
                    "Content-Disposition": f'attachment; filename="focus-export-{today_local}.csv"',
                    "Cache-Control": "no-store",
                    "X-Content-Type-Options": "nosniff",
                },
            )

        profile = db.get_profile(uid)
        payload = {
            "schema_version": 1,
            "app": "focus",
            "exported_at": utc_now_iso(),
            "user": {"id": uid, "email": user["email"]},
            "data": {
                "profile": {
                    "timezone": profile.get("timezone", ""),
                    "effective_timezone": tz,
                    "med_name": profile.get("med_name", ""),
                    "med_typical_dose": profile.get("med_typical_dose", ""),
                    "notes": profile.get("notes", ""),
                },
                "facet_config": db.get_facet_config(uid),
                "medications": db.list_medications(uid),
                "tags": db.list_user_tags(uid, include_inactive=True),
                "dismissed_tag_suggestions": sorted(db.list_dismissed_tag_suggestions(uid)),
                "pulses": pulses,
                "daily_logs": db.list_daily_logs(uid, limit=10000),
                "experiments": db.list_experiments(uid),
                "experiment_checkins": db.list_experiment_checkins(uid),
                "custom_ideas": db.list_custom_ideas(uid, include_archived=True),
            },
        }
        return Response(
            content=json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8"),
            media_type="application/json; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="focus-export-{today_local}.json"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    # ── Optional AI Advisor ──────────────────────────────────────────────────

    @app.get("/api/advisor/threads")
    def list_advisor_threads(user: dict[str, Any] = Depends(_current_user)) -> dict[str, Any]:
        return {"threads": db.list_threads(user["id"])}

    @app.post("/api/advisor/threads")
    def create_advisor_thread(
        req: AdvisorThreadCreateRequest,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        return {"thread": db.create_thread(user["id"], req.title)}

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
        prior_msgs = db.list_messages(uid, thread_id)
        is_followup = bool(th.get("conversation_id") and prior_msgs)
        if not prior_msgs:
            short_title = req.message.strip().splitlines()[0][:64]
            db.update_thread(uid, thread_id, title=short_title or "Advisor")

        db.add_message(uid, thread_id, role="user", content=req.message.strip())
        ws, analytics = _export_user_workspace(db, cfg, uid, today_str, tz_name=tz)
        facet_config = db.get_facet_config(uid)
        user_tags = db.list_user_tags(uid)
        medications = db.list_medications(uid)
        use_shared_runner = isinstance(coach, ToolboxAgentRunner)
        custom_prompt = "" if use_shared_runner else load_custom_prompt(cfg.data_dir)
        prompt = build_advisor_prompt(
            user_message=req.message.strip(),
            profile=profile,
            analytics=analytics,
            user_tags=user_tags,
            medications=medications,
            facet_config=facet_config,
            is_followup=is_followup,
            custom_prompt=custom_prompt,
        )
        model = cfg.resolve_auto_model(user["role"], "chat") if req.model in {"", "auto"} else req.model
        effort = cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort
        turn_id = new_id("trn")

        def _build_recovery_prompt() -> str:
            full_prompt = build_advisor_prompt(
                user_message=req.message.strip(),
                profile=profile,
                analytics=analytics,
                user_tags=user_tags,
                medications=medications,
                facet_config=facet_config,
                is_followup=False,
                custom_prompt=custom_prompt,
            )
            transcript = format_recovery_transcript(prior_msgs)
            return f"{transcript}\n\n{full_prompt}" if transcript else full_prompt

        async def _stream() -> AsyncIterator[str]:
            if use_shared_runner:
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
                        "active_tab": req.active_tab,
                    }
                    if isinstance(coach, ToolboxAgentRunner):
                        stream_kwargs["fallback_prompt"] = _build_recovery_prompt
                    async for ev in coach.stream_turn(**stream_kwargs):
                        if ev.get("type") == "done":
                            clean_md = str(ev.get("clean_text") or ev.get("content") or "")
                            raw_props = list(ev.get("proposals") or [])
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
                                db.create_proposals(uid, thread_id, msg["id"], raw_props)
                                if raw_props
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
                                    **ev,
                                    "type": "done",
                                    "message": msg,
                                    "proposals": saved_props,
                                    "duration_seconds": ev.get("elapsed_s", ev.get("duration_seconds", 0)),
                                }
                            )
                        else:
                            yield _sse_event(ev)
                except Exception as exc:
                    yield _sse_event({"type": "error", "error": str(exc), "message": str(exc)})
                return

            sanitizer = StreamingProposalSanitizer("focus-proposal")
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

        return StreamingResponse(
            _stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def _proposal_ctx(
        request: Request,
        uid: str,
        *,
        fallback_title: str = "",
        fallback_summary: str = "",
    ) -> FocusProposalContext:
        tz = _user_tz(request, uid)
        return FocusProposalContext(
            user_id=uid,
            db=db,
            today_str=today_iso_in_tz(tz),
            fallback_title=fallback_title,
            fallback_summary=fallback_summary,
        )

    def _apply_envelope_for_user(
        request: Request,
        uid: str,
        envelope: dict[str, Any],
        *,
        persisted_id: str | None = None,
    ) -> dict[str, Any]:
        if envelope.get("status") == "applied":
            existing_data = dict(envelope.get("applied_result") or {})
            return {
                "ok": True,
                "action": str(envelope.get("action") or envelope.get("action_type") or ""),
                "proposal": envelope,
                "result": existing_data,
                "summary": str(envelope.get("summary") or ""),
                "undoable": bool(envelope.get("undo_payload") is not None),
                "undo_window_seconds": float(proposal_registry.undo_window_seconds),
                "refresh_hints": ["dashboard"],
                **existing_data,
            }

        ctx = _proposal_ctx(
            request,
            uid,
            fallback_title=str(envelope.get("title") or ""),
            fallback_summary=str(envelope.get("summary") or ""),
        )
        try:
            res = proposal_registry.apply_one(envelope, context=ctx, raise_on_error=True)
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        applied_prop = dict(res["proposal"])
        applied_prop.setdefault("action_type", applied_prop["action"])
        extra_data = dict(res.get("data") or {})
        if persisted_id:
            stored = db.update_proposal_envelope(
                uid,
                persisted_id,
                applied_prop,
                applied_result=extra_data,
            )
            if stored is not None:
                applied_prop = stored
        return {
            "ok": True,
            "action": applied_prop["action"],
            "proposal": applied_prop,
            "result": extra_data,
            "summary": res.get("summary", ""),
            "undoable": bool(res.get("undoable")),
            "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
            "refresh_hints": list(res.get("refresh_hints") or []),
            **extra_data,
        }

    @app.post("/api/advisor/apply-proposal")
    def apply_proposal_canonical(
        request: Request,
        body: ApplyProposalPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        lookup_id = (body.proposal_id or body.id or "").strip()
        stored = db.get_proposal(uid, lookup_id) if lookup_id else None
        if stored is not None:
            return _apply_envelope_for_user(request, uid, stored, persisted_id=stored["id"])

        raw_action = (body.action or body.action_type or "").strip()
        raw: dict[str, Any] = {"action": raw_action, "payload": body.payload or {}}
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
        return _apply_envelope_for_user(request, uid, envelope, persisted_id=None)

    @app.post("/api/advisor/proposals/batch-apply")
    def batch_apply_proposals(
        request: Request,
        body: BatchApplyProposalsPayload,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        targets: list[tuple[dict[str, Any], str | None]] = []
        seen_ids: set[str] = set()
        for pid in body.proposal_ids:
            clean_pid = str(pid or "").strip()
            if not clean_pid or clean_pid in seen_ids:
                continue
            found = db.get_proposal(uid, clean_pid)
            if found is not None:
                targets.append((found, found["id"]))
                seen_ids.add(clean_pid)
        for raw_prop in body.proposals:
            if not isinstance(raw_prop, dict):
                continue
            pid = str(raw_prop.get("id") or "").strip()
            if pid and pid in seen_ids:
                continue
            found = db.get_proposal(uid, pid) if pid else None
            targets.append((found if found is not None else raw_prop, found["id"] if found else None))
            if pid:
                seen_ids.add(pid)

        if not targets:
            raise HTTPException(status_code=400, detail="No proposals provided to apply.")

        applied: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        refresh_hints: list[str] = []
        for env, persisted_id in targets:
            ctx = _proposal_ctx(
                request,
                uid,
                fallback_title=str(env.get("title") or ""),
                fallback_summary=str(env.get("summary") or ""),
            )
            res = proposal_registry.apply_one(env, context=ctx, raise_on_error=False)
            prop_out = dict(res["proposal"])
            prop_out.setdefault("action_type", prop_out.get("action", ""))
            extra_data = dict(res.get("data") or {})
            if persisted_id:
                stored = db.update_proposal_envelope(
                    uid,
                    persisted_id,
                    prop_out,
                    applied_result=extra_data if res.get("ok") else None,
                )
                if stored is not None:
                    prop_out = stored
            if res.get("ok"):
                applied.append(prop_out)
                for hint in res.get("refresh_hints") or []:
                    if hint not in refresh_hints:
                        refresh_hints.append(hint)
            else:
                failed.append(prop_out)

        return {
            "ok": len(failed) == 0,
            "applied": applied,
            "failed": failed,
            "applied_count": len(applied),
            "failed_count": len(failed),
            "refresh_hints": refresh_hints,
        }

    @app.post("/api/advisor/proposals/dismiss")
    def dismiss_proposals_batch(
        body: DismissProposalsPayload,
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
            updated = db.update_proposal_envelope(uid, pid, res["proposal"], applied_result={})
            dismissed.append(updated or res["proposal"])
        return {"ok": True, "dismissed": dismissed, "count": len(dismissed)}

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
        ctx = _proposal_ctx(
            request,
            uid,
            fallback_title=str(stored.get("title") or ""),
            fallback_summary=str(stored.get("summary") or ""),
        )
        try:
            res = proposal_registry.undo_applied(stored, context=ctx)
        except ProposalUndoExpiredError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        updated = db.update_proposal_envelope(uid, proposal_id, res["proposal"]) or res["proposal"]
        return {
            "ok": True,
            "proposal": updated,
            "summary": res.get("summary", ""),
            "refresh_hints": list(res.get("refresh_hints") or []),
            "data": dict(res.get("data") or {}),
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
        return _apply_envelope_for_user(request, uid, prop, persisted_id=prop["id"])

    @app.post("/api/advisor/proposals/{proposal_id}/dismiss")
    def dismiss_proposal(
        proposal_id: str,
        user: dict[str, Any] = Depends(_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        stored = db.get_proposal(uid, proposal_id)
        if not stored:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        res = proposal_registry.dismiss_one(stored)
        marked = db.update_proposal_envelope(uid, proposal_id, res["proposal"], applied_result={})
        return {"ok": True, "proposal": marked or res["proposal"]}

    return app
