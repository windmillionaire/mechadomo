"""Atlas summary, book/YouTube recommendations, and Reading/Watch Shelf routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app.recommendations import generate_recommendations
from app.routes.deps import check_usage_caps, get_db, get_settings, require_user
from app.routes.schemas import RecommendationsRequest, ShelfCreateRequest, ShelfPatchRequest

router = APIRouter()


@router.get("/api/atlas")
def api_atlas(request: Request, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    db = get_db(request)
    return db.get_atlas_payload(user["id"])


@router.post("/api/recommendations")
def api_generate_recommendations(
    body: RecommendationsRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    check_usage_caps(cfg, db, user)
    scope_type = body.scope_type
    scope_key = body.scope_key.strip()
    scope_label = "Recent Explorations"
    domain_key = "general"
    domain_name = "General"
    ctx_lines: list[str] = []

    if scope_type == "lesson":
        bundle = db.get_lesson_bundle(user["id"], scope_key)
        if not bundle:
            raise HTTPException(status_code=404, detail="Lesson not found.")
        scope_label = bundle["title"]
        domain_key = bundle["domain_key"]
        domain_name = bundle["domain_name"]
        ctx_lines.append(f"Lesson: {bundle['title']} — {bundle['subtitle']}")
        ctx_lines.append(f"Hook: {bundle['hook']}")
        for sec in bundle["sections"]:
            ctx_lines.append(f"- {sec['heading']}: {sec['body_md'][:240]}")
            for exp in sec["expansions"]:
                ctx_lines.append(f"  * Deep-dive ({exp['title']}): {exp['body_md'][:180]}")
    elif scope_type == "domain":
        lessons = db.list_lessons(user["id"], domain_key=scope_key, limit=20)
        domain_key = scope_key or "general"
        domain_name = lessons[0]["domain_name"] if lessons else domain_key.replace("_", " ").title()
        scope_label = domain_name
        ctx_lines.append(f"Topics explored in {domain_name}:")
        for lsn in lessons:
            ctx_lines.append(f"- {lsn['title']}: {lsn['subtitle'] or lsn['hook'][:140]}")
    elif scope_type == "trail":
        all_lsns = db.list_lessons(user["id"], limit=300)
        trail = [item for item in all_lsns if item["root_lesson_id"] == scope_key or item["id"] == scope_key]
        if not trail:
            raise HTTPException(status_code=404, detail="Trail not found.")
        trail.sort(key=lambda item: (item["depth_level"], item["created_at"]))
        root_item = trail[0]
        scope_label = f"{root_item['title']} trail ({len(trail)} topics)"
        domain_key = root_item["domain_key"]
        domain_name = root_item["domain_name"]
        ctx_lines.append("Rabbit-hole trail explored:")
        for item in trail:
            ctx_lines.append(
                f"- {'  ' * item['depth_level']}{item['title']} ({item['domain_name']}): {item['subtitle']}"
            )
    else:
        scope_key = "recent"
        recent = db.list_lessons(user["id"], limit=12)
        scope_label = "Recent Explorations"
        domain_key = "multi"
        domain_name = "Cross-Domain"
        ctx_lines.append("Most recent curiosity explorations across domains:")
        for item in recent:
            ctx_lines.append(
                f"- {item['title']} ({item['domain_name']}): {item['subtitle'] or item['hook'][:120]}"
            )

    recs, usage, model_used = generate_recommendations(
        cfg,
        scope_label=scope_label,
        context_summary="\n".join(ctx_lines) or scope_label,
        domain_key=domain_key,
        domain_name=domain_name,
    )
    if usage.get("total_tokens"):
        db.record_usage(user["id"], workflow="recommendations", model=model_used, usage=usage)

    batch = db.save_recommendation_batch(
        user["id"],
        scope_type=scope_type,
        scope_key=scope_key,
        scope_label=scope_label,
        books=recs["books"],
        videos=recs["videos"],
        model_used=model_used,
    )
    return {"recommendations": batch}


@router.get("/api/shelf")
def api_list_shelf(
    request: Request,
    kind: str = "",
    status: str = "",
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    return {"items": db.list_shelf_items(user["id"], kind=kind, status=status)}


@router.post("/api/shelf")
def api_add_shelf(
    body: ShelfCreateRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    if not body.title.strip():
        raise HTTPException(status_code=400, detail="Title is required.")
    db = get_db(request)
    item = db.add_shelf_item(
        user["id"],
        kind=body.kind,
        title=body.title,
        creator=body.creator,
        why=body.why,
        url=body.url,
        thumbnail_url=body.thumbnail_url,
        meta=body.meta,
        domain_key=body.domain_key,
        domain_name=body.domain_name,
        lesson_id=body.lesson_id,
        lesson_title=body.lesson_title,
        note=body.note,
    )
    return {"item": item}


@router.patch("/api/shelf/{item_id}")
def api_patch_shelf(
    item_id: str,
    body: ShelfPatchRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    item = db.update_shelf_item(user["id"], item_id, status=body.status, note=body.note)
    if not item:
        raise HTTPException(status_code=404, detail="Shelf item not found.")
    return {"item": item}


@router.delete("/api/shelf/{item_id}")
def api_delete_shelf(
    item_id: str,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, bool]:
    db = get_db(request)
    if not db.delete_shelf_item(user["id"], item_id):
        raise HTTPException(status_code=404, detail="Shelf item not found.")
    return {"ok": True}
