"""Now dashboard, facets, taste profile, and user preference routes for Radar."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from app.db import RadarDB
from app.routes.deps import get_current_user, get_db
from app.routes.schemas import PreferencesUpdateRequest

router = APIRouter()


@router.get("/api/now")
def api_now(
    user: dict[str, Any] = Depends(get_current_user),
    today: str = Query(default=""),
    lat: float | None = Query(default=None),
    lng: float | None = Query(default=None),
    radius_miles: float = Query(default=5.0, ge=0.05, le=50.0),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    return db.get_now_dashboard(
        user["email"],
        today_iso=today,
        lat=lat,
        lng=lng,
        radius_miles=radius_miles,
    )


@router.get("/api/facets")
def api_facets(
    user: dict[str, Any] = Depends(get_current_user),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    return db.get_facets(user["email"])


@router.get("/api/taste")
def api_taste(
    user: dict[str, Any] = Depends(get_current_user),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    summary = db.build_taste_summary(user["email"])
    return {
        **summary,
        "passed_places": db.list_places(user["email"], status="passed"),
        "passed_events": db.list_events(user["email"], status="passed"),
    }


@router.patch("/api/preferences")
def api_update_preferences(
    body: PreferencesUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    prefs = db.update_preferences(
        user["email"],
        home_city=body.home_city,
        home_area=body.home_area,
        favorite_areas=body.favorite_areas,
        taste_notes=body.taste_notes,
    )
    return {"ok": True, "preferences": prefs, "facets": db.get_facets(user["email"])}
