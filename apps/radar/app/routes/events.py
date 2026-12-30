"""Events CRUD, venue saving/linking, and RFC 5545 .ics export routes for Radar."""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from toolbox_core.tz import today_iso_in_tz
from toolbox_core.url_safe import sanitize_http_url

from app.config import Settings
from app.db import RadarDB
from app.ics_export import generate_event_ics
from app.places_verify import verify_place_candidate
from app.routes.deps import (
    get_current_user,
    get_db,
    get_settings,
    resolve_main_hook,
    resolve_radar_tz,
    trigger_radar_daily_summary,
)
from app.routes.schemas import EventCreateRequest, EventUpdateRequest

_FILENAME_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")
_PLACE_URL_FIELDS = ("google_maps_url", "website_url", "source_url")
_EVENT_URL_FIELDS = ("ticket_url", "info_url", "event_url", "source_url")

router = APIRouter()


def _sanitize_place_payload(item: dict[str, Any]) -> dict[str, Any]:
    cleaned = dict(item)
    for fld in _PLACE_URL_FIELDS:
        if fld in cleaned:
            cleaned[fld] = sanitize_http_url(cleaned.get(fld))
    return cleaned


def _sanitize_event_payload(item: dict[str, Any]) -> dict[str, Any]:
    cleaned = dict(item)
    for fld in _EVENT_URL_FIELDS:
        if fld in cleaned:
            cleaned[fld] = sanitize_http_url(cleaned.get(fld))
    linked = cleaned.get("linked_place")
    if isinstance(linked, dict):
        cleaned["linked_place"] = _sanitize_place_payload(linked)
    return cleaned


@router.get("/api/events")
def api_list_events(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
    status: str = Query(default="all"),
    window: str = Query(default="active"),
    month: str = Query(default=""),
    city: str = Query(default=""),
    area: str = Query(default=""),
    neighborhood: str = Query(default=""),
    category: str = Query(default=""),
    tag: str = Query(default=""),
    rating: str = Query(default=""),
    place_id: str = Query(default=""),
    q: str = Query(default=""),
    lat: float | None = Query(default=None),
    lng: float | None = Query(default=None),
    radius_miles: float | None = Query(default=None),
    today: str = Query(default=""),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    eff_today = today.strip() or today_iso_in_tz(resolve_radar_tz(request, user))
    items = db.list_events(
        user["email"],
        status=status,
        window=window,
        month=month,
        city=city,
        area=area,
        neighborhood=neighborhood,
        category=category,
        tag=tag,
        rating=rating,
        place_id=place_id,
        q=q,
        lat=lat,
        lng=lng,
        radius_miles=radius_miles,
        today_iso=eff_today,
    )
    return {"ok": True, "events": [_sanitize_event_payload(item) for item in items]}


@router.post("/api/events")
def api_create_event(
    request: Request,
    body: EventCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    prefs = db.get_preferences(user["email"])
    city = body.city or prefs.get("home_city", "")
    linked_place_id = body.place_id or ""
    saved_venue = None
    if body.also_save_venue and body.venue_name and not linked_place_id:
        saved_venue, _ = db.upsert_place(
            user["email"],
            name=body.venue_name,
            category="Venue & Theater",
            city=city,
            area=body.area,
            neighborhood=body.neighborhood,
            address=body.address,
            lat=body.lat,
            lng=body.lng,
            status="want",
            source="manual",
        )
        linked_place_id = saved_venue["id"]

    try:
        event, created = db.upsert_event(
            user["email"],
            title=body.title,
            category=body.category,
            tags=body.tags,
            place_id=linked_place_id or None,
            venue_name=body.venue_name,
            city=city,
            area=body.area,
            neighborhood=body.neighborhood,
            address=body.address,
            lat=body.lat,
            lng=body.lng,
            start_date=body.start_date,
            end_date=body.end_date,
            start_time=body.start_time,
            end_time=body.end_time,
            recurrence_note=body.recurrence_note,
            ticket_deadline=body.ticket_deadline,
            ticket_url=sanitize_http_url(body.ticket_url),
            info_url=sanitize_http_url(body.info_url),
            cost_note=body.cost_note,
            status=body.status,
            rating=body.rating,
            recommended_by=body.recommended_by,
            source=body.source,
            description=body.description,
            notes=body.notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    trigger_radar_daily_summary(request, user)
    return {
        "ok": True,
        "event": _sanitize_event_payload(event),
        "created": created,
        "saved_venue": _sanitize_place_payload(saved_venue) if saved_venue is not None else None,
        "facets": db.get_facets(user["email"]),
    }


@router.get("/api/events/{event_id}")
def api_get_event(
    event_id: str,
    user: dict[str, Any] = Depends(get_current_user),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    ev = db.get_event(user["email"], event_id)
    if ev is None:
        raise HTTPException(status_code=404, detail="Event not found.")
    return {"ok": True, "event": _sanitize_event_payload(ev)}


@router.patch("/api/events/{event_id}")
def api_update_event(
    request: Request,
    event_id: str,
    body: EventUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    patch = body.model_dump(exclude_unset=True)
    for fld in ("ticket_url", "info_url"):
        if fld in patch and patch[fld] is not None:
            patch[fld] = sanitize_http_url(patch[fld])
    try:
        updated = db.update_event(user["email"], event_id, patch)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="Event not found.")
    trigger_radar_daily_summary(request, user)
    return {"ok": True, "event": _sanitize_event_payload(updated), "facets": db.get_facets(user["email"])}


@router.delete("/api/events/{event_id}")
def api_delete_event(
    request: Request,
    event_id: str,
    user: dict[str, Any] = Depends(get_current_user),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    deleted = db.delete_event(user["email"], event_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Event not found.")
    trigger_radar_daily_summary(request, user)
    return {"ok": True, "deleted": True, "facets": db.get_facets(user["email"])}


@router.post("/api/events/{event_id}/save-venue")
def api_event_save_venue(
    event_id: str,
    user: dict[str, Any] = Depends(get_current_user),
    cfg: Settings = Depends(get_settings),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    ev = db.get_event(user["email"], event_id)
    if ev is None:
        raise HTTPException(status_code=404, detail="Event not found.")
    if not ev["venue_name"]:
        raise HTTPException(status_code=400, detail="Event has no venue name to save.")
    verify_fn = resolve_main_hook("verify_place_candidate", verify_place_candidate)
    cand = verify_fn(
        {
            "name": ev["venue_name"],
            "city": ev["city"],
            "area": ev["area"],
            "neighborhood": ev["neighborhood"],
            "address": ev["address"],
        },
        api_key=cfg.google_places_api_key,
    )
    place, created = db.upsert_place(
        user["email"],
        name=cand.get("name") or ev["venue_name"],
        category=cand.get("suggested_category") or "Venue & Theater",
        city=cand.get("city") or ev["city"],
        area=cand.get("area") or ev["area"],
        neighborhood=cand.get("neighborhood") or ev["neighborhood"],
        address=cand.get("address") or ev["address"],
        lat=cand.get("lat") if cand.get("lat") is not None else ev["lat"],
        lng=cand.get("lng") if cand.get("lng") is not None else ev["lng"],
        google_place_id=cand.get("google_place_id") or "",
        google_maps_url=sanitize_http_url(cand.get("google_maps_url")),
        website_url=sanitize_http_url(cand.get("website_url")),
        business_status=cand.get("business_status") or "unknown",
        status="want",
        source="event_venue",
    )
    updated_event = db.update_event(user["email"], event_id, {"place_id": place["id"]})
    return {
        "ok": True,
        "place": _sanitize_place_payload(place),
        "created": created,
        "event": _sanitize_event_payload(updated_event) if updated_event is not None else None,
        "facets": db.get_facets(user["email"]),
    }


@router.get("/api/events/{event_id}/ics")
def api_event_ics(
    event_id: str,
    user: dict[str, Any] = Depends(get_current_user),
    db: RadarDB = Depends(get_db),
) -> PlainTextResponse:
    ev = db.get_event(user["email"], event_id)
    if ev is None:
        raise HTTPException(status_code=404, detail="Event not found.")
    ics_body = generate_event_ics(_sanitize_event_payload(ev))
    slug = _FILENAME_SAFE_RE.sub("-", ev["title"].lower()).strip("-")[:48] or "radar-event"
    return PlainTextResponse(
        content=ics_body,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{slug}.ics"'},
    )
