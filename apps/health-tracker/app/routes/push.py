"""Web Push notification settings, subscriptions, and test dispatch routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.push_client import PushClientError, subscription_id_for_endpoint
from app.routes.deps import (
    compute_live_evening_rundown,
    fire_push_daily_summary,
    get_current_user,
    get_db,
    get_push,
    get_settings,
    user_tz,
)
from app.routes.schemas import PushPreferencesRequest, PushSubscribeRequest, PushTestRequest

router = APIRouter(prefix="/api/push")


@router.get("/settings")
def get_push_settings(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    push = get_push(request)
    uid = user["id"]
    prefs = db.get_push_preferences(uid)
    subs = db.list_push_subscriptions(uid)
    pruned_expired = 0
    lister = getattr(push, "list_active_sub_ids", None)
    if push.configured and subs and callable(lister):
        active_ids = lister(user_id=uid)
        if active_ids is not None:
            for s in subs:
                sid = str(s.get("sub_id") or "")
                if sid and sid not in active_ids:
                    db.delete_push_subscription(uid, sub_id=sid)
                    pruned_expired += 1
            if pruned_expired:
                subs = db.list_push_subscriptions(uid)
    tz = user_tz(request, db, uid)
    return {
        "configured": push.configured,
        "vapid_public_key": cfg.vapid_public_key if push.configured else "",
        "effective_timezone": tz,
        "preferences": prefs,
        "subscriptions_count": len(subs),
        "pruned_expired": pruned_expired,
        "devices": [
            {
                "sub_id": s["sub_id"],
                "device_label": s.get("device_label") or "Browser device",
                "updated_at": s["updated_at"],
            }
            for s in subs
        ],
    }


@router.post("/subscribe")
def subscribe_push(
    request: Request,
    req: PushSubscribeRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if not req.endpoint.strip().startswith("https://"):
        raise HTTPException(status_code=400, detail="Push endpoint must use HTTPS.")
    db = get_db(request)
    push = get_push(request)
    uid = user["id"]
    tz = user_tz(request, db, uid)
    sub_id = subscription_id_for_endpoint(req.endpoint)
    sub = db.upsert_push_subscription(
        uid,
        sub_id=sub_id,
        endpoint=req.endpoint.strip(),
        p256dh=req.p256dh.strip(),
        auth=req.auth.strip(),
        device_label=req.device_label.strip(),
    )
    prefs = db.get_push_preferences(uid)
    synced = False
    if push.configured:
        try:
            push.sync_subscription(user_id=uid, sub=sub, prefs=prefs, timezone=tz)
            synced = True
        except PushClientError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        fire_push_daily_summary(db, push, uid, tz)
    return {
        "ok": True,
        "sub_id": sub_id,
        "synced": synced,
        "subscriptions_count": len(db.list_push_subscriptions(uid)),
    }


@router.put("/preferences")
def update_push_preferences(
    request: Request,
    req: PushPreferencesRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    push = get_push(request)
    uid = user["id"]
    tz = user_tz(request, db, uid)
    prefs = db.update_push_preferences(uid, req.model_dump(exclude_none=True))
    subs = db.list_push_subscriptions(uid)
    synced_count = 0
    if push.configured and subs:
        for sub in subs:
            try:
                push.sync_subscription(user_id=uid, sub=sub, prefs=prefs, timezone=tz)
                synced_count += 1
            except PushClientError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        fire_push_daily_summary(db, push, uid, tz)
    return {
        "ok": True,
        "preferences": prefs,
        "synced_count": synced_count,
        "subscriptions_count": len(subs),
    }


@router.delete("/subscribe")
def unsubscribe_push(
    request: Request,
    endpoint: str = Query(default=""),
    sub_id: str = Query(default=""),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    push = get_push(request)
    uid = user["id"]
    removed_ids = db.delete_push_subscription(uid, endpoint=endpoint.strip(), sub_id=sub_id.strip())
    for sid in removed_ids:
        push.delete_subscription(sub_id=sid)
    return {
        "ok": True,
        "removed": len(removed_ids),
        "subscriptions_count": len(db.list_push_subscriptions(uid)),
    }


@router.post("/test")
def send_test_push(
    request: Request,
    req: PushTestRequest | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    push = get_push(request)
    uid = user["id"]
    subs = db.list_push_subscriptions(uid)
    if not subs:
        raise HTTPException(
            status_code=400,
            detail="No subscribed device yet. Enable notifications on this device first.",
        )
    target_sub_id = (req.sub_id if req else "").strip()
    tz = user_tz(request, db, uid)
    _, rundown = compute_live_evening_rundown(db, uid, tz)
    try:
        res = push.send_test(
            user_id=uid,
            sub_id=target_sub_id,
            title="Evening Health Check-In",
            body=rundown,
        )
    except PushClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    # Clean up any locally stored subscriptions reported expired by push service
    for item in res.get("results") or []:
        if isinstance(item, dict) and item.get("expired") and item.get("sub_id"):
            db.delete_push_subscription(uid, sub_id=str(item["sub_id"]))
    return {"ok": bool(res.get("ok")), **res}
