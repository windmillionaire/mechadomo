"""Places CRUD, Google Places verification/autocomplete, nearby lookup, and visit log routes."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app.config import Settings
from app.db import RadarDB
from app.places_verify import (
    autocomplete_places,
    get_place_details,
    reverse_geocode_area,
    search_nearby_visitable_places,
    verify_place_candidate,
)
from app.routes.deps import get_current_user, get_db, get_settings, resolve_main_hook
from app.routes.schemas import PlaceCreateRequest, PlaceUpdateRequest, PlaceVisitCreateRequest

router = APIRouter()


@router.get("/api/places/autocomplete")
async def api_places_autocomplete(
    q: str = Query(..., min_length=2, max_length=140),
    city: str = Query(default=""),
    lat: float | None = Query(default=None),
    lng: float | None = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
    cfg: Settings = Depends(get_settings),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    prefs = db.get_preferences(user["email"])
    city_hint = city.strip() or prefs.get("home_city", "")
    autocomplete_fn = resolve_main_hook("autocomplete_places", autocomplete_places)
    suggestions = await asyncio.to_thread(
        autocomplete_fn,
        q,
        api_key=cfg.google_places_api_key,
        city_hint=city_hint,
        lat=lat,
        lng=lng,
    )
    return {
        "ok": True,
        "suggestions": suggestions,
        "google_places_configured": cfg.google_places_configured,
    }


@router.get("/api/places/google-details")
async def api_places_google_details(
    place_id: str = Query(..., min_length=2, max_length=200),
    _user: dict[str, Any] = Depends(get_current_user),
    cfg: Settings = Depends(get_settings),
) -> dict[str, Any]:
    if not cfg.google_places_configured:
        raise HTTPException(status_code=503, detail="GOOGLE_PLACES_API_KEY is not configured.")
    details_fn = resolve_main_hook("get_place_details", get_place_details)
    details = await asyncio.to_thread(
        details_fn,
        place_id,
        api_key=cfg.google_places_api_key,
    )
    if details is None:
        raise HTTPException(status_code=404, detail="Could not resolve Google Place details.")
    return {"ok": True, "details": details}


@router.get("/api/places/reverse-geocode")
async def api_places_reverse_geocode(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lng: float = Query(..., ge=-180.0, le=180.0),
    _user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    reverse_fn = resolve_main_hook("reverse_geocode_area", reverse_geocode_area)
    resolved = await asyncio.to_thread(reverse_fn, lat, lng)
    return {"ok": True, **resolved}


@router.get("/api/places/nearby")
async def api_places_nearby(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lng: float = Query(..., ge=-180.0, le=180.0),
    radius_m: float = Query(default=75.0, ge=30.0, le=1500.0),
    user: dict[str, Any] = Depends(get_current_user),
    cfg: Settings = Depends(get_settings),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    nearby_fn = resolve_main_hook("search_nearby_visitable_places", search_nearby_visitable_places)
    spots, source = await asyncio.to_thread(
        nearby_fn,
        lat,
        lng,
        radius_m=radius_m,
        api_key=cfg.google_places_api_key,
    )
    annotated: list[dict[str, Any]] = []
    for s in spots:
        existing = db.find_matching_place(
            user["email"],
            name=str(s.get("name") or ""),
            city=str(s.get("city") or ""),
            area=str(s.get("area") or ""),
            neighborhood=str(s.get("neighborhood") or ""),
            google_place_id=str(s.get("google_place_id") or ""),
        )
        annotated.append(
            {
                **s,
                "already_saved": existing is not None,
                "saved_place_id": existing["id"] if existing else "",
                "saved_status": existing["status"] if existing else "",
                "saved_rating": existing["rating"] if existing else "",
            }
        )
    return {
        "ok": True,
        "places": annotated,
        "source": source,
        "radius_m": radius_m,
        "google_places_configured": cfg.google_places_configured,
    }


@router.get("/api/places")
def api_list_places(
    user: dict[str, Any] = Depends(get_current_user),
    status: str = Query(default="all"),
    city: str = Query(default=""),
    area: str = Query(default=""),
    neighborhood: str = Query(default=""),
    category: str = Query(default=""),
    tag: str = Query(default=""),
    rating: str = Query(default=""),
    q: str = Query(default=""),
    lat: float | None = Query(default=None),
    lng: float | None = Query(default=None),
    radius_miles: float | None = Query(default=None),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    items = db.list_places(
        user["email"],
        status=status,
        city=city,
        area=area,
        neighborhood=neighborhood,
        category=category,
        tag=tag,
        rating=rating,
        q=q,
        lat=lat,
        lng=lng,
        radius_miles=radius_miles,
    )
    return {"ok": True, "places": items}


@router.post("/api/places")
async def api_create_place(
    body: PlaceCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
    cfg: Settings = Depends(get_settings),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    data = body.model_dump()
    prefs = db.get_preferences(user["email"])
    if not data["city"] and prefs.get("home_city"):
        data["city"] = prefs["home_city"]

    verification_warning = ""
    if body.verify:
        verify_fn = resolve_main_hook("verify_place_candidate", verify_place_candidate)
        verified = await asyncio.to_thread(
            verify_fn,
            data,
            api_key=cfg.google_places_api_key,
        )
        if verified.get("verified"):
            for fld in (
                "google_place_id",
                "address",
                "city",
                "area",
                "neighborhood",
                "lat",
                "lng",
                "google_maps_url",
                "website_url",
                "price_level",
                "business_status",
            ):
                if verified.get(fld) not in (None, "", "unknown") and not data.get(fld):
                    data[fld] = verified[fld]
            if verified.get("business_status") not in (None, "", "unknown"):
                data["business_status"] = verified["business_status"]
        verification_warning = str(verified.get("verification_warning") or "")

    try:
        place, created = db.upsert_place(
            user["email"],
            name=data["name"],
            category=data["category"],
            tags=data["tags"],
            city=data["city"],
            area=data["area"],
            neighborhood=data["neighborhood"],
            address=data["address"],
            lat=data["lat"],
            lng=data["lng"],
            google_place_id=data["google_place_id"],
            google_maps_url=data["google_maps_url"],
            website_url=data["website_url"],
            price_level=data["price_level"],
            business_status=data["business_status"],
            status=data["status"],
            rating=data["rating"],
            pass_reason=data["pass_reason"],
            recommended_by=data["recommended_by"],
            source=data["source"],
            description=data["description"],
            notes=data["notes"],
            log_visit_date=data["log_visit_date"],
            log_visit_note=data["log_visit_note"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "ok": True,
        "place": place,
        "created": created,
        "warning": verification_warning,
        "facets": db.get_facets(user["email"]),
    }


@router.get("/api/places/{place_id}")
def api_get_place(
    place_id: str,
    user: dict[str, Any] = Depends(get_current_user),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    place = db.get_place(user["email"], place_id, include_visits=True)
    if place is None:
        raise HTTPException(status_code=404, detail="Place not found.")
    linked_events = db.list_events(user["email"], place_id=place_id, window="all")
    return {"ok": True, "place": place, "events": linked_events}


@router.patch("/api/places/{place_id}")
def api_update_place(
    place_id: str,
    body: PlaceUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    patch = body.model_dump(exclude_unset=True)
    try:
        updated = db.update_place(user["email"], place_id, patch)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="Place not found.")
    return {"ok": True, "place": updated, "facets": db.get_facets(user["email"])}


@router.delete("/api/places/{place_id}")
def api_delete_place(
    place_id: str,
    user: dict[str, Any] = Depends(get_current_user),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    deleted = db.delete_place(user["email"], place_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Place not found.")
    return {"ok": True, "deleted": True, "facets": db.get_facets(user["email"])}


@router.post("/api/places/{place_id}/verify")
async def api_verify_place(
    place_id: str,
    user: dict[str, Any] = Depends(get_current_user),
    cfg: Settings = Depends(get_settings),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    existing = db.get_place(user["email"], place_id, include_visits=True)
    if existing is None:
        raise HTTPException(status_code=404, detail="Place not found.")
    verify_fn = resolve_main_hook("verify_place_candidate", verify_place_candidate)
    verified = await asyncio.to_thread(
        verify_fn,
        existing,
        api_key=cfg.google_places_api_key,
    )
    patch: dict[str, Any] = {}
    for fld in (
        "google_place_id",
        "address",
        "city",
        "area",
        "neighborhood",
        "lat",
        "lng",
        "google_maps_url",
        "website_url",
        "price_level",
        "business_status",
    ):
        val = verified.get(fld)
        if val not in (None, "", "unknown"):
            patch[fld] = val
    updated = db.update_place(user["email"], place_id, patch) if patch else existing
    return {
        "ok": True,
        "place": updated,
        "verified": bool(verified.get("verified")),
        "source": str(verified.get("verification_source") or "unverified"),
        "warning": str(verified.get("verification_warning") or ""),
    }


@router.post("/api/places/{place_id}/visits")
def api_add_place_visit(
    place_id: str,
    body: PlaceVisitCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    res = db.add_place_visit(
        user["email"],
        place_id,
        visited_on=body.visited_on,
        notes=body.notes,
        rating=body.rating,
    )
    if res is None:
        raise HTTPException(status_code=404, detail="Place not found.")
    place, visit = res
    return {"ok": True, "place": place, "visit": visit}


@router.delete("/api/places/{place_id}/visits/{visit_id}")
def api_delete_place_visit(
    place_id: str,
    visit_id: str,
    user: dict[str, Any] = Depends(get_current_user),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    place = db.delete_place_visit(user["email"], place_id, visit_id)
    if place is None:
        raise HTTPException(status_code=404, detail="Place not found.")
    return {"ok": True, "place": place}
