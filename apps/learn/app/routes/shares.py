"""Cross-user lesson sharing (copy-on-open + trail cloning) routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app.prompts import list_lesson_artifacts
from app.routes.deps import (
    copy_lesson_assets,
    enrich_lesson_response,
    get_db,
    get_memory_client,
    get_settings,
    get_signer,
    overlay_lesson_memory_cards,
    require_user,
)
from app.routes.schemas import LessonShareCreateRequest
from toolbox_core.sample_workspace import is_sample_email, is_sample_user

router = APIRouter()


@router.get("/api/share/recipients")
def api_share_recipients(
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    if is_sample_user(user):
        return {"recipients": []}
    cfg = get_settings(request)
    db = get_db(request)
    my_email = str(user.get("email") or "").strip().lower()
    by_email: dict[str, dict[str, Any]] = {}
    for u in db.list_users():
        em = str(u.get("email") or "").strip().lower()
        if not em or em == my_email or is_sample_email(em):
            continue
        if not cfg.role_for_email(em):
            continue
        by_email[em] = {
            "email": em,
            "name": str(u.get("name") or "").strip() or em.split("@")[0],
            "signed_in": True,
        }
    admins, members = cfg.effective_allowlists()
    for em in sorted(admins | members):
        norm = em.strip().lower()
        if not norm or norm == my_email or norm in by_email:
            continue
        by_email[norm] = {
            "email": norm,
            "name": norm.split("@")[0],
            "signed_in": False,
        }
    recipients = sorted(by_email.values(), key=lambda r: (r["name"].lower(), r["email"]))
    return {"recipients": recipients}


@router.post("/api/lessons/{lesson_id}/share")
def api_create_lesson_share(
    lesson_id: str,
    body: LessonShareCreateRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    if is_sample_user(user):
        raise HTTPException(
            status_code=403,
            detail="Lesson sharing to household members is disabled in Sample Workspace.",
        )
    cfg = get_settings(request)
    db = get_db(request)
    bundle = db.get_lesson_bundle(user["id"], lesson_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Lesson not found.")

    target_slug = (body.target_artifact_slug or "").strip()
    target_art_title = ""
    if target_slug:
        artifacts = list_lesson_artifacts(cfg.lesson_dir(user["id"], lesson_id))
        matched = next((a for a in artifacts if a.get("slug") == target_slug), None)
        if matched:
            target_art_title = str(matched.get("title") or target_slug)
        else:
            target_slug = ""

    target_sec = (body.target_section_id or "").strip()
    target_sec_heading = ""
    if target_sec:
        matched_sec = next((s for s in bundle.get("sections", []) if s["id"] == target_sec), None)
        if matched_sec:
            target_sec_heading = str(matched_sec.get("heading") or "")
        else:
            target_sec = ""

    # Filter recipients to allowlisted family accounts (link itself still works for any allowlisted user)
    valid_recips = [
        em.strip().lower()
        for em in body.recipient_emails
        if em and em.strip() and cfg.role_for_email(em.strip().lower())
    ]

    share = db.create_lesson_share(
        owner_user=user,
        lesson_id=lesson_id,
        recipient_emails=valid_recips,
        note=body.note,
        include_trail=body.include_trail,
        target_artifact_slug=target_slug,
        target_artifact_title=target_art_title,
        target_section_id=target_sec,
    )
    if not share:
        raise HTTPException(status_code=404, detail="Lesson not found.")
    share_hash = f"#share={share['id']}"
    share["share_url"] = f"{cfg.app_origin.rstrip('/')}/{share_hash}"
    share["target_section_heading"] = target_sec_heading
    return {"share": share}


@router.get("/api/lessons/{lesson_id}/shares")
def api_list_lesson_shares(
    lesson_id: str,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    bundle = db.get_lesson_bundle(user["id"], lesson_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Lesson not found.")
    sec_headings = {str(s["id"]): str(s.get("heading") or "") for s in bundle.get("sections", [])}
    shares = db.list_lesson_shares(user["id"], lesson_id)
    origin = cfg.app_origin.rstrip("/")
    for sh in shares:
        sh["share_url"] = f"{origin}/#share={sh['id']}"
        sid = str(sh.get("target_section_id") or "")
        sh["target_section_heading"] = sec_headings.get(sid, "") if sid else ""
    return {"shares": shares}


@router.get("/api/shares/inbox")
def api_shares_inbox(
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    if is_sample_user(user):
        return {"shares": []}
    db = get_db(request)
    items = db.list_shared_inbox(str(user.get("email") or ""))
    return {"shares": items}


@router.post("/api/shares/{share_id}/open")
def api_open_share(
    share_id: str,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    if is_sample_user(user):
        raise HTTPException(
            status_code=403,
            detail="Opening shared household lessons is disabled in Sample Workspace.",
        )
    cfg = get_settings(request)
    db = get_db(request)
    signer = get_signer(request)
    result, copy_jobs = db.clone_shared_lesson_for_user(share_id, user)
    if not result:
        raise HTTPException(status_code=404, detail="Shared topic not found or no longer available.")
    for owner_uid, src_lid, dst_uid, dst_lid in copy_jobs:
        copy_lesson_assets(cfg, owner_uid, src_lid, dst_uid, dst_lid)
    bundle = db.get_lesson_bundle(user["id"], result["lesson_id"])
    if not bundle:
        raise HTTPException(status_code=404, detail="Could not load shared topic.")
    overlay_lesson_memory_cards(get_memory_client(request), user, bundle)
    return {
        "lesson": enrich_lesson_response(cfg, signer, user["id"], bundle),
        "reused": result["reused"],
        "is_owner": result["is_owner"],
        "target_artifact_slug": result["target_artifact_slug"],
        "target_section_id": result["target_section_id"],
        "shared_by_name": result["shared_by_name"],
        "shared_note": result["shared_note"],
    }


@router.post("/api/shares/{share_id}/dismiss")
def api_dismiss_share(
    share_id: str,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, bool]:
    db = get_db(request)
    db.dismiss_shared_inbox_item(share_id, str(user.get("email") or ""))
    return {"ok": True}


@router.delete("/api/lessons/{lesson_id}/shares/{share_id}")
def api_revoke_lesson_share(
    lesson_id: str,
    share_id: str,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, bool]:
    db = get_db(request)
    if not db.revoke_lesson_share(user["id"], lesson_id, share_id):
        raise HTTPException(status_code=404, detail="Share not found.")
    return {"ok": True}
