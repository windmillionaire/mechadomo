"""Structured stage board (artifact) CRUD, checklist toggling, comments, and approval votes."""

from __future__ import annotations

import json
import shutil
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app.prompts import ensure_trip_workspace
from app.routes.deps import (
    get_current_user,
    get_db,
    get_event_hub,
    get_settings,
    require_csrf,
    require_trip,
)
from app.routes.schemas import (
    ApprovalToggleRequest,
    ArtifactManualCreateRequest,
    ArtifactUpdateRequest,
    ChecklistToggleRequest,
    CommentCreateRequest,
)
from app.templates import next_artifact_slug, normalize_artifact_payload

router = APIRouter()


@router.post("/api/trips/{trip_id}/artifacts", dependencies=[Depends(require_csrf)])
def create_manual_artifact(
    request: Request,
    trip_id: str,
    body: ArtifactManualCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, user)
    existing_slugs = {a["slug"] for a in db.list_artifacts(trip_id)}
    slug = next_artifact_slug(existing_slugs, body.template_type, body.title)
    raw_payload = dict(body.data or {})
    raw_payload.setdefault("template_type", body.template_type)
    raw_payload.setdefault("stage", body.stage)
    raw_payload.setdefault("title", body.title)
    raw_payload.setdefault("summary", body.summary)
    tpl, stage, title, summary, normalized = normalize_artifact_payload(
        raw_payload,
        default_template=body.template_type,
        default_stage=body.stage,
        fallback_title=body.title,
    )
    art = db.upsert_artifact(
        trip_id=trip_id,
        slug=slug,
        stage=stage,
        template_type=tpl,
        title=title,
        summary=summary,
        data=normalized,
        leg_id=body.leg_id,
        created_by_email=user["email"],
        created_by_name=user["name"],
    )
    ensure_trip_workspace(cfg.trips_dir, db, trip_id)
    event_hub.publish(trip_id, "artifact_updated", {"artifact": art})
    return {"artifact": art}


@router.patch("/api/trips/{trip_id}/artifacts/{artifact_id}", dependencies=[Depends(require_csrf)])
def patch_artifact(
    request: Request,
    trip_id: str,
    artifact_id: str,
    body: ArtifactUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, user)
    existing = db.get_artifact(trip_id, artifact_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Artifact not found.")
    if user["role"] != "admin" and existing.get("created_by_email") != user["email"]:
        raise HTTPException(status_code=403, detail="Only the admin or board creator can edit this board.")

    new_data = None
    new_title = body.title
    new_summary = body.summary
    if body.data is not None:
        merged = dict(body.data)
        merged.setdefault("template_type", existing["template_type"])
        merged.setdefault("stage", existing["stage"])
        merged.setdefault("title", body.title if body.title is not None else existing["title"])
        merged.setdefault("summary", body.summary if body.summary is not None else existing["summary"])
        _, _, norm_title, norm_summary, new_data = normalize_artifact_payload(
            merged,
            default_template=existing["template_type"],
            default_stage=existing["stage"],
            fallback_title=existing["title"],
        )
        if new_title is None:
            new_title = norm_title
        if new_summary is None:
            new_summary = norm_summary

    updated = db.update_artifact_data(
        trip_id,
        artifact_id,
        title=new_title,
        summary=new_summary,
        leg_id=body.leg_id,
        data=new_data,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Artifact not found.")
    ensure_trip_workspace(cfg.trips_dir, db, trip_id)
    event_hub.publish(trip_id, "artifact_updated", {"artifact": updated})
    return {"artifact": updated}


@router.patch(
    "/api/trips/{trip_id}/artifacts/{artifact_id}/checklist-item",
    dependencies=[Depends(require_csrf)],
)
def toggle_checklist_item_atomic(
    request: Request,
    trip_id: str,
    artifact_id: str,
    body: ChecklistToggleRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, user)
    existing = db.get_artifact(trip_id, artifact_id)
    if not existing or existing["template_type"] != "prep_checklist":
        raise HTTPException(status_code=404, detail="Checklist board not found.")
    next_data = json.loads(json.dumps(existing.get("data") or {}))
    found = False
    for grp in next_data.get("groups") or []:
        if grp.get("id") == body.group_id:
            for it in grp.get("items") or []:
                if it.get("id") == body.item_id:
                    it["checked"] = bool(body.checked)
                    found = True
                    break
    if not found:
        raise HTTPException(status_code=404, detail="Checklist item not found.")
    updated = db.update_artifact_data(trip_id, artifact_id, data=next_data)
    if not updated:
        raise HTTPException(status_code=404, detail="Checklist board not found.")
    ensure_trip_workspace(cfg.trips_dir, db, trip_id)
    event_hub.publish(trip_id, "artifact_updated", {"artifact": updated})
    return {"artifact": updated}


@router.delete("/api/trips/{trip_id}/artifacts/{artifact_id}", dependencies=[Depends(require_csrf)])
def delete_artifact(
    request: Request,
    trip_id: str,
    artifact_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    cfg = get_settings(request)
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, user)
    existing = db.get_artifact(trip_id, artifact_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Artifact not found.")
    if user["role"] != "admin" and existing.get("created_by_email") != user["email"]:
        raise HTTPException(status_code=403, detail="Only the admin or creator can delete this board.")
    deleted = db.delete_artifact(trip_id, artifact_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Artifact not found.")
    art_dir = (cfg.trips_dir / trip_id / "artifacts" / deleted["slug"]).resolve()
    if art_dir.is_dir():
        shutil.rmtree(art_dir, ignore_errors=True)
    event_hub.publish(trip_id, "artifact_deleted", {"artifact_id": artifact_id})
    return {"ok": True}


@router.post("/api/trips/{trip_id}/artifacts/{artifact_id}/comments", dependencies=[Depends(require_csrf)])
def add_artifact_comment(
    request: Request,
    trip_id: str,
    artifact_id: str,
    body: CommentCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, user)
    if not db.get_artifact(trip_id, artifact_id):
        raise HTTPException(status_code=404, detail="Artifact not found.")
    text = body.body.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Comment cannot be empty.")
    comment = db.add_artifact_comment(
        artifact_id=artifact_id,
        option_id=body.option_id,
        user_email=user["email"],
        user_name=user["name"],
        body=text[:1500],
    )
    event_hub.publish(trip_id, "comment_added", {"artifact_id": artifact_id, "comment": comment})
    return {"comment": comment}


@router.delete(
    "/api/trips/{trip_id}/artifacts/{artifact_id}/comments/{comment_id}",
    dependencies=[Depends(require_csrf)],
)
def delete_artifact_comment(
    request: Request,
    trip_id: str,
    artifact_id: str,
    comment_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, user)
    if not db.get_artifact(trip_id, artifact_id):
        raise HTTPException(status_code=404, detail="Artifact not found.")
    ok = db.delete_artifact_comment(
        artifact_id=artifact_id,
        comment_id=comment_id,
        requester_email=user["email"],
        requester_role=user["role"],
    )
    if not ok:
        raise HTTPException(status_code=404, detail="Comment not found or not permitted.")
    event_hub.publish(trip_id, "comment_deleted", {"artifact_id": artifact_id, "comment_id": comment_id})
    return {"ok": True}


@router.post("/api/trips/{trip_id}/artifacts/{artifact_id}/approvals/toggle", dependencies=[Depends(require_csrf)])
def toggle_artifact_approval(
    request: Request,
    trip_id: str,
    artifact_id: str,
    body: ApprovalToggleRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, user)
    if not db.get_artifact(trip_id, artifact_id):
        raise HTTPException(status_code=404, detail="Artifact not found.")
    active_vote, approvals = db.toggle_artifact_approval(
        artifact_id=artifact_id,
        option_id=body.option_id,
        user_email=user["email"],
        user_name=user["name"],
        vote=body.vote,
    )
    event_hub.publish(
        trip_id,
        "approval_toggled",
        {"artifact_id": artifact_id, "option_id": body.option_id, "approvals": approvals},
    )
    return {"approved": bool(active_vote), "vote": active_vote, "approvals": approvals}
