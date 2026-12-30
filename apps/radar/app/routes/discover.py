"""Multimodal quick-add, capture extract, and AI Discover routes for Radar."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from toolbox_core.gemini_extract import (
    DEFAULT_MAX_MEDIA_BYTES,
    ExtractionError,
    extract_structured_json_with_usage,
    register_extract_endpoint,
)
from toolbox_core.uploads import parse_multipart_or_json

from app.config import Settings
from app.db import RadarDB
from app.places_verify import expand_google_maps_short_links
from app.radar_ai import (
    CAPTURE_EXTRACT_SCHEMA,
    build_capture_extract_prompt,
    discover_events,
    discover_places,
    postprocess_capture_extract,
)
from app.routes.deps import (
    check_radar_usage_budget,
    get_current_user,
    get_db,
    get_settings,
    resolve_main_hook,
)
from app.routes.schemas import DiscoverRequest

router = APIRouter()


async def _parse_quick_add_request(request: Request) -> dict[str, Any]:
    """Parse JSON, form-urlencoded, or multipart quick-add payloads with streaming byte caps."""
    parsed = await parse_multipart_or_json(
        request,
        max_file_bytes=DEFAULT_MAX_MEDIA_BYTES,
        max_files=4,
        allow_json=True,
        file_field_hints=("file", "image", "media"),
        lowercase_field_names=True,
    )
    entity_hint = parsed.first_field("entity_hint", "kind", default="auto")
    query = parsed.first_field("query")
    text = parsed.first_field("text")
    status = parsed.first_field("status", default="want")
    rating = parsed.first_field("rating")

    upload = parsed.first_file("file", "image", "media") or parsed.first_file()
    media_bytes: bytes | None = None
    mime_type = ""
    filename = ""
    if upload is not None and upload.data:
        media_bytes = upload.data
        mime_type = upload.content_type
        filename = upload.filename

    combined = (query or text or "").strip()[:4000]
    return {
        "entity_hint": entity_hint.strip().lower() or "auto",
        "text": combined,
        "status": status.strip().lower() or "want",
        "rating": rating.strip(),
        "media_bytes": media_bytes,
        "mime_type": mime_type,
        "filename": filename,
    }


def register_radar_extract_route(
    app: FastAPI,
    *,
    cfg: Settings,
    db: RadarDB,
    get_current_user_dep: Callable[..., Any],
) -> None:
    def _extract_prompt_for_user(user: dict[str, Any]) -> str:
        prefs = db.get_preferences(user["email"])
        return build_capture_extract_prompt(
            home_city=prefs.get("home_city", ""),
            home_area=prefs.get("home_area", ""),
        )

    def _extract_postprocess(raw: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
        prefs = db.get_preferences(user["email"])
        return postprocess_capture_extract(
            raw,
            settings=cfg,
            home_city=prefs.get("home_city", ""),
        )

    def _record_extract_usage(user: dict[str, Any], model_used: str, usage: dict[str, int]) -> None:
        db.record_usage(
            user["email"],
            workflow="capture_extract",
            model=model_used,
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            cached_tokens=int(usage.get("cached_tokens") or 0),
        )

    register_extract_endpoint(
        app,
        "/api/extract",
        schema=CAPTURE_EXTRACT_SCHEMA,
        system_prompt=_extract_prompt_for_user,
        get_current_user=get_current_user_dep,
        model=lambda: cfg.fast_model,
        postprocess=_extract_postprocess,
        api_key_getter=lambda: cfg.gemini_api_key,
        check_budget=lambda u: check_radar_usage_budget(cfg, db, u),
        record_usage=_record_extract_usage,
    )


@router.post("/api/quick-add")
async def api_quick_add(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
    cfg: Settings = Depends(get_settings),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    """One-step multimodal AI research + Google Places verify + save (matches Picks quick-add)."""
    req_data = await _parse_quick_add_request(request)
    raw_text = req_data["text"]
    media_bytes = req_data["media_bytes"]
    if not raw_text and not media_bytes:
        raise HTTPException(
            status_code=400,
            detail="Enter a place/event name, link, details, or attach a photo/PDF first.",
        )
    check_radar_usage_budget(cfg, db, user)
    prefs = db.get_preferences(user["email"])
    hint = req_data["entity_hint"]
    if hint not in {"auto", "place", "event"}:
        hint = "auto"

    prompt = build_capture_extract_prompt(
        home_city=prefs.get("home_city", ""),
        home_area=prefs.get("home_area", ""),
        entity_hint=hint,
    )
    expand_fn = resolve_main_hook("expand_google_maps_short_links", expand_google_maps_short_links)
    enriched_text = await asyncio.to_thread(expand_fn, raw_text) if raw_text else ""
    extract_fn = resolve_main_hook("extract_structured_json_with_usage", extract_structured_json_with_usage)
    try:
        raw_extracted, usage = await asyncio.to_thread(
            extract_fn,
            api_key=cfg.gemini_api_key,
            system_prompt=prompt,
            response_schema=CAPTURE_EXTRACT_SCHEMA,
            text=enriched_text,
            media_bytes=media_bytes,
            mime_type=req_data["mime_type"],
            filename=req_data["filename"],
            model=cfg.fast_model,
        )
    except ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    if usage:
        db.record_usage(
            user["email"],
            workflow="quick_add",
            model=cfg.fast_model,
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            cached_tokens=usage.get("cached_tokens", 0),
        )

    processed = await asyncio.to_thread(
        postprocess_capture_extract,
        raw_extracted,
        settings=cfg,
        home_city=prefs.get("home_city", ""),
        entity_hint=hint,
    )
    fields = processed["fields"]
    warnings = list(processed.get("warnings") or [])
    entity_type = fields["entity_type"]
    item_name = (fields.get("name") or raw_text.splitlines()[0][:120]).strip()
    if not item_name:
        raise HTTPException(status_code=422, detail="Could not identify a place or event name.")

    req_status = req_data["status"]
    req_rating = req_data["rating"]

    if entity_type == "event":
        ev_status = req_status if req_status in {"want", "ticketed", "attended", "missed", "passed"} else "want"
        if req_status == "visited":
            ev_status = "attended"
        ev_rating = req_rating if ev_status == "attended" else ""
        saved_event, created = db.upsert_event(
            user["email"],
            title=item_name,
            category=fields.get("category") or "Exhibit & Art",
            tags=fields.get("tags_list") or [],
            venue_name=fields.get("venue_name") or "",
            city=fields.get("city") or prefs.get("home_city", ""),
            area=fields.get("area") or "",
            neighborhood=fields.get("neighborhood") or "",
            address=fields.get("address") or "",
            lat=fields.get("lat"),
            lng=fields.get("lng"),
            start_date=fields.get("start_date") or "",
            end_date=fields.get("end_date") or "",
            start_time=fields.get("start_time") or "",
            end_time=fields.get("end_time") or "",
            recurrence_note=fields.get("recurrence_note") or "",
            ticket_deadline=fields.get("ticket_deadline") or "",
            ticket_url=fields.get("ticket_url") or "",
            info_url=fields.get("info_url") or "",
            cost_note=fields.get("cost_note") or "",
            status=ev_status,
            rating=ev_rating,
            recommended_by=fields.get("recommended_by") or "",
            source="quick_add",
            description=fields.get("description") or "",
            notes=fields.get("notes") or "",
        )
        return {
            "ok": True,
            "entity_type": "event",
            "event": saved_event,
            "created": created,
            "warnings": warnings,
            "facets": db.get_facets(user["email"]),
        }

    pl_status = req_status if req_status in {"want", "visited", "passed"} else "want"
    if req_status == "attended":
        pl_status = "visited"
    pl_rating = req_rating if pl_status == "visited" else ""
    saved_place, created = db.upsert_place(
        user["email"],
        name=item_name,
        category=fields.get("category") or "Restaurant",
        tags=fields.get("tags_list") or [],
        city=fields.get("city") or prefs.get("home_city", ""),
        area=fields.get("area") or "",
        neighborhood=fields.get("neighborhood") or "",
        address=fields.get("address") or "",
        lat=fields.get("lat"),
        lng=fields.get("lng"),
        google_place_id=fields.get("google_place_id") or "",
        google_maps_url=fields.get("google_maps_url") or "",
        website_url=fields.get("website_url") or "",
        price_level=fields.get("price_level") or "",
        business_status=fields.get("business_status") or "unknown",
        status=pl_status,
        rating=pl_rating,
        recommended_by=fields.get("recommended_by") or "",
        source="quick_add",
        description=fields.get("description") or "",
        notes=fields.get("notes") or "",
    )
    return {
        "ok": True,
        "entity_type": "place",
        "place": saved_place,
        "created": created,
        "warnings": warnings,
        "facets": db.get_facets(user["email"]),
    }


@router.post("/api/discover")
async def api_discover(
    body: DiscoverRequest,
    user: dict[str, Any] = Depends(get_current_user),
    cfg: Settings = Depends(get_settings),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    kind = "event" if body.kind.strip().lower() == "event" else "place"
    if kind == "place" or body.live_web:
        check_radar_usage_budget(cfg, db, user)
    try:
        if kind == "event":
            discover_events_fn = resolve_main_hook("discover_events", discover_events)
            return await asyncio.to_thread(
                discover_events_fn,
                settings=cfg,
                db=db,
                user_email=user["email"],
                query=body.query,
                location=body.location,
                city=body.city,
                area=body.area,
                neighborhood=body.neighborhood,
                category=body.category,
                window=body.window,
                month=body.month,
                surprise=body.surprise,
                exclude_names=body.exclude_names,
                live_web=body.live_web,
                today_iso=body.today,
            )
        discover_places_fn = resolve_main_hook("discover_places", discover_places)
        return await asyncio.to_thread(
            discover_places_fn,
            settings=cfg,
            db=db,
            user_email=user["email"],
            query=body.query,
            location=body.location,
            city=body.city,
            area=body.area,
            neighborhood=body.neighborhood,
            category=body.category,
            surprise=body.surprise,
            include_saved=body.include_saved,
            exclude_names=body.exclude_names,
        )
    except ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/api/discover/history")
def api_discover_history(
    kind: str = Query(default=""),
    user: dict[str, Any] = Depends(get_current_user),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    return {"ok": True, "history": db.list_discover_history(user["email"], kind=kind)}
