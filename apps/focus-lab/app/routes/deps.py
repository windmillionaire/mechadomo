from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request, Response

from app.analytics import build_analytics_bundle, suggest_tags_from_history
from app.catalog import EXPERIMENT_CATALOG
from app.config import Settings
from app.db import FocusDB
from app.extractor import MAX_EXTRACT_BYTES
from toolbox_core.auth import TokenSigner
from toolbox_core.bridges import BridgeHub
from toolbox_core.config import check_usage_budget
from toolbox_core.gemini_extract import resolve_media_mime
from toolbox_core.preferences import SuitePrefsDB, effective_suite_tz
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.push import PushBackgroundDispatcher, resolve_push_dispatcher
from toolbox_core.sample_workspace import is_sample_email, is_sample_user
from toolbox_core.tz import resolve_request_tz
from toolbox_core.uploads import parse_multipart_or_json

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass
class AppRuntime:
    """Per-app runtime state attached to ``app.state.runtime``."""

    cfg: Settings
    db: FocusDB
    signer: TokenSigner
    proposal_registry: ProposalRegistry
    coach: Any
    extractor: Any
    suite_prefs_db: SuitePrefsDB | None = None
    push_client: Any = None
    push_dispatcher: PushBackgroundDispatcher | None = None
    bridge_hub: BridgeHub | None = None
    health_sync_cache: dict[str, tuple[float, dict[str, Any]]] = field(default_factory=dict)


HEALTH_SYNC_TTL_SECONDS = 300.0


def sync_health_metrics_for_user(
    rt: AppRuntime,
    user: dict[str, Any],
    metrics_config: list[dict[str, Any]],
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Pull configured read-only daily telemetry metrics from Health Tracker over localhost bridge."""
    hub = rt.bridge_hub
    if hub is None or "health" not in hub.configured_apps():
        return {"configured": False, "connected": False, "synced_points": 0, "available_metrics": []}

    health_metrics = [
        m
        for m in (metrics_config or [])
        if m.get("enabled", True) and m.get("source") == "health" and m.get("health_field")
    ]
    uid = str(user.get("id") or "")
    email = str(user.get("email") or "").strip().lower()
    if not uid or not email:
        return {"configured": True, "connected": False, "synced_points": 0, "available_metrics": []}

    # Keep Sample Workspaces isolated from live/cross-app Health Tracker rows so curated
    # sample sleep curves stay deterministic while still showing Health-syncable metrics.
    if is_sample_user(user) or is_sample_email(email):
        return {
            "configured": True,
            "connected": True,
            "synced_points": 0,
            "available_metrics": [
                {
                    "key": "sleep_hours",
                    "label": "Sleep duration",
                    "unit": "hrs",
                    "direction": "higher",
                    "lag_days": 1,
                    "step": 0.25,
                },
                {
                    "key": "hrv_ms",
                    "label": "HRV",
                    "unit": "ms",
                    "direction": "higher",
                    "lag_days": 1,
                    "step": 1.0,
                },
                {
                    "key": "awakenings",
                    "label": "Night awakenings",
                    "unit": "count",
                    "direction": "lower",
                    "lag_days": 1,
                    "step": 1.0,
                },
            ],
        }

    now_mono = time.monotonic()
    cached = rt.health_sync_cache.get(uid)
    if not force and cached is not None and (now_mono - cached[0]) < HEALTH_SYNC_TTL_SECONDS:
        return cached[1]

    if not force and not health_metrics:
        return {"configured": True, "connected": True, "synced_points": 0, "available_metrics": []}

    try:
        res = hub.fetch_one("health", email=email)
    except Exception:
        return {"configured": True, "connected": False, "synced_points": 0, "available_metrics": []}

    if not res.get("connected"):
        status = {
            "configured": True,
            "connected": False,
            "synced_points": 0,
            "available_metrics": [],
            "reason": str(res.get("reason") or "Health Tracker unreachable"),
        }
        rt.health_sync_cache[uid] = (now_mono, status)
        return status

    data = res.get("data") or {}
    daily_rows = data.get("daily_metrics") or []
    available = data.get("available_metrics") or []

    rows_to_upsert: list[tuple[str, str, float]] = []
    if health_metrics and isinstance(daily_rows, list):
        for day_item in daily_rows:
            if not isinstance(day_item, dict):
                continue
            d_str = str(day_item.get("date") or "")[:10]
            if not d_str:
                continue
            for m in health_metrics:
                hf = str(m.get("health_field") or "")
                raw_val = day_item.get(hf)
                if raw_val is None:
                    continue
                try:
                    rows_to_upsert.append((d_str, str(m["key"]), float(raw_val)))
                except (TypeError, ValueError):
                    continue

    synced = rt.db.bulk_upsert_health_metrics(uid, rows_to_upsert) if rows_to_upsert else 0
    status = {
        "configured": True,
        "connected": True,
        "synced_points": synced,
        "available_metrics": available,
    }
    rt.health_sync_cache[uid] = (now_mono, status)
    return status


def get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


def get_current_user(request: Request, response: Response) -> dict[str, Any]:
    return request.app.state.current_user(request, response)


def validate_date(raw: str | None, fallback: str | None = None) -> str:
    val = (raw or "").strip()[:10]
    if val and DATE_RE.match(val):
        try:
            date.fromisoformat(val)
            return val
        except ValueError:
            pass
    return fallback or date.today().isoformat()


def user_tz(
    rt: AppRuntime,
    request: Request,
    uid: str,
    profile: dict[str, Any] | None = None,
    *,
    user: dict[str, Any] | None = None,
) -> str:
    prof = profile if profile is not None else rt.db.get_profile(uid)
    suite_tz: str | None = None
    if rt.suite_prefs_db is not None:
        email = str(user.get("email") or "").strip().lower() if isinstance(user, dict) else ""
        if not email:
            u_row = rt.db.get_user(uid)
            email = str(u_row.get("email") or "").strip().lower() if u_row else ""
        if email:
            suite_tz = effective_suite_tz(rt.suite_prefs_db.get_prefs(email))
    return resolve_request_tz(request, pinned_tz=prof.get("timezone"), suite_tz=suite_tz)


def fire_focus_push_mark_done(
    rt: AppRuntime,
    user_email: str,
    local_date: str,
    *,
    slot: str = "evening",
) -> None:
    push = rt.push_client
    if push is None or not getattr(push, "configured", False):
        return
    clean_email = str(user_email or "").strip().lower()
    if not clean_email:
        return
    dispatcher = resolve_push_dispatcher(push, rt.push_dispatcher)
    dispatcher.submit_mark_done(push, clean_email, slot, local_date)


def check_usage_limits(rt: AppRuntime, user: dict[str, Any], auth_mode: str) -> None:
    if auth_mode != "api_key":
        return

    def _get_monthly_usage(email: str | None) -> dict[str, Any]:
        usage = rt.db.monthly_usage(user["id"] if email is not None else None)
        return {
            "total_tokens": usage["total_tokens"],
            "cost_usd": usage["total_usd"],
        }

    check_usage_budget(rt.cfg, user, _get_monthly_usage)


async def parse_extract_request(
    request: Request,
    *,
    empty_detail: str,
) -> tuple[bytes, str, str, str, str]:
    """Parse JSON, form-urlencoded, or multipart extract requests via capped streaming parser."""
    parsed = await parse_multipart_or_json(
        request,
        max_file_bytes=MAX_EXTRACT_BYTES,
        max_total_bytes=MAX_EXTRACT_BYTES + 512 * 1024,
        max_files=4,
        allow_json=True,
        file_field_hints=("file", "image", "media"),
        lowercase_field_names=True,
    )
    text = parsed.first_field("text", default="")
    mode = parsed.first_field("mode", default="experiment")
    file_bytes = b""
    mime_type = ""
    filename = ""
    upload = parsed.first_file("file", "image", "media") or parsed.first_file()
    if upload is not None and upload.data:
        file_bytes = upload.data
        filename = upload.filename
        mime_type = resolve_media_mime(upload.content_type, filename)

    if not file_bytes and not text.strip():
        raise HTTPException(status_code=400, detail=empty_detail)
    return file_bytes, mime_type, filename, text, mode


def export_user_workspace(
    rt: AppRuntime,
    user_id: str,
    today_str: str,
    window_days: int = 30,
    tz_name: str = "UTC",
) -> tuple[Path, dict[str, Any]]:
    ws = rt.cfg.user_workspace_dir(user_id)
    since = (date.fromisoformat(today_str) - timedelta(days=max(60, window_days + 14))).isoformat()
    daily_logs = rt.db.list_daily_logs(user_id, since_date=since, limit=150)
    pulses = rt.db.list_pulses(user_id, since_date=since, limit=1200)
    metric_values = rt.db.list_metric_values(user_id, since_date=since, limit=2000)
    experiments = rt.db.list_experiments(user_id)
    checkins = rt.db.list_experiment_checkins(user_id, since_date=since)
    profile = rt.db.get_profile(user_id)
    gm = rt.db.get_goal_and_metrics(user_id)
    facet_config = rt.db.get_facet_config(user_id)
    user_tags = rt.db.list_user_tags(user_id)
    custom_ideas = rt.db.list_custom_ideas(user_id)
    reminders = rt.db.list_reminders(user_id)
    analytics = build_analytics_bundle(
        daily_logs=daily_logs,
        pulses=pulses,
        experiments=experiments,
        checkins=checkins,
        today_str=today_str,
        window_days=window_days,
        user_tags=user_tags,
        metric_values=metric_values,
        metrics_config=gm["metrics"],
        goal_preset=gm["goal_preset"],
        goal_statement=gm["goal_statement"],
        facet_config=facet_config,
        tz_name=tz_name,
    )
    dismissed_slugs = rt.db.list_dismissed_tag_suggestions(user_id)
    tag_suggestions = suggest_tags_from_history(
        pulses=pulses,
        existing_tag_slugs={t["slug"] for t in user_tags} | dismissed_slugs,
    )
    snapshot = {
        "exported_today": today_str,
        "effective_timezone": tz_name,
        "goal_preset": gm["goal_preset"],
        "goal_statement": gm["goal_statement"],
        "metrics_config": gm["metrics"],
        "profile": {
            "timezone": profile["timezone"] or tz_name,
            "pinned_timezone": profile["timezone"],
            "notes": profile["notes"],
        },
        "facet_config": facet_config,
        "user_tags": user_tags,
        "tag_suggestions": tag_suggestions,
        "custom_ideas": custom_ideas,
        "reminders": reminders,
        "analytics": analytics,
        "metric_values": metric_values[:400],
        "entries": pulses[:200],
        "experiment_checkins": checkins[:200],
        "daily_checkins": daily_logs[:60],
        "available_catalog_keys": [item["key"] for item in EXPERIMENT_CATALOG] + [i["key"] for i in custom_ideas],
    }
    (ws / "focus_snapshot.json").write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
    return ws, analytics
