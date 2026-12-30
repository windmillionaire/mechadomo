"""Taste summary, personal notes, and interactive exploration trail routes for Picks."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.db import VALID_MEDIA
from app.picks_ai import deal_recommendations, explain_pick_deep_look
from app.routes.deps import (
    check_picks_usage_budget,
    get_current_user,
    get_db,
    get_settings,
    get_sync_mgr,
    record_ai_usage,
)
from app.routes.schemas import (
    DeepLookPayload,
    ExploreRefinePayload,
    ExploreStartPayload,
    TasteNotesPayload,
)

router = APIRouter()


def _truncate_label(text: str, max_len: int = 56) -> str:
    clean = " ".join(str(text or "").split())
    if len(clean) <= max_len:
        return clean
    clipped = clean[: max_len - 1].rsplit(" ", 1)[0].rstrip(" ,.;:-")
    if len(clipped) < max_len // 2:
        clipped = clean[: max_len - 1].rstrip(" ,.;:-")
    return f"{clipped}…"


@router.get("/api/taste")
def get_taste(
    request: Request,
    medium: str = Query(default="book"),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    sync_mgr = get_sync_mgr(request)
    if medium not in VALID_MEDIA:
        raise HTTPException(status_code=400, detail="Medium must be 'book' or 'movie'.")
    return {
        "taste": db.compute_taste_summary(user["email"], medium),
        "trails": db.list_trails(user["email"], medium=medium, limit=10),
        "sync": sync_mgr.get_status(user["email"]),
    }


@router.put("/api/taste/notes")
def save_taste_notes(
    request: Request,
    body: TasteNotesPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    if body.medium not in VALID_MEDIA:
        raise HTTPException(status_code=400, detail="Medium must be 'book' or 'movie'.")
    saved = db.set_taste_notes(user["email"], body.medium, body.notes)
    return {"medium": body.medium, "notes": saved}


@router.get("/api/trails")
def list_trails(
    request: Request,
    medium: str | None = Query(default=None),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    return {"trails": db.list_trails(user["email"], medium=medium, limit=20)}


@router.get("/api/trails/{trail_id}")
def get_trail(
    request: Request,
    trail_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    trail = db.get_trail(user["email"], trail_id)
    if not trail:
        raise HTTPException(status_code=404, detail="Trail not found.")
    for step in trail.get("steps") or []:
        for pick in step.get("picks") or []:
            match = db.find_matching_item(
                user["email"],
                trail["medium"],
                title=str(pick.get("title") or ""),
                creator=str(pick.get("creator") or ""),
            )
            if match:
                pick["library_id"] = match["id"]
                pick["library_status"] = match["status"]
                pick["on_shelf"] = match["status"] == "want"
    return {"trail": trail}


@router.delete("/api/trails/{trail_id}")
def delete_trail(
    request: Request,
    trail_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    db = get_db(request)
    if not db.delete_trail(user["email"], trail_id):
        raise HTTPException(status_code=404, detail="Trail not found.")
    return {"ok": True}


@router.post("/api/explore/start")
def explore_start(
    request: Request,
    body: ExploreStartPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    check_picks_usage_budget(cfg, db, user)
    if body.medium not in VALID_MEDIA:
        raise HTTPException(status_code=400, detail="Medium must be 'book' or 'movie'.")
    query = body.query.strip()
    genre = body.genre.strip()
    if body.surprise and not query:
        query = (
            "Surprise me with an unexpected, high-craft direction based on the edges of my Great favorites."
        )
    use_admin_sub = user["role"] == "admin" and cfg.admin_auth_mode != "api_key"
    deal = deal_recommendations(
        cfg,
        db,
        user["email"],
        medium=body.medium,
        genre=genre,
        query=query,
        refiners=body.refiners,
        verify_external=body.verify_external,
        use_admin_subscription=use_admin_sub,
        user_id=user["email"],
    )
    record_ai_usage(
        db,
        user["email"],
        workflow="explore_start",
        model=str(deal.get("model_used") or ""),
        usage=deal.get("usage"),
        auth_mode=str(deal.get("auth_mode") or "api_key"),
    )
    trail = db.create_trail(
        user["email"],
        medium=body.medium,
        title=deal["trail_title"],
        seed_query=query,
        seed_genre=genre,
        refiners=body.refiners,
    )
    label = (
        _truncate_label(body.label, 56)
        or genre
        or ("Surprise Me" if body.surprise else (_truncate_label(query, 56) or deal["trail_title"]))
    )
    step = db.add_trail_step(
        user["email"],
        trail["id"],
        parent_step_id="",
        depth=0,
        label=label,
        steer_prompt=query,
        picks=deal["picks"],
        pivot_chips=deal["pivot_chips"],
        excluded_titles=[p["title"] for p in deal["picks"]],
        model_used=deal["model_used"],
    )
    full_trail = db.get_trail(user["email"], trail["id"])
    return {"trail": full_trail, "active_step": step}


@router.post("/api/explore/refine")
def explore_refine(
    request: Request,
    body: ExploreRefinePayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    check_picks_usage_budget(cfg, db, user)
    trail = db.get_trail(user["email"], body.trail_id)
    if not trail:
        raise HTTPException(status_code=404, detail="Trail not found.")
    steps_by_id = {s["id"]: s for s in trail["steps"]}
    parent = steps_by_id.get(body.parent_step_id) or (trail["steps"][-1] if trail["steps"] else None)

    excluded: list[str] = []
    for s in trail["steps"]:
        for p in s.get("picks") or []:
            if p.get("title"):
                excluded.append(str(p["title"]))
    if body.anchor_title:
        excluded.append(body.anchor_title)

    merged_refiners = dict(trail.get("refiners") or {})
    merged_refiners.update(body.refiners or {})
    steer_text = body.steer_prompt.strip()
    if body.reroll and parent and not steer_text:
        steer_text = parent.get("steer_prompt") or "Deal 4 fresh alternatives with the same vibe."

    lineage_labels: list[str] = []
    cur = parent
    while cur is not None:
        lineage_labels.append(cur["label"])
        cur = steps_by_id.get(cur.get("parent_step_id", ""))
    lineage_labels.reverse()
    lineage_context = " -> ".join(lineage_labels[-4:])
    combined_steer = (
        f"Previous trail: {lineage_context}. Next step: {steer_text}"
        if lineage_context and steer_text
        else (steer_text or lineage_context)
    )

    use_admin_sub = user["role"] == "admin" and cfg.admin_auth_mode != "api_key"
    deal = deal_recommendations(
        cfg,
        db,
        user["email"],
        medium=trail["medium"],
        genre=trail.get("seed_genre", ""),
        query=trail.get("seed_query", ""),
        refiners=merged_refiners,
        anchor_title=body.anchor_title.strip(),
        anchor_creator=body.anchor_creator.strip(),
        steer_prompt=combined_steer,
        excluded_titles=excluded,
        verify_external=body.verify_external,
        use_admin_subscription=use_admin_sub,
        user_id=user["email"],
    )
    record_ai_usage(
        db,
        user["email"],
        workflow="explore_refine",
        model=str(deal.get("model_used") or ""),
        usage=deal.get("usage"),
        auth_mode=str(deal.get("auth_mode") or "api_key"),
    )

    if body.reroll and parent:
        parent_id = parent.get("parent_step_id", "")
        depth = int(parent.get("depth") or 0)
        step_label = body.label.strip() or f"{parent['label']} (reroll)"
    else:
        parent_id = parent["id"] if parent else ""
        depth = (int(parent.get("depth") or 0) + 1) if parent else 0
        if body.label.strip():
            step_label = _truncate_label(body.label, 56)
        elif body.anchor_title.strip():
            step_label = f"Like {body.anchor_title.strip()}"
        else:
            step_label = _truncate_label(steer_text, 56) or "Refined"

    step = db.add_trail_step(
        user["email"],
        trail["id"],
        parent_step_id=parent_id,
        depth=depth,
        label=step_label,
        steer_prompt=steer_text,
        anchor_title=body.anchor_title.strip(),
        anchor_creator=body.anchor_creator.strip(),
        picks=deal["picks"],
        pivot_chips=deal["pivot_chips"],
        excluded_titles=list(dict.fromkeys([*excluded, *(p["title"] for p in deal["picks"])])),
        model_used=deal["model_used"],
    )
    full_trail = db.get_trail(user["email"], trail["id"])
    return {"trail": full_trail, "active_step": step}


@router.post("/api/explore/deep-look")
def explore_deep_look(
    request: Request,
    body: DeepLookPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    check_picks_usage_budget(cfg, db, user)
    if body.medium not in VALID_MEDIA:
        raise HTTPException(status_code=400, detail="Medium must be 'book' or 'movie'.")
    use_admin_sub = user["role"] == "admin" and cfg.admin_auth_mode != "api_key"
    info = explain_pick_deep_look(
        cfg,
        db,
        user["email"],
        medium=body.medium,
        title=body.title,
        creator=body.creator,
        release_year=body.release_year,
        description=body.description,
        use_admin_subscription=use_admin_sub,
        user_id=user["email"],
    )
    record_ai_usage(
        db,
        user["email"],
        workflow="deep_look",
        model=str(info.get("model_used") or ""),
        usage=info.get("usage"),
        auth_mode=str(info.get("auth_mode") or "api_key"),
    )
    return {"deep_look": info}
