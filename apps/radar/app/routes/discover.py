"""Multimodal quick-add, capture extract, and AI Discover routes for Radar."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Callable
from typing import Any

import toolbox_core.gemini_extract as _gemini_extract_mod
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from toolbox_core.gemini_extract import (
    DEFAULT_MAX_MEDIA_BYTES,
    ExtractionError,
    extract_structured_json_with_usage,
)
from toolbox_core.tz import today_iso_in_tz
from toolbox_core.uploads import parse_multipart_or_json
from toolbox_core.url_safe import sanitize_http_url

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
    resolve_radar_tz,
    trigger_radar_daily_summary,
)
from app.routes.schemas import DiscoverRequest

router = APIRouter()

_BLOCKED_EVENT_HOSTS: tuple[str, ...] = ("vertexaisearch.cloud.google.com",)
_PLACE_URL_FIELDS: tuple[str, ...] = ("google_maps_url", "website_url", "source_url")
_EVENT_URL_FIELDS: tuple[str, ...] = ("ticket_url", "info_url", "event_url", "source_url")
_ALL_URL_FIELDS: tuple[str, ...] = (
    "website_url",
    "google_maps_url",
    "ticket_url",
    "info_url",
    "event_url",
    "source_url",
)


def _sanitize_url_dict(item: dict[str, Any], *, block_grounding: bool = False) -> dict[str, Any]:
    cleaned = dict(item)
    blocked = _BLOCKED_EVENT_HOSTS if block_grounding else ()
    for fld in _ALL_URL_FIELDS:
        if fld in cleaned:
            use_blocked = blocked if fld in _EVENT_URL_FIELDS else ()
            cleaned[fld] = sanitize_http_url(cleaned.get(fld), blocked_hosts=use_blocked)
    linked = cleaned.get("linked_place")
    if isinstance(linked, dict):
        clean_linked = dict(linked)
        for fld in _PLACE_URL_FIELDS:
            if fld in clean_linked:
                clean_linked[fld] = sanitize_http_url(clean_linked.get(fld))
        cleaned["linked_place"] = clean_linked
    return cleaned


def _sanitize_discover_response(result: dict[str, Any], *, is_event: bool) -> dict[str, Any]:
    cleaned = dict(result)
    if isinstance(cleaned.get("items"), list):
        cleaned["items"] = [
            _sanitize_url_dict(item, block_grounding=is_event) if isinstance(item, dict) else item
            for item in cleaned["items"]
        ]
    if isinstance(cleaned.get("saved_matches"), list):
        cleaned["saved_matches"] = [
            _sanitize_url_dict(item, block_grounding=True) if isinstance(item, dict) else item
            for item in cleaned["saved_matches"]
        ]
    if isinstance(cleaned.get("sources"), list):
        clean_sources: list[dict[str, Any]] = []
        for src in cleaned["sources"]:
            if not isinstance(src, dict):
                continue
            safe_url = sanitize_http_url(src.get("url"), blocked_hosts=_BLOCKED_EVENT_HOSTS)
            if safe_url:
                clean_sources.append({**src, "url": safe_url})
        cleaned["sources"] = clean_sources
    return cleaned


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


def _resolve_extract_fn() -> Callable[..., Any]:
    main_hook = resolve_main_hook("extract_structured_json_with_usage", extract_structured_json_with_usage)
    if main_hook is not extract_structured_json_with_usage:
        return main_hook
    return _gemini_extract_mod.extract_structured_json_with_usage


async def _parse_extract_payload(request: Request) -> dict[str, Any]:
    """Parse JSON or multipart /api/extract payloads with streaming byte caps and entity_hint support."""
    content_type = (request.headers.get("content-type") or "").lower()
    is_json_like = "application/json" in content_type or not content_type
    total_cap = (
        int(DEFAULT_MAX_MEDIA_BYTES * 1.45) + 512 * 1024
        if is_json_like
        else DEFAULT_MAX_MEDIA_BYTES + 1024 * 1024
    )
    parsed = await parse_multipart_or_json(
        request,
        max_file_bytes=DEFAULT_MAX_MEDIA_BYTES,
        max_total_bytes=total_cap,
        max_files=4,
        allow_json=True,
        file_field_hints=("file", "image", "media"),
        lowercase_field_names=True,
    )

    text = parsed.first_field("text", "query").strip()[:4000]
    url = parsed.first_field("url").strip()
    entity_hint = parsed.first_field("entity_hint", "kind", default="auto").strip().lower() or "auto"
    if entity_hint not in {"auto", "place", "event"}:
        entity_hint = "auto"

    media_bytes: bytes | None = None
    mime_type = ""
    filename = ""

    upload = parsed.first_file("file", "image", "media") or parsed.first_file()
    if upload is not None:
        if upload.data:
            media_bytes = upload.data
            mime_type = upload.content_type
            filename = upload.filename
    else:
        raw_b64 = parsed.first_field("media_base64").strip()
        if raw_b64:
            try:
                media_bytes = base64.b64decode(raw_b64, validate=True)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Invalid base64 media payload.") from exc
            mime_type = parsed.first_field("mime_type").strip()
            filename = parsed.first_field("filename").strip()

    if media_bytes is not None and len(media_bytes) > DEFAULT_MAX_MEDIA_BYTES:
        limit_mib = max(1, round(DEFAULT_MAX_MEDIA_BYTES / (1024 * 1024)))
        raise HTTPException(
            status_code=413,
            detail=f"File is too large for extraction ({limit_mib} MiB max).",
        )

    if url:
        safe_url = sanitize_http_url(url, max_len=2048)
        if not safe_url:
            raise HTTPException(status_code=400, detail="URL must start with http:// or https://.")
        text = f"{text}\n\nReference URL: {safe_url}".strip() if text else f"Reference URL: {safe_url}"

    if not text and not media_bytes:
        raise HTTPException(
            status_code=400,
            detail="Provide text, a URL, or an image/PDF to extract.",
        )

    return {
        "text": text,
        "entity_hint": entity_hint,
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
    user_dep = Depends(get_current_user_dep)

    @app.post("/api/extract")
    async def api_extract(
        request: Request,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        if user is None:
            raise HTTPException(status_code=401, detail="Sign in required.")

        await asyncio.to_thread(check_radar_usage_budget, cfg, db, user)
        req_data = await _parse_extract_payload(request)
        prefs = await asyncio.to_thread(db.get_preferences, user["email"])
        hint = req_data["entity_hint"]

        prompt = build_capture_extract_prompt(
            home_city=prefs.get("home_city", ""),
            home_area=prefs.get("home_area", ""),
            today_iso=today_iso_in_tz(resolve_radar_tz(request, user)),
            entity_hint=hint,
        )
        raw_text = req_data["text"]
        expand_fn = resolve_main_hook("expand_google_maps_short_links", expand_google_maps_short_links)
        enriched_text = await asyncio.to_thread(expand_fn, raw_text) if raw_text else ""
        extract_fn = _resolve_extract_fn()

        try:
            raw_fields, usage = await asyncio.to_thread(
                extract_fn,
                api_key=cfg.gemini_api_key,
                system_prompt=prompt,
                response_schema=CAPTURE_EXTRACT_SCHEMA,
                text=enriched_text,
                media_bytes=req_data["media_bytes"],
                mime_type=req_data["mime_type"],
                filename=req_data["filename"],
                model=cfg.fast_model,
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        if usage:
            await asyncio.to_thread(
                db.record_usage,
                user["email"],
                workflow="capture_extract",
                model=cfg.fast_model,
                input_tokens=int(usage.get("input_tokens") or 0),
                output_tokens=int(usage.get("output_tokens") or 0),
                cached_tokens=int(usage.get("cached_tokens") or 0),
            )

        processed = await asyncio.to_thread(
            postprocess_capture_extract,
            raw_fields,
            settings=cfg,
            home_city=prefs.get("home_city", ""),
            entity_hint=hint,
        )
        fields = _sanitize_url_dict(processed.get("fields") or {}, block_grounding=True)
        warnings = [str(w) for w in (processed.get("warnings") or []) if str(w).strip()]
        return {
            "ok": True,
            "fields": fields,
            "warnings": warnings,
            "model": cfg.fast_model,
        }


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
    await asyncio.to_thread(check_radar_usage_budget, cfg, db, user)
    prefs = await asyncio.to_thread(db.get_preferences, user["email"])
    hint = req_data["entity_hint"]
    if hint not in {"auto", "place", "event"}:
        hint = "auto"

    prompt = build_capture_extract_prompt(
        home_city=prefs.get("home_city", ""),
        home_area=prefs.get("home_area", ""),
        today_iso=today_iso_in_tz(resolve_radar_tz(request, user)),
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
        await asyncio.to_thread(
            db.record_usage,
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
    fields = _sanitize_url_dict(processed["fields"], block_grounding=True)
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

        def _save_event_and_facets() -> tuple[dict[str, Any], bool, dict[str, Any]]:
            saved_ev, was_created = db.upsert_event(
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
                ticket_url=sanitize_http_url(fields.get("ticket_url"), blocked_hosts=_BLOCKED_EVENT_HOSTS),
                info_url=sanitize_http_url(fields.get("info_url"), blocked_hosts=_BLOCKED_EVENT_HOSTS),
                cost_note=fields.get("cost_note") or "",
                status=ev_status,
                rating=ev_rating,
                recommended_by=fields.get("recommended_by") or "",
                source="quick_add",
                description=fields.get("description") or "",
                notes=fields.get("notes") or "",
            )
            return saved_ev, was_created, db.get_facets(user["email"])

        saved_event, created, facets = await asyncio.to_thread(_save_event_and_facets)
        trigger_radar_daily_summary(request, user)
        return {
            "ok": True,
            "entity_type": "event",
            "event": _sanitize_url_dict(saved_event, block_grounding=True),
            "created": created,
            "warnings": warnings,
            "facets": facets,
        }

    pl_status = req_status if req_status in {"want", "visited", "passed"} else "want"
    if req_status == "attended":
        pl_status = "visited"
    pl_rating = req_rating if pl_status == "visited" else ""

    def _save_place_and_facets() -> tuple[dict[str, Any], bool, dict[str, Any]]:
        saved_pl, was_created = db.upsert_place(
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
            google_maps_url=sanitize_http_url(fields.get("google_maps_url")),
            website_url=sanitize_http_url(fields.get("website_url")),
            price_level=fields.get("price_level") or "",
            business_status=fields.get("business_status") or "unknown",
            status=pl_status,
            rating=pl_rating,
            recommended_by=fields.get("recommended_by") or "",
            source="quick_add",
            description=fields.get("description") or "",
            notes=fields.get("notes") or "",
        )
        return saved_pl, was_created, db.get_facets(user["email"])

    saved_place, created, facets = await asyncio.to_thread(_save_place_and_facets)
    return {
        "ok": True,
        "entity_type": "place",
        "place": _sanitize_url_dict(saved_place),
        "created": created,
        "warnings": warnings,
        "facets": facets,
    }


@router.post("/api/discover")
def api_discover(
    request: Request,
    body: DiscoverRequest,
    user: dict[str, Any] = Depends(get_current_user),
    cfg: Settings = Depends(get_settings),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    kind = "event" if body.kind.strip().lower() == "event" else "place"
    check_radar_usage_budget(cfg, db, user)
    try:
        if kind == "event":
            eff_today = body.today.strip() or today_iso_in_tz(resolve_radar_tz(request, user))
            discover_events_fn = resolve_main_hook("discover_events", discover_events)
            res = discover_events_fn(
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
                today_iso=eff_today,
            )
            return _sanitize_discover_response(res, is_event=True)
        discover_places_fn = resolve_main_hook("discover_places", discover_places)
        res = discover_places_fn(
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
        return _sanitize_discover_response(res, is_event=False)
    except ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/api/discover/history")
def api_discover_history(
    kind: str = Query(default=""),
    user: dict[str, Any] = Depends(get_current_user),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    raw_history = db.list_discover_history(user["email"], kind=kind)
    clean_history = [
        _sanitize_discover_response(run, is_event=(run.get("kind") == "event"))
        if isinstance(run, dict)
        else run
        for run in raw_history
    ]
    return {"ok": True, "history": clean_history}
