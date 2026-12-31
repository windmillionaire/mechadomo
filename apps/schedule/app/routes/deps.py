"""Shared runtime dependencies, form parsing, board projection, and quota helpers for Schedule routes."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from fastapi import HTTPException, Request, Response

from app.config import Settings, get_suite_apps_for_user
from app.db import ScheduleDB
from app.planner import compute_day_capacity, date_range_iso, summarize_day
from toolbox_core.auth import TokenSigner, is_dev_bypass_allowed
from toolbox_core.config import check_usage_budget
from toolbox_core.gemini_extract import DEFAULT_MAX_MEDIA_BYTES
from toolbox_core.preferences import SuitePrefsDB, effective_suite_tz
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.tz import resolve_request_tz, today_iso_in_tz
from toolbox_core.uploads import parse_multipart_or_json

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass
class AppRuntime:
    cfg: Settings
    db: ScheduleDB
    signer: TokenSigner
    proposal_registry: ProposalRegistry
    runner: Any
    applied_proposals_cache: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)


def get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


def get_current_user(request: Request, response: Response) -> dict[str, Any]:
    return request.app.state.current_user(request, response)


def validate_date(raw: str) -> str:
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


def parse_backlog_ids_list(raw_items: list[str]) -> list[str]:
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


async def parse_form_or_multipart(
    request: Request,
    *,
    max_file_bytes: int = DEFAULT_MAX_MEDIA_BYTES,
) -> tuple[dict[str, list[str]], tuple[bytes, str, str] | None]:
    """Parse multipart/form-data or application/x-www-form-urlencoded with streaming byte caps."""
    parsed = await parse_multipart_or_json(
        request,
        max_file_bytes=max_file_bytes,
        max_files=4,
        allow_json=False,
        file_field_hints=("file", "image", "media"),
        lowercase_field_names=True,
    )
    upload = parsed.first_file("file", "image", "media") or parsed.first_file()
    uploaded = (upload.data, upload.content_type, upload.filename) if upload is not None else None
    return parsed.fields, uploaded


def user_today(request: Request, db: ScheduleDB, user_id: str, *, user_email: str = "") -> str:
    prof = db.get_profile(user_id)
    suite_tz: str | None = None
    prefs_db = getattr(request.app.state, "suite_prefs_db", None)
    if isinstance(prefs_db, SuitePrefsDB):
        email = (user_email or "").strip().lower()
        if not email:
            u_row = db.get_user(user_id)
            email = str((u_row or {}).get("email") or "").strip().lower()
        if email:
            suite_tz = effective_suite_tz(prefs_db.get_prefs(email))
    tz_name = resolve_request_tz(
        request,
        suite_tz=suite_tz,
        fallback_tz=prof.get("timezone") or None,
    )
    return today_iso_in_tz(tz_name)


def active_preset(db: ScheduleDB, user_id: str, profile: dict[str, Any]) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    presets = db.list_presets(user_id)
    active = next((p for p in presets if p["id"] == profile.get("active_preset_id")), None)
    if not active and presets:
        active = presets[0]
    return active, presets


def build_board_payload(
    db: ScheduleDB,
    user_id: str,
    *,
    today_iso: str,
    start_iso: str,
    days: int,
) -> dict[str, Any]:
    profile = db.get_profile(user_id)
    preset, presets = active_preset(db, user_id, profile)
    dates = date_range_iso(start_iso, days)
    day_settings = db.list_day_settings(user_id, start_date=dates[0], end_date=dates[-1])
    all_tasks = db.list_tasks(user_id, statuses=("todo", "done"))

    # Enrich parent / sub-chunk progress rollups across all todo & done tasks (regardless of date window).
    tasks_by_id: dict[str, dict[str, Any]] = {t["id"]: t for t in all_tasks}
    children_by_parent: dict[str, list[dict[str, Any]]] = {}
    for t in all_tasks:
        pid = t.get("parent_id")
        if pid and pid in tasks_by_id:
            children_by_parent.setdefault(pid, []).append(t)

    task_parents: dict[str, dict[str, Any]] = {}
    for pid, kids in children_by_parent.items():
        kids.sort(key=lambda k: (int(k.get("sort_order") or 0), str(k.get("created_at") or "")))
        parent = tasks_by_id[pid]
        total = len(kids)
        done = sum(1 for k in kids if k["status"] == "done")
        total_mins = sum(max(0, int(k.get("est_minutes") or 0)) for k in kids)
        done_mins = sum(max(0, int(k.get("est_minutes") or 0)) for k in kids if k["status"] == "done")
        pct = int(round((done / total) * 100)) if total > 0 else 0
        progress = {
            "done": done,
            "total": total,
            "done_mins": done_mins,
            "total_mins": total_mins,
            "pct": pct,
        }
        parent["chunk_progress"] = progress
        parent_summary = {
            "id": parent["id"],
            "title": parent["title"],
            "status": parent["status"],
            "scheduled_date": parent["scheduled_date"],
            **progress,
        }
        parent["subtasks"] = [
            {
                "id": k["id"],
                "parent_id": k["parent_id"],
                "title": k["title"],
                "notes": k["notes"],
                "status": k["status"],
                "est_minutes": int(k["est_minutes"]),
                "scheduled_date": k["scheduled_date"],
                "time_slot": k["time_slot"],
                "tier": k["tier"],
                "tag": k["tag"],
                "effort": k["effort"],
                "due_date": k["due_date"],
                "rollover_count": int(k["rollover_count"]),
                "parent_summary": parent_summary,
            }
            for k in kids
        ]
        for k in kids:
            k["parent_summary"] = parent_summary
        task_parents[pid] = parent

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
            preset=preset,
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
            preset=preset,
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
        "active_preset": preset,
        "presets": presets,
        "carryover": carryover,
        "days": days_out,
        "backlog": backlog,
        "task_parents": task_parents,
    }


def horizon_capacities_and_load(
    db: ScheduleDB,
    user_id: str,
    *,
    horizon_start: str,
    horizon_days: int,
    day_overrides: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int], dict[str, int]]:
    profile = db.get_profile(user_id)
    preset, _ = active_preset(db, user_id, profile)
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
                preset=preset,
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


def check_usage_limits(
    db: ScheduleDB,
    cfg: Settings,
    user: dict[str, Any],
    *,
    api_key_call: bool = False,
) -> None:
    if not api_key_call and user["role"] == "admin":
        return

    def _usage_for(key: str | None) -> dict[str, Any]:
        usage = db.monthly_usage(None if key is None else user["id"])
        return {
            "total_tokens": usage["total_tokens"],
            "cost_usd": usage["estimated_usd"],
        }

    effective_user = {**user, "role": "member"} if api_key_call else user
    check_usage_budget(cfg, effective_user, _usage_for)


def public_config_payload(cfg: Settings, request: Request | None = None) -> dict[str, Any]:
    return {
        "app_key": cfg.app_key,
        "app_name": cfg.app_name,
        "tagline": cfg.tagline,
        "google_oauth_client_id": cfg.google_oauth_client_id,
        "google_client_id": cfg.google_oauth_client_id,
        "dev_bypass_active": is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request),
        "sentry_dsn": cfg.sentry_frontend_dsn,
        "sentry_environment": cfg.sentry_environment,
        "sentry_release": cfg.sentry_release,
    }


def capabilities_for_user(
    cfg: Settings,
    user: dict[str, Any],
    request: Request | None = None,
) -> dict[str, Any]:
    role = str(user.get("role") or "member")
    return {
        "gemini_configured": bool(cfg.gemini_api_key),
        "admin_subscription_active": role == "admin" and cfg.admin_auth_mode != "api_key",
        "dev_bypass": is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request),
    }


def extra_bootstrap_for_user(
    cfg: Settings,
    db: ScheduleDB,
    user: dict[str, Any],
    request: Request | None = None,
) -> dict[str, Any]:
    return {
        "profile": db.get_profile(user["id"]),
        "google_client_id": cfg.google_oauth_client_id,
        "dev_bypass": is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request),
        "sentry_dsn": cfg.sentry_frontend_dsn,
        "sentry_environment": cfg.sentry_environment,
        "sentry_release": cfg.sentry_release,
    }


def suite_for_user(cfg: Settings, user: dict[str, Any]) -> dict[str, Any]:
    return get_suite_apps_for_user(
        user["email"],
        cfg.allowlist_file,
        cfg.wake_origin,
        "schedule",
        base_domain=cfg.base_domain,
        user_role=user["role"],
        root_dir=cfg.root_dir,
    )
