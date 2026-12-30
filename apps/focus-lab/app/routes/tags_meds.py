from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.analytics import suggest_tags_from_history
from app.routes.deps import check_usage_limits, get_current_user, get_runtime, parse_extract_request
from toolbox_core.gemini_extract import ExtractionError

router = APIRouter()


class TagCreateRequest(BaseModel):
    label: str = Field(min_length=1, max_length=40)
    slug: str = ""
    category: str = "context"


class TagPatchRequest(BaseModel):
    label: str = Field(min_length=1, max_length=40)
    category: str | None = None


class MedicationCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    dose: str = ""
    med_type: str = "stimulant"
    notes: str = ""


class MedicationPatchRequest(BaseModel):
    name: str | None = None
    dose: str | None = None
    med_type: str | None = None
    active: bool | None = None
    notes: str | None = None


@router.get("/api/tags")
def get_tags(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    all_tags = rt.db.list_user_tags(uid, include_inactive=True)
    active_tags = [t for t in all_tags if int(t.get("active") or 0) == 1]
    has_hidden = any(t.get("source") == "default" and int(t.get("active") or 0) == 0 for t in all_tags)
    pulses = rt.db.list_pulses(uid, limit=250)
    dismissed_slugs = rt.db.list_dismissed_tag_suggestions(uid)
    suggestions = suggest_tags_from_history(
        pulses=pulses,
        existing_tag_slugs={t["slug"] for t in active_tags} | dismissed_slugs,
    )
    return {
        "tags": active_tags,
        "suggestions": suggestions,
        "dismissed_suggestions": sorted(dismissed_slugs),
        "has_hidden_defaults": has_hidden,
    }


@router.post("/api/tags")
def create_tag(
    request: Request,
    req: TagCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    try:
        tag = rt.db.add_user_tag(
            user["id"],
            label=req.label,
            slug=req.slug,
            category=req.category,
            source="user",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"tag": tag}


@router.patch("/api/tags/{slug}")
def patch_tag(
    request: Request,
    slug: str,
    req: TagPatchRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    try:
        updated = rt.db.rename_user_tag(
            user["id"],
            old_slug=slug,
            new_label=req.label,
            category=req.category,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not updated:
        raise HTTPException(status_code=404, detail="Tag not found.")
    return {"tag": updated}


@router.delete("/api/tags/{slug}")
def delete_tag(
    request: Request,
    slug: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    rt = get_runtime(request)
    if not rt.db.remove_user_tag(user["id"], slug):
        raise HTTPException(status_code=404, detail="Tag not found.")
    return {"ok": True}


@router.post("/api/tags/restore")
def restore_tags(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    rt = get_runtime(request)
    return {"tags": rt.db.restore_default_tags(user["id"])}


@router.post("/api/tags/suggestions/{slug}/dismiss")
def dismiss_tag_suggestion(
    request: Request,
    slug: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    try:
        clean = rt.db.dismiss_tag_suggestion(user["id"], slug)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "slug": clean}


@router.delete("/api/tags/suggestions/{slug}/dismiss")
def undismiss_tag_suggestion(
    request: Request,
    slug: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    rt = get_runtime(request)
    rt.db.undismiss_tag_suggestion(user["id"], slug)
    return {"ok": True}


@router.get("/api/medications")
def list_medications(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    rt = get_runtime(request)
    return {"medications": rt.db.list_medications(user["id"])}


@router.post("/api/medications")
def create_medication(
    request: Request,
    req: MedicationCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    try:
        med = rt.db.create_medication(user["id"], req.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"medication": med}


@router.post("/api/medications/extract")
async def extract_medication_from_input(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    file_bytes, mime_type, filename, text, _mode = await parse_extract_request(
        request, empty_detail="Attach/paste a bottle photo or label text first."
    )
    auth_mode = rt.coach.auth_mode_for_role(user["role"])
    await asyncio.to_thread(check_usage_limits, rt, user, auth_mode)
    try:
        res = await asyncio.to_thread(
            rt.extractor.extract_medication,
            raw_bytes=file_bytes,
            mime_type=mime_type,
            filename=filename,
            snippet_text=text,
        )
    except ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return {
        "ok": True,
        "extracted": res.get("extracted") or {},
        "model": str(res.get("model") or "gemini-helium"),
        "photo_purged": bool(file_bytes),
    }


@router.post("/api/medications/import-health")
def import_medications_from_health(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Non-destructively import active medication regimen items from Health Tracker."""
    rt = get_runtime(request)
    hub = rt.bridge_hub
    if hub is None or "health" not in hub.configured_apps():
        raise HTTPException(status_code=503, detail="Health Tracker bridge is not configured.")

    res = hub.fetch_one("health", email=user["email"])
    if not res.get("connected"):
        raise HTTPException(
            status_code=502,
            detail=str(res.get("reason") or "Health Tracker is currently unreachable."),
        )

    raw_items = (res.get("data") or {}).get("med_regimen") or []
    existing = rt.db.list_medications(user["id"])
    existing_names = {str(m.get("name") or "").strip().lower() for m in existing if m.get("name")}

    imported: list[dict[str, Any]] = []
    skipped: list[str] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()[:80]
        if not name:
            continue
        if name.lower() in existing_names:
            skipped.append(name)
            continue
        kind = str(item.get("kind") or "medication").strip().lower()
        med_type = "supplement" if kind == "supplement" else "other"
        dose = str(item.get("dose") or "").strip()[:60]
        slot = str(item.get("schedule_slot") or "").strip().replace("_", " ").title()
        raw_notes = str(item.get("notes") or "").strip()
        note_parts = [p for p in (slot, raw_notes) if p]
        notes = " · ".join(note_parts)[:300]
        created = rt.db.create_medication(
            user["id"],
            {
                "name": name,
                "dose": dose,
                "med_type": med_type,
                "notes": notes,
            },
        )
        imported.append(created)
        existing_names.add(name.lower())

    return {
        "ok": True,
        "imported": imported,
        "imported_count": len(imported),
        "skipped": skipped,
        "skipped_count": len(skipped),
        "medications": rt.db.list_medications(user["id"]),
    }


@router.patch("/api/medications/{med_id}")
def patch_medication(
    request: Request,
    med_id: str,
    req: MedicationPatchRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    updated = rt.db.update_medication(user["id"], med_id, req.model_dump(exclude_none=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Medication not found.")
    return {"medication": updated}


@router.delete("/api/medications/{med_id}")
def delete_medication(
    request: Request,
    med_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    rt = get_runtime(request)
    if not rt.db.delete_medication(user["id"], med_id):
        raise HTTPException(status_code=404, detail="Medication not found.")
    return {"ok": True}
