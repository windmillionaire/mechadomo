"""Library CRUD, quick-add/research-preview, CSV import, and JSON/CSV export routes for Picks."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from toolbox_core.gemini_extract import ExtractionError
from toolbox_core.sample_workspace import is_sample_user
from toolbox_core.shares import revoke_item_share_best_effort

from app.csv_io import export_csv_text, import_csv_text
from app.db import (
    STACK_CAPS,
    VALID_MEDIA,
    VALID_RATINGS,
    VALID_STATUSES,
    StackCapError,
    sanitize_http_url,
)
from app.media_verify import verify_candidate
from app.picks_ai import research_library_item_preview
from app.routes.deps import (
    check_picks_usage_budget,
    get_current_user,
    get_db,
    get_settings,
    get_sync_mgr,
    record_ai_usage,
)
from app.routes.schemas import (
    CsvImportPayload,
    PatchLibraryPayload,
    UpsertLibraryPayload,
    parse_media_research_request,
)

router = APIRouter()


@router.get("/api/library")
def list_library(
    request: Request,
    medium: str | None = Query(default=None),
    status: str | None = Query(default=None),
    rating: str | None = Query(default=None),
    genre: str | None = Query(default=None),
    search: str = Query(default=""),
    sort: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    items, total = db.list_items(
        user["email"],
        medium=medium,
        status=status,
        rating=rating,
        genre=genre,
        search=search,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    genres = db.count_genres(
        user["email"],
        medium=medium,
        status=status,
        rating=rating,
        search=search,
    )
    stack_items = db.list_stack_items(user["email"], medium) if medium in VALID_MEDIA else []
    stack_cap = STACK_CAPS[medium] if medium in VALID_MEDIA else None
    return {
        "items": items,
        "total": total,
        "genres": genres,
        "stack_items": stack_items,
        "stack_cap": stack_cap,
    }


@router.post("/api/library")
def upsert_library(
    request: Request,
    body: UpsertLibraryPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    sync_mgr = get_sync_mgr(request)
    if body.medium not in VALID_MEDIA:
        raise HTTPException(status_code=400, detail="Medium must be 'book' or 'movie'.")
    if body.status not in VALID_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid status.")
    if body.rating and body.rating not in VALID_RATINGS:
        raise HTTPException(status_code=400, detail="Rating must be Great, Good, Meh, or Bad.")
    try:
        clean_cover = sanitize_http_url(body.cover_url, strict=True, field_name="cover_url")
        clean_trailer = sanitize_http_url(body.trailer_url, strict=True, field_name="trailer_url")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    hook_active = sync_mgr.hook_path.is_file() and not is_sample_user(user)
    queue_writeback = hook_active and body.status == "consumed"
    try:
        item, created = db.upsert_item(
            user["email"],
            medium=body.medium,
            title=body.title,
            creator=body.creator,
            translator=body.translator,
            release_year=body.release_year,
            genres=body.genres,
            subgenre=body.subgenre,
            description=body.description,
            cover_url=clean_cover,
            trailer_url=clean_trailer,
            runtime_or_pages=body.runtime_or_pages,
            status=body.status,
            rating=body.rating,
            pass_reason=body.pass_reason,
            notes=body.notes,
            source=body.source,
            mark_consumed_sync_pending=queue_writeback,
            item_id=body.item_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if queue_writeback:
        sync_mgr.schedule_push(user["email"])
    return {"item": item, "created": created, "sync_queued": queue_writeback}


@router.post("/api/library/quick-add")
async def quick_add_library(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    sync_mgr = get_sync_mgr(request)
    await asyncio.to_thread(check_picks_usage_budget, cfg, db, user)
    parsed = await parse_media_research_request(request)
    raw_medium = parsed["medium"]
    combined_query = parsed["query"]
    verify_external = parsed["verify_external"]
    media_bytes = parsed["media_bytes"]
    mime_type = parsed["mime_type"]
    filename = parsed["filename"]

    if raw_medium and raw_medium not in ("book", "movie", "auto"):
        raise HTTPException(status_code=400, detail="Medium must be 'book', 'movie', or 'auto'.")
    if media_bytes is not None and not media_bytes and not combined_query:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if not combined_query and not media_bytes:
        raise HTTPException(
            status_code=400,
            detail="Provide a title, URL, text snippet, or cover/poster image.",
        )
    status = parsed["status"] if parsed["status"] in ("want", "consumed") else "want"
    rating = parsed["rating"] if status == "consumed" else ""
    if rating and rating not in VALID_RATINGS:
        raise HTTPException(status_code=400, detail="Rating must be Great, Good, Meh, or Bad.")

    use_admin_sub = user["role"] == "admin" and cfg.admin_auth_mode != "api_key"
    try:
        researched = await asyncio.to_thread(
            research_library_item_preview,
            cfg,
            medium="" if raw_medium == "auto" else raw_medium,
            query=combined_query,
            media_bytes=media_bytes if media_bytes else None,
            mime_type=mime_type,
            filename=filename,
            use_admin_subscription=use_admin_sub,
            user_id=user["email"],
            verify_external=verify_external,
        )
    except ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    def _record_and_persist_quick_add() -> tuple[dict[str, Any], bool, bool]:
        record_ai_usage(
            db,
            user["email"],
            workflow="quick_add",
            model=str(researched.get("model_used") or ""),
            usage=researched.get("usage"),
            auth_mode=str(researched.get("auth_mode") or "api_key"),
        )
        resolved_med = researched.get("medium") or ("movie" if raw_medium == "movie" else "book")
        resolved_ttl = str(researched.get("title") or "").strip()
        if not resolved_ttl:
            raise HTTPException(
                status_code=422,
                detail="Could not identify a book or movie from that input.",
            )
        hook_is_active = sync_mgr.hook_path.is_file() and not is_sample_user(user)
        try:
            saved_item, was_created = db.upsert_item(
                user["email"],
                medium=resolved_med,
                title=resolved_ttl,
                creator=researched.get("creator", ""),
                translator=researched.get("translator", "") if resolved_med == "book" else "",
                release_year=researched.get("release_year"),
                genres=researched.get("genres") or [],
                subgenre=researched.get("subgenre", ""),
                description=researched.get("description", ""),
                cover_url=researched.get("cover_url", ""),
                trailer_url=researched.get("trailer_url", "") if resolved_med == "movie" else "",
                runtime_or_pages=researched.get("runtime_or_pages", ""),
                status=status,
                rating=rating,
                source="manual",
                mark_sync_pending=hook_is_active,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if hook_is_active:
            sync_mgr.schedule_push(user["email"])
        return saved_item, was_created, hook_is_active

    item, created, hook_active = await asyncio.to_thread(_record_and_persist_quick_add)
    return {
        "item": item,
        "created": created,
        "sync_queued": hook_active,
        "researched": {
            "model_used": researched.get("model_used", ""),
            "auth_mode": researched.get("auth_mode", ""),
        },
    }


@router.post("/api/library/research-preview")
async def research_preview_library(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    await asyncio.to_thread(check_picks_usage_budget, cfg, db, user)
    parsed = await parse_media_research_request(request)
    raw_medium = parsed["medium"]
    combined_query = parsed["query"]
    verify_external = parsed["verify_external"]
    media_bytes = parsed["media_bytes"]
    mime_type = parsed["mime_type"]
    filename = parsed["filename"]
    if raw_medium and raw_medium not in ("book", "movie", "auto"):
        raise HTTPException(status_code=400, detail="Medium must be 'book', 'movie', or 'auto'.")
    if media_bytes is not None and not media_bytes and not combined_query:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if not combined_query and not media_bytes:
        raise HTTPException(
            status_code=400,
            detail="Provide a title, URL, text snippet, or cover/poster image to autofill.",
        )

    use_admin_sub = user["role"] == "admin" and cfg.admin_auth_mode != "api_key"
    try:
        researched = await asyncio.to_thread(
            research_library_item_preview,
            cfg,
            medium="" if raw_medium == "auto" else raw_medium,
            query=combined_query,
            media_bytes=media_bytes if media_bytes else None,
            mime_type=mime_type,
            filename=filename,
            use_admin_subscription=use_admin_sub,
            user_id=user["email"],
            verify_external=verify_external,
        )
    except ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    await asyncio.to_thread(
        record_ai_usage,
        db,
        user["email"],
        workflow="research_preview",
        model=str(researched.get("model_used") or ""),
        usage=researched.get("usage"),
        auth_mode=str(researched.get("auth_mode") or "api_key"),
    )

    resolved_medium = researched.get("medium") or ("movie" if raw_medium == "movie" else "book")
    return {
        "ok": True,
        "item": {
            "medium": resolved_medium,
            "title": researched.get("title", ""),
            "creator": researched.get("creator", ""),
            "translator": researched.get("translator", "") if resolved_medium == "book" else "",
            "release_year": researched.get("release_year"),
            "genres": researched.get("genres") or [],
            "subgenre": researched.get("subgenre", ""),
            "description": researched.get("description", ""),
            "cover_url": researched.get("cover_url", ""),
            "trailer_url": researched.get("trailer_url", "") if resolved_medium == "movie" else "",
            "runtime_or_pages": researched.get("runtime_or_pages", ""),
            "verified": bool(researched.get("verified", False)),
        },
        "researched": {
            "model_used": researched.get("model_used", ""),
            "auth_mode": researched.get("auth_mode", ""),
        },
    }


@router.post("/api/library/{item_id}/enrich")
async def enrich_library_item(
    request: Request,
    item_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Fill missing cover/description/runtime/trailer metadata from free catalogs without AI."""
    cfg = get_settings(request)
    db = get_db(request)
    existing = db.get_item(user["email"], item_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Item not found.")

    is_movie = existing["medium"] == "movie"
    needs_enrich = (
        not str(existing.get("cover_url") or "").strip()
        or not str(existing.get("description") or "").strip()
        or not str(existing.get("runtime_or_pages") or "").strip()
        or not str(existing.get("creator") or "").strip()
        or not existing.get("release_year")
        or (is_movie and not str(existing.get("trailer_url") or "").strip())
    )
    if not needs_enrich:
        return {"item": existing, "enriched": False}

    enriched = await asyncio.to_thread(
        verify_candidate,
        cfg,
        existing["medium"],
        dict(existing),
        verify_external=True,
        include_overview=True,
    )

    updates: dict[str, Any] = {}
    if not str(existing.get("cover_url") or "").strip():
        clean_cover = sanitize_http_url(str(enriched.get("cover_url") or ""))
        if clean_cover:
            updates["cover_url"] = clean_cover
    if not str(existing.get("description") or "").strip():
        desc = str(enriched.get("description") or "").strip()
        if desc:
            updates["description"] = desc
    if not str(existing.get("runtime_or_pages") or "").strip():
        rt = str(enriched.get("runtime_or_pages") or "").strip()
        if rt:
            updates["runtime_or_pages"] = rt
    if not str(existing.get("creator") or "").strip():
        cr = str(enriched.get("creator") or "").strip()
        if cr:
            updates["creator"] = cr
    if not existing.get("release_year") and enriched.get("release_year"):
        updates["release_year"] = enriched["release_year"]
    if is_movie and not str(existing.get("trailer_url") or "").strip():
        clean_trailer = sanitize_http_url(str(enriched.get("trailer_url") or ""))
        if clean_trailer:
            updates["trailer_url"] = clean_trailer

    if not updates:
        return {"item": existing, "enriched": False}

    updated = db.patch_item(
        user["email"],
        item_id,
        updates,
        mark_consumed_sync_pending=False,
        touch_updated_at=False,
    )
    return {"item": updated or existing, "enriched": True}


@router.patch("/api/library/{item_id}")
def patch_library(
    request: Request,
    item_id: str,
    body: PatchLibraryPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    sync_mgr = get_sync_mgr(request)
    updates = body.model_dump(exclude_unset=True)
    for url_field in ("cover_url", "trailer_url"):
        if url_field in updates:
            try:
                updates[url_field] = sanitize_http_url(
                    updates[url_field], strict=True, field_name=url_field
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
    existing = db.get_item(user["email"], item_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Item not found.")
    next_status = updates.get("status", existing["status"])
    hook_active = sync_mgr.hook_path.is_file() and not is_sample_user(user)
    queue_writeback = hook_active and next_status == "consumed"
    try:
        item = db.patch_item(
            user["email"],
            item_id,
            updates,
            mark_consumed_sync_pending=queue_writeback,
        )
    except StackCapError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    assert item is not None
    if queue_writeback:
        sync_mgr.schedule_push(user["email"])
    return {"item": item, "sync_queued": queue_writeback}


@router.delete("/api/library/{item_id}")
def delete_library(
    request: Request,
    item_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    db = get_db(request)
    existing = db.get_item(user["email"], item_id)
    if not existing or not db.delete_item(user["email"], item_id):
        raise HTTPException(status_code=404, detail="Item not found.")
    revoke_item_share_best_effort(
        request.app,
        getattr(request.app.state, "share_client", None),
        user["email"],
        str(existing.get("medium") or "book"),
        item_id,
    )
    return {"ok": True}


@router.post("/api/library/import-csv")
def import_library_csv(
    request: Request,
    body: CsvImportPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    if len(body.csv_text.encode("utf-8")) > 5 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="CSV exceeds 5 MB limit.")
    try:
        result = import_csv_text(db, user["email"], body.medium, body.csv_text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return result


@router.get("/api/export")
def export_data(
    request: Request,
    format: str = Query(default="json"),
    medium: str = Query(default="book"),
    user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    db = get_db(request)
    fmt = format.strip().lower()
    if fmt == "csv":
        if medium not in VALID_MEDIA:
            raise HTTPException(status_code=400, detail="Medium must be 'book' or 'movie'.")
        items = db.export_items(user["email"], medium)
        csv_str = export_csv_text(items, medium)
        return PlainTextResponse(
            csv_str,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="picks-{medium}s.csv"'},
        )
    payload = db.export_user_data(user["email"])
    return JSONResponse(
        payload,
        headers={"Content-Disposition": 'attachment; filename="picks-export.json"'},
    )
