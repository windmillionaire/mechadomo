"""Shared FastAPI route dependencies and helpers for Travel Planner."""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

from fastapi import Depends, HTTPException, Request, Response

from app.config import Settings
from app.db import Database
from app.events import TripEventHub
from app.exports import compute_cost_rollup, resolve_trip_days
from toolbox_core.config import touch_activity

SESSION_COOKIE = "travel_planner_session"
SESSION_SALT = "travel-planner-session-v1"

ADMIN_MODELS: tuple[tuple[str, str], ...] = (
    ("gemini-4-neon-low", "Gemini Neon (Low)"),
    ("gemini-4-neon-medium", "Gemini Neon (Medium)"),
    ("gemini-4-neon-high", "Gemini Neon (High)"),
    ("gemini-4-neon-xhigh", "Gemini Neon (Extra High)"),
    ("gemini-helium-low", "Gemini Helium (Low)"),
    ("gemini-helium-medium", "Gemini Helium (Medium)"),
    ("gemini-helium-high", "Gemini Helium (High)"),
    ("gemini-helium-xhigh", "Gemini Helium (Extra High)"),
)

MEMBER_MODELS: tuple[tuple[str, str], ...] = (
    ("gemini-helium-low", "Gemini Helium (Low)"),
    ("gemini-helium-medium", "Gemini Helium (Medium)"),
    ("gemini-helium-high", "Gemini Helium (High)"),
    ("gemini-helium-xhigh", "Gemini Helium (Extra High)"),
    ("gemini-4-neon-low", "Gemini Neon (Low)"),
    ("gemini-4-neon-medium", "Gemini Neon (Medium)"),
    ("gemini-4-neon-high", "Gemini Neon (High)"),
    ("gemini-4-neon-xhigh", "Gemini Neon (Extra High)"),
)


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Database:
    return request.app.state.db


def get_runner(request: Request) -> Any:
    return request.app.state.runner


def get_extractor(request: Request) -> Any:
    return request.app.state.extractor


def get_event_hub(request: Request) -> TripEventHub:
    return request.app.state.event_hub


def get_current_user(request: Request, response: Response) -> dict[str, Any]:
    return request.app.state.current_user(request, response)


def require_admin(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin access required.")
    return user


def require_csrf(request: Request) -> None:
    if request.headers.get("X-Requested-With") == "TravelPlanner":
        return
    cfg = get_settings(request)
    origin = (request.headers.get("Origin") or "").rstrip("/")
    if origin and origin in {cfg.travel_origin, "http://127.0.0.1:8090", "http://localhost:8090"}:
        return
    raise HTTPException(status_code=403, detail="Missing required request origin header.")


def require_trip(request: Request, trip_id: str, user: dict[str, Any]) -> dict[str, Any]:
    db = get_db(request)
    if not db.user_can_access_trip(trip_id, email=user["email"], role=user["role"]):
        raise HTTPException(status_code=404, detail="Trip not found.")
    trip = db.get_trip(trip_id)
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found.")
    return trip


def touch_app_activity(settings: Settings) -> None:
    touch_activity(settings.activity_touch_path, data_dir=settings.data_dir)


def sse_event(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def resolve_model(
    cfg: Settings,
    user: dict[str, Any],
    requested: str | None,
    trip_model: str,
    workflow: str,
) -> str:
    chosen = (requested if requested is not None else trip_model) or ""
    chosen = chosen.strip()
    if chosen:
        return chosen
    return cfg.resolve_auto_model(user["role"], workflow)


def check_member_budget(cfg: Settings, db: Database, user: dict[str, Any]) -> None:
    if user["role"] != "member":
        return
    limits = cfg.effective_limits()
    mem_tok_lim = int(limits["member_monthly_token_limit"])
    mem_usd_lim = float(limits["member_monthly_usd_limit"])
    app_tok_lim = int(limits["app_monthly_token_limit"])
    app_usd_lim = float(limits["app_monthly_usd_limit"])

    if mem_tok_lim > 0 or mem_usd_lim > 0:
        usage = db.user_monthly_usage(user["id"])
        used_tok = int(usage["input_tokens"]) + int(usage["output_tokens"])
        used_usd = float(usage["estimated_cost_usd"])
        if mem_tok_lim > 0 and used_tok >= mem_tok_lim:
            raise HTTPException(
                status_code=429,
                detail="Monthly token limit reached for this account. Ask your admin to raise the limit.",
            )
        if mem_usd_lim > 0 and used_usd >= mem_usd_lim:
            raise HTTPException(
                status_code=429,
                detail=f"Monthly API budget (${mem_usd_lim:.2f}) reached for this account. Ask your admin to raise the limit.",
            )

    if app_tok_lim > 0 or app_usd_lim > 0:
        app_usage = db.app_monthly_api_usage()
        app_tok = int(app_usage["input_tokens"]) + int(app_usage["output_tokens"])
        app_usd = float(app_usage["estimated_cost_usd"])
        if app_tok_lim > 0 and app_tok >= app_tok_lim:
            raise HTTPException(
                status_code=429,
                detail="App-wide monthly API token limit reached. Ask your admin to raise the limit in Wake Hub.",
            )
        if app_usd_lim > 0 and app_usd >= app_usd_lim:
            raise HTTPException(
                status_code=429,
                detail=f"App-wide monthly API budget (${app_usd_lim:.2f}) reached. Ask your admin to raise the limit in Wake Hub.",
            )


def schedule_bundle(db: Database, trip_id: str) -> dict[str, Any]:
    legs = db.list_legs(trip_id)
    decisions = db.list_decisions(trip_id)
    items = db.list_schedule_items(trip_id)
    days = resolve_trip_days(legs, decisions, items)
    ideas_pool = [it for it in items if not it.get("day_date") and it.get("day_index") is None]
    return {
        "legs": legs,
        "decisions": decisions,
        "schedule_items": items,
        "days": days,
        "ideas_pool": ideas_pool,
        "cost_rollup": compute_cost_rollup(decisions, items),
    }


def compute_dated_legs(legs_specs: list[dict[str, Any]], start_date_str: str) -> list[dict[str, Any]]:
    raw = (start_date_str or "").strip()
    start_dt: date | None = None
    if len(raw) == 10:
        try:
            start_dt = date.fromisoformat(raw)
        except ValueError:
            start_dt = None

    cur = start_dt
    out: list[dict[str, Any]] = []
    for spec in legs_specs:
        entry = dict(spec)
        nights = max(0, int(entry.get("nights") or 0))
        if cur is not None:
            entry["start_date"] = cur.isoformat()
            end_dt = cur + timedelta(days=nights)
            entry["end_date"] = end_dt.isoformat()
            cur = end_dt
        out.append(entry)
    return out
