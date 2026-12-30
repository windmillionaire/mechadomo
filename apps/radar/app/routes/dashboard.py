"""Now dashboard, facets, taste profile, user preference, and JSON export routes for Radar."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from toolbox_core.preferences import SuitePrefsDB
from toolbox_core.tz import today_iso_in_tz

from app.db import RadarDB
from app.routes.deps import get_current_user, get_db, get_suite_prefs_db, resolve_radar_tz
from app.routes.schemas import PreferencesUpdateRequest

router = APIRouter()


@router.get("/api/now")
def api_now(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
    today: str = Query(default=""),
    lat: float | None = Query(default=None),
    lng: float | None = Query(default=None),
    radius_miles: float | None = Query(default=None, ge=0.05, le=50.0),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    eff_today = today.strip() or today_iso_in_tz(resolve_radar_tz(request, user))
    eff_radius = (
        float(radius_miles)
        if radius_miles is not None
        else float(db.get_preferences(user["email"]).get("default_radius_miles") or 5.0)
    )
    return db.get_now_dashboard(
        user["email"],
        today_iso=eff_today,
        lat=lat,
        lng=lng,
        radius_miles=eff_radius,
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
    suite_prefs_db: SuitePrefsDB = Depends(get_suite_prefs_db),
) -> dict[str, Any]:
    prefs = db.update_preferences(
        user["email"],
        home_city=body.home_city,
        home_area=body.home_area,
        favorite_areas=body.favorite_areas,
        taste_notes=body.taste_notes,
    )
    suite_patch: dict[str, Any] = {}
    if body.home_city is not None:
        suite_patch["home_city"] = prefs["home_city"]
    if body.home_area is not None:
        suite_patch["home_area"] = prefs["home_area"]
    if suite_patch:
        suite_prefs_db.update_prefs(user["email"], suite_patch)
        prefs = db.get_preferences(user["email"])
    return {"ok": True, "preferences": prefs, "facets": db.get_facets(user["email"])}


@router.get("/api/export")
def api_export(
    request: Request,
    format: str = Query(default="json"),
    user: dict[str, Any] = Depends(get_current_user),
    db: RadarDB = Depends(get_db),
) -> JSONResponse:
    fmt = format.strip().lower()
    if fmt != "json":
        raise HTTPException(status_code=400, detail="Only format='json' is supported.")
    eff_today = today_iso_in_tz(resolve_radar_tz(request, user))
    payload = db.export_user_data(user["email"], today_iso=eff_today)
    return JSONResponse(
        content=payload,
        headers={
            "Content-Disposition": 'attachment; filename="radar-export.json"',
            "Cache-Control": "no-store",
        },
    )
