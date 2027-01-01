"""Accounts, snapshots, holdings CRUD, and Gemini screenshot/text holding extractor routes."""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.extractor import MAX_EXTRACT_BYTES, ExtractionError, normalize_screenshot_bytes
from app.privacy import infer_account_classification, mask_account_number, suggest_classification
from app.routes.deps import (
    HoldingPayload,
    check_usage_limits,
    delete_disk_file_safely,
    get_current_user,
    parse_bool_flag,
    parse_upload_request,
    request_tz,
    safe_filename,
)
from toolbox_core.tz import today_iso_in_tz

router = APIRouter()


class AccountCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    institution: str = Field(default="", max_length=80)
    account_mask: str = Field(default="", max_length=24)
    account_type: str = Field(default="taxable_brokerage")
    tax_bucket: str = Field(default="taxable")
    is_auto_rebalancing: bool = False
    notes: str = Field(default="", max_length=500)


class AccountUpdateRequest(BaseModel):
    name: str | None = None
    institution: str | None = None
    account_mask: str | None = None
    account_type: str | None = None
    tax_bucket: str | None = None
    is_auto_rebalancing: bool | None = None
    notes: str | None = Field(default=None, max_length=500)


class HoldingUpdateRequest(BaseModel):
    ticker: str | None = None
    name: str | None = None
    shares: float | None = None
    price_usd: float | None = None
    market_value_usd: float | None = None
    cost_basis_usd: float | None = None
    has_short_term_lots: bool | None = None
    is_cash: bool | None = None
    rebalance_policy: str | None = None
    daf_priority: bool | None = None
    notes: str | None = Field(default=None, max_length=500)


class SnapshotCreateRequest(BaseModel):
    as_of_date: str = ""
    source_type: str = "manual"
    reported_total_usd: float | None = None
    notes: str = ""
    holdings: list[HoldingPayload]


@router.post("/api/accounts")
def create_account(
    request: Request,
    body: AccountCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    acc = request.app.state.db.create_account(
        user["id"],
        name=body.name,
        institution=body.institution,
        account_mask=mask_account_number(body.account_mask) if body.account_mask else "",
        account_type=body.account_type,
        tax_bucket=body.tax_bucket,
        is_auto_rebalancing=body.is_auto_rebalancing,
        notes=body.notes,
    )
    return {"account": acc}


@router.patch("/api/accounts/{account_id}")
def update_account(
    request: Request,
    account_id: str,
    body: AccountUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    patch = body.model_dump(exclude_none=True)
    if "account_mask" in patch and patch["account_mask"]:
        patch["account_mask"] = mask_account_number(patch["account_mask"])
    acc = request.app.state.db.update_account(user["id"], account_id, patch)
    if not acc:
        raise HTTPException(status_code=404, detail="Account not found.")
    return {"account": acc}


@router.delete("/api/accounts/{account_id}")
def delete_account(
    request: Request,
    account_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    cfg = request.app.state.settings
    db = request.app.state.db
    snaps = db.list_snapshots(user["id"], account_id=account_id)
    for s in snaps:
        if s.get("raw_file_path"):
            delete_disk_file_safely(s["raw_file_path"], cfg.user_statements_dir(user["id"]))
    ok = db.delete_account(user["id"], account_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Account not found.")
    return {"ok": True}


@router.post("/api/accounts/{account_id}/snapshots")
def create_snapshot(
    request: Request,
    account_id: str,
    body: SnapshotCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    as_of = (
        body.as_of_date[:10]
        if re.match(r"^\d{4}-\d{2}-\d{2}", body.as_of_date or "")
        else today_iso_in_tz(request_tz(request, user))
    )
    try:
        snap = request.app.state.db.create_snapshot(
            user["id"],
            account_id=account_id,
            as_of_date=as_of,
            holdings=[h.model_dump() for h in body.holdings],
            source_type=body.source_type,
            reported_total_usd=body.reported_total_usd,
            notes=body.notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"snapshot": snap}


@router.get("/api/snapshots")
def list_snapshots(
    request: Request,
    account_id: str | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return {"snapshots": request.app.state.db.list_snapshots(user["id"], account_id=account_id)}


@router.get("/api/snapshots/{snapshot_id}")
def get_snapshot(
    request: Request,
    snapshot_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    snap = request.app.state.db.get_snapshot(user["id"], snapshot_id)
    if not snap:
        raise HTTPException(status_code=404, detail="Snapshot not found.")
    return {"snapshot": snap}


@router.delete("/api/snapshots/{snapshot_id}")
def delete_snapshot(
    request: Request,
    snapshot_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    cfg = request.app.state.settings
    raw_path = request.app.state.db.delete_snapshot(user["id"], snapshot_id)
    if raw_path is None:
        raise HTTPException(status_code=404, detail="Snapshot not found.")
    if raw_path:
        delete_disk_file_safely(raw_path, cfg.user_statements_dir(user["id"]))
    return {"ok": True}


@router.post("/api/snapshots/{snapshot_id}/purge-raw-file")
def purge_snapshot_raw_file(
    request: Request,
    snapshot_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    cfg = request.app.state.settings
    raw_path = request.app.state.db.clear_snapshot_raw_file(user["id"], snapshot_id)
    if raw_path is None:
        raise HTTPException(status_code=404, detail="Snapshot not found.")
    deleted = delete_disk_file_safely(raw_path, cfg.user_statements_dir(user["id"]))
    return {"ok": True, "file_deleted": deleted}


@router.post("/api/snapshots/{snapshot_id}/holdings")
def add_holding(
    request: Request,
    snapshot_id: str,
    body: HoldingPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        holding = request.app.state.db.add_holding_to_snapshot(user["id"], snapshot_id, body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"holding": holding}


@router.patch("/api/holdings/{holding_id}")
def update_holding(
    request: Request,
    holding_id: str,
    body: HoldingUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    h = request.app.state.db.update_holding(user["id"], holding_id, body.model_dump(exclude_none=True))
    if not h:
        raise HTTPException(status_code=404, detail="Holding not found.")
    return {"holding": h}


@router.delete("/api/holdings/{holding_id}")
def delete_holding(
    request: Request,
    holding_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    if not request.app.state.db.delete_holding(user["id"], holding_id):
        raise HTTPException(status_code=404, detail="Holding not found.")
    return {"ok": True}


async def extract_and_optionally_stage_holdings(
    request: Request,
    user: dict[str, Any],
    *,
    raw_bytes: bytes | None,
    raw_filename: str = "screenshot.png",
    raw_content_type: str = "",
    clean_text: str = "",
    mode: str = "table",
    stage: bool = False,
    existing_account_id: str = "",
    allow_auto_match: bool = False,
) -> dict[str, Any]:
    """Run in-memory GeminiHoldingExtractor (zero raw-file disk persistence) and optionally stage ready import."""
    cfg = request.app.state.settings
    db = request.app.state.db
    await asyncio.to_thread(check_usage_limits, cfg, db, user, auth_mode="api_key")

    img_bytes: bytes | None = None
    mime_type = ""
    orig_name = "pasted_text"

    if raw_bytes is not None and (raw_bytes or not clean_text):
        orig_name = safe_filename(raw_filename or "screenshot.png")
        try:
            img_bytes, mime_type = await asyncio.to_thread(
                normalize_screenshot_bytes,
                raw_bytes,
                filename=orig_name,
                content_type=raw_content_type,
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    if not img_bytes and not clean_text:
        raise HTTPException(
            status_code=400,
            detail="Provide pasted holding text or a brokerage screenshot/PDF to extract.",
        )

    norm_mode = "single" if mode == "single" else "table"
    extract_kwargs: dict[str, Any] = {
        "raw_bytes": img_bytes,
        "mime_type": mime_type,
        "mode": norm_mode,
    }
    if clean_text:
        extract_kwargs["text"] = clean_text

    t0 = time.monotonic()
    try:
        res = await asyncio.to_thread(request.app.state.extractor.extract, **extract_kwargs)
    except ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    elapsed = time.monotonic() - t0

    extracted = res.get("extracted") or {}
    model_used = str(res.get("model") or "gemini-helium")
    usage = res.get("usage") or {}
    req_tz = request_tz(request, user)

    def _finalize_extraction() -> dict[str, Any]:
        db.log_usage(
            user_id=user["id"],
            email=user["email"],
            user_role=user["role"],
            auth_mode="gemini_api",
            workflow="screenshot_extract",
            model=model_used,
            usage=usage,
            duration_seconds=elapsed,
        )

        target_buckets = db.list_target_buckets(user["id"])
        holdings = list(extracted.get("holdings") or [])
        for h in holdings:
            sugg = suggest_classification(
                str(h.get("ticker") or ""),
                str(h.get("name") or ""),
                bool(h.get("is_cash")),
                target_buckets,
            )
            h["suggested_asset_kind"] = sugg["asset_kind"]
            h["suggested_splits"] = sugg["splits"]

        out: dict[str, Any] = {
            "extracted": extracted,
            "model": model_used,
        }

        if stage:
            if not holdings:
                raise HTTPException(
                    status_code=422,
                    detail="No portfolio holdings could be detected in this screenshot.",
                )
            existing_acc = None
            clean_acc_id = (existing_account_id or "").strip()
            if clean_acc_id and clean_acc_id != "__new__":
                existing_acc = db.get_account(user["id"], clean_acc_id)
                if not existing_acc:
                    raise HTTPException(status_code=404, detail="Selected account not found.")

            acc_name = (
                existing_acc["name"]
                if existing_acc
                else (extracted.get("account_name") or "Screenshot Import")
            )
            institution = (
                existing_acc["institution"]
                if existing_acc
                else (extracted.get("institution") or "")
            )
            account_mask = (
                existing_acc["account_mask"]
                if existing_acc
                else (extracted.get("account_mask") or "")
            )
            inferred_type, inferred_tb = infer_account_classification(acc_name, institution)
            acc_entry: dict[str, Any] = {
                "account_name": acc_name,
                "institution": institution,
                "account_mask": account_mask,
                "account_type": existing_acc["account_type"] if existing_acc else inferred_type,
                "tax_bucket": existing_acc["tax_bucket"] if existing_acc else inferred_tb,
                "is_auto_rebalancing": bool(existing_acc["is_auto_rebalancing"]) if existing_acc else False,
                "as_of_date": extracted.get("as_of_date") or today_iso_in_tz(req_tz),
                "reported_total_usd": round(sum(float(h.get("market_value_usd") or 0.0) for h in holdings), 2),
                "holdings": holdings,
                "include_in_import": True,
            }
            if existing_acc:
                acc_entry["existing_account_id"] = existing_acc["id"]
            elif not allow_auto_match or clean_acc_id == "__new__":
                acc_entry["existing_account_id"] = "__new__"

            staged = db.create_staged_import(
                user["id"],
                filename=f"Screenshot: {orig_name}",
                source_type="screenshot",
                raw_file_path="",
                scrubbed_preview="",
                pii_redactions={},
                status="ready",
                parsed_payload={
                    "parser_mode": "gemini_helium_screenshot",
                    "reconciliation_notes": extracted.get("notes")
                    or f"Extracted {len(holdings)} holding(s) in memory via AI (no raw image saved). Verify numbers before committing.",
                    "accounts": [acc_entry],
                },
                delete_raw_on_commit=True,
            )
            out["import"] = staged

        return out

    return await asyncio.to_thread(_finalize_extraction)


@router.post("/api/holdings/extract-screenshot")
async def extract_holding_screenshot(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Extract holding row(s) from pasted text and/or a brokerage screenshot/PDF via Gemini Helium."""
    fields, uploaded_file = await parse_upload_request(
        request,
        allow_json=True,
        max_file_bytes=MAX_EXTRACT_BYTES,
    )
    clean_text = (fields.get("text") or "").strip()
    stage = parse_bool_flag(fields.get("stage"), default=False)
    mode = (fields.get("mode") or "table").strip().lower()
    existing_account_id = (fields.get("existing_account_id") or "").strip()

    raw_bytes: bytes | None = None
    raw_filename = "screenshot.png"
    raw_content_type = ""
    if uploaded_file is not None:
        raw_bytes, raw_filename, raw_content_type = uploaded_file

    return await extract_and_optionally_stage_holdings(
        request,
        user,
        raw_bytes=raw_bytes,
        raw_filename=raw_filename,
        raw_content_type=raw_content_type,
        clean_text=clean_text,
        mode=mode,
        stage=stage,
        existing_account_id=existing_account_id,
        allow_auto_match=False,
    )
