"""Grants, DAF contributions, balance checkpoints, and grant slates CRUD routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.routes.deps import get_current_user, get_db
from app.routes.schemas import (
    ContributionCreateRequest,
    ContributionUpdateRequest,
    DafCheckpointRequest,
    GrantCreateRequest,
    GrantUpdateRequest,
    SlateExecuteRequest,
    SlateUpsertRequest,
)

router = APIRouter()


# ── Grants ───────────────────────────────────────────────────────────────────


@router.get("/api/grants")
def api_list_grants(
    request: Request,
    date_from: str = Query(default=""),
    date_to: str = Query(default=""),
    channel: str = Query(default="all"),
    org_id: str = Query(default=""),
    cause_id: str = Query(default=""),
    search: str = Query(default=""),
    user: dict[str, Any] = Depends(get_current_user),
) -> list[dict[str, Any]]:
    return get_db(request).list_grants(
        user["id"],
        date_from=date_from,
        date_to=date_to,
        channel=channel,
        org_id=org_id,
        cause_id=cause_id,
        search=search,
    )


@router.post("/api/grants", status_code=201)
def api_create_grant(
    request: Request,
    body: GrantCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    oid = body.org_id
    if not oid:
        if not body.org_name.strip():
            raise HTTPException(status_code=400, detail="Either org_id or org_name is required.")
        org, _ = db.find_or_create_org(
            uid, name=body.org_name, ein=body.ein, cause_bucket_id=body.cause_bucket_id
        )
        oid = org["id"]
    elif not db.get_org(uid, oid):
        raise HTTPException(status_code=404, detail="Organization not found.")
    return db.create_grant(
        uid,
        org_id=oid,
        grant_date=body.grant_date,
        paid_date=body.paid_date,
        amount_usd=body.amount_usd,
        channel=body.channel,
        status=body.status,
        designation=body.designation,
        is_recurring=body.is_recurring,
        cwa_received=body.cwa_received,
        memo=body.memo,
        raw_org_name=body.org_name,
    )


@router.patch("/api/grants/{grant_id}")
def api_update_grant(
    request: Request,
    grant_id: str,
    body: GrantUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    updated = get_db(request).update_grant(user["id"], grant_id, body.model_dump(exclude_none=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Grant not found.")
    return updated


@router.delete("/api/grants/{grant_id}")
def api_delete_grant(
    request: Request, grant_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, bool]:
    if not get_db(request).delete_grant(user["id"], grant_id):
        raise HTTPException(status_code=404, detail="Grant not found.")
    return {"deleted": True}


# ── Contributions ────────────────────────────────────────────────────────────


@router.get("/api/contributions")
def api_list_contributions(
    request: Request,
    date_from: str = Query(default=""),
    date_to: str = Query(default=""),
    user: dict[str, Any] = Depends(get_current_user),
) -> list[dict[str, Any]]:
    return get_db(request).list_contributions(user["id"], date_from=date_from, date_to=date_to)


@router.post("/api/contributions", status_code=201)
def api_create_contribution(
    request: Request,
    body: ContributionCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return get_db(request).create_contribution(user["id"], **body.model_dump())


@router.patch("/api/contributions/{contrib_id}")
def api_update_contribution(
    request: Request,
    contrib_id: str,
    body: ContributionUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    updated = get_db(request).update_contribution(user["id"], contrib_id, body.model_dump(exclude_unset=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Contribution not found.")
    return updated


@router.delete("/api/contributions/{contrib_id}")
def api_delete_contribution(
    request: Request, contrib_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, bool]:
    if not get_db(request).delete_contribution(user["id"], contrib_id):
        raise HTTPException(status_code=404, detail="Contribution not found.")
    return {"deleted": True}


# ── DAF Checkpoints ──────────────────────────────────────────────────────────


@router.get("/api/daf-checkpoints")
def api_list_checkpoints(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    return get_db(request).list_daf_checkpoints(user["id"])


@router.post("/api/daf-checkpoints", status_code=201)
def api_upsert_checkpoint(
    request: Request,
    body: DafCheckpointRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return get_db(request).upsert_daf_checkpoint(
        user["id"],
        as_of_date=body.as_of_date,
        balance_usd=body.balance_usd,
        source="manual",
        holdings=body.holdings,
        notes=body.notes,
    )


@router.delete("/api/daf-checkpoints/{checkpoint_id}")
def api_delete_checkpoint(
    request: Request, checkpoint_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, bool]:
    if not get_db(request).delete_daf_checkpoint(user["id"], checkpoint_id):
        raise HTTPException(status_code=404, detail="DAF checkpoint not found.")
    return {"deleted": True}


# ── Grant Slates ─────────────────────────────────────────────────────────────


@router.get("/api/slates")
def api_list_slates(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    return get_db(request).list_slates(user["id"])


@router.post("/api/slates", status_code=201)
def api_create_slate(
    request: Request,
    body: SlateUpsertRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return get_db(request).create_or_replace_slate(
        user["id"],
        title=body.title,
        target_budget_usd=body.target_budget_usd,
        notes=body.notes,
        items=[it.model_dump() for it in body.items],
    )


@router.put("/api/slates/{slate_id}")
def api_update_slate(
    request: Request,
    slate_id: str,
    body: SlateUpsertRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return get_db(request).create_or_replace_slate(
            user["id"],
            slate_id=slate_id,
            title=body.title,
            target_budget_usd=body.target_budget_usd,
            notes=body.notes,
            items=[it.model_dump() for it in body.items],
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/api/slates/{slate_id}")
def api_delete_slate(
    request: Request, slate_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, bool]:
    if not get_db(request).delete_slate(user["id"], slate_id):
        raise HTTPException(status_code=404, detail="Grant slate not found.")
    return {"deleted": True}


@router.post("/api/slates/{slate_id}/execute")
def api_execute_slate(
    request: Request,
    slate_id: str,
    body: SlateExecuteRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return get_db(request).execute_slate(
            user["id"],
            slate_id,
            grant_date=body.grant_date,
            channel=body.channel,
            item_ids=body.item_ids,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
