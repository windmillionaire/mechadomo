"""Privacy-first statement upload, staged review, AI parsing, commit, and discard routes."""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.db import new_id, normalize_symbol_key
from app.privacy import (
    extract_pdf_text,
    infer_account_classification,
    mask_account_number,
    parse_csv_statement,
    suggest_classification,
)
from app.prompts import build_statement_extraction_prompt, extract_statement_json
from app.routes.deps import (
    MAX_UPLOAD_BYTES,
    HoldingPayload,
    check_usage_limits,
    delete_disk_file_safely,
    get_current_user,
    parse_bool_flag,
    parse_upload_request,
    safe_filename,
)
from toolbox_core.tz import resolve_request_tz, today_iso_in_tz

router = APIRouter()


class StagedImportUpdateRequest(BaseModel):
    parsed_payload: dict[str, Any] | None = None
    delete_raw_on_commit: bool | None = None


class StagedImportCommitRequest(BaseModel):
    parsed_payload: dict[str, Any] | None = None
    delete_raw_on_commit: bool | None = None


class StageRowsRequest(BaseModel):
    account_name: str = Field(default="Quick Paste Import", max_length=120)
    existing_account_id: str = ""
    institution: str = Field(default="", max_length=80)
    as_of_date: str = ""
    tax_bucket: str = "taxable"
    source_label: str = Field(default="Quick Paste", max_length=120)
    holdings: list[HoldingPayload] = Field(..., min_length=1)


@router.get("/api/imports")
def list_imports(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return {"imports": request.app.state.db.list_staged_imports(user["id"])}


@router.post("/api/imports/stage-rows")
def stage_quick_paste_rows(
    request: Request,
    body: StageRowsRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Stage deterministically parsed pasted rows into the Review & Confirm import flow."""
    db = request.app.state.db
    existing_acc = None
    clean_acc_id = (body.existing_account_id or "").strip()
    if clean_acc_id and clean_acc_id != "__new__":
        existing_acc = db.get_account(user["id"], clean_acc_id)
        if not existing_acc:
            raise HTTPException(status_code=404, detail="Selected account not found.")

    target_buckets = db.list_target_buckets(user["id"])
    staged_holdings: list[dict[str, Any]] = []
    for item in body.holdings:
        h = item.model_dump()
        h["ticker"] = re.sub(r"[^A-Za-z0-9.\-]", "", str(h.get("ticker") or "").strip()).upper()[:16]
        sugg = suggest_classification(h["ticker"], h["name"], bool(h.get("is_cash")), target_buckets)
        h["suggested_asset_kind"] = sugg["asset_kind"]
        h["suggested_splits"] = sugg["splits"]
        staged_holdings.append(h)

    acc_name = existing_acc["name"] if existing_acc else (body.account_name.strip() or "Quick Paste Import")
    institution = existing_acc["institution"] if existing_acc else body.institution.strip()
    inferred_type, inferred_tb = infer_account_classification(acc_name, institution)
    tax_bucket = (
        existing_acc["tax_bucket"]
        if existing_acc
        else (body.tax_bucket if body.tax_bucket in {"taxable", "tax_deferred", "tax_free"} else inferred_tb)
    )
    as_of = (
        body.as_of_date[:10]
        if re.match(r"^\d{4}-\d{2}-\d{2}", body.as_of_date or "")
        else today_iso_in_tz(resolve_request_tz(request))
    )
    total_val = round(sum(float(h.get("market_value_usd") or 0.0) for h in staged_holdings), 2)

    staged = db.create_staged_import(
        user["id"],
        filename=f"{body.source_label.strip() or 'Quick Paste'} ({len(staged_holdings)} rows)",
        source_type="quick_paste",
        raw_file_path="",
        scrubbed_preview="",
        pii_redactions={},
        status="ready",
        parsed_payload={
            "parser_mode": "quick_paste_local",
            "reconciliation_notes": f"Parsed {len(staged_holdings)} pasted holding row(s) locally without sending data to an AI model.",
            "accounts": [
                {
                    "existing_account_id": existing_acc["id"] if existing_acc else "__new__",
                    "account_name": acc_name,
                    "institution": institution,
                    "account_mask": existing_acc["account_mask"] if existing_acc else "",
                    "account_type": existing_acc["account_type"] if existing_acc else inferred_type,
                    "tax_bucket": tax_bucket,
                    "is_auto_rebalancing": bool(existing_acc["is_auto_rebalancing"]) if existing_acc else False,
                    "as_of_date": as_of,
                    "reported_total_usd": total_val,
                    "holdings": staged_holdings,
                    "include_in_import": True,
                }
            ],
        },
        delete_raw_on_commit=True,
    )
    return {"import": staged}


@router.get("/api/imports/{import_id}")
def get_import(
    request: Request,
    import_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = request.app.state.settings
    db = request.app.state.db
    runner = request.app.state.runner
    imp = db.get_staged_import(user["id"], import_id)
    if not imp:
        raise HTTPException(status_code=404, detail="Staged import not found.")
    check_usage_limits(cfg, db, user, auth_mode=runner.auth_mode_for_role(user["role"]))
    return {"import": imp}


@router.post("/api/imports/upload")
async def upload_statement(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = request.app.state.settings
    db = request.app.state.db
    fields, uploaded_file = await parse_upload_request(request, allow_json=False)
    delete_raw_on_commit = parse_bool_flag(fields.get("delete_raw_on_commit"), default=True)
    if uploaded_file is None:
        raise HTTPException(status_code=400, detail="Uploaded file is required.")
    raw_bytes, raw_filename, _raw_mime = uploaded_file
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Statement file exceeds 25 MB limit.")

    orig_name = safe_filename(raw_filename or "statement")
    ext = Path(orig_name).suffix.lower()

    def _process_upload() -> dict[str, Any]:
        stmt_dir = cfg.user_statements_dir(user["id"])
        stored_name = f"{new_id('raw')}_{orig_name}"
        stored_path = stmt_dir / stored_name
        stored_path.write_bytes(raw_bytes)
        os.chmod(stored_path, 0o600)

        target_buckets = db.list_target_buckets(user["id"])

        # 1. Local deterministic CSV parsing (never touches LLM!)
        if ext == ".csv":
            try:
                parsed = parse_csv_statement(raw_bytes, filename=orig_name)
                for acct in parsed["accounts"]:
                    for h in acct["holdings"]:
                        sugg = suggest_classification(h["ticker"], h["name"], h["is_cash"], target_buckets)
                        h["suggested_asset_kind"] = sugg["asset_kind"]
                        h["suggested_splits"] = sugg["splits"]
                staged = db.create_staged_import(
                    user["id"],
                    filename=orig_name,
                    source_type="csv",
                    raw_file_path=str(stored_path),
                    scrubbed_preview=parsed["scrubbed_preview"],
                    pii_redactions=parsed["pii_redactions"],
                    status="ready",
                    parsed_payload={
                        "parser_mode": "local_csv",
                        "reconciliation_notes": "Parsed locally in Python without sending statement data to an AI model.",
                        "accounts": parsed["accounts"],
                    },
                    delete_raw_on_commit=delete_raw_on_commit,
                )
                return {"import": staged}
            except ValueError as exc:
                staged = db.create_staged_import(
                    user["id"],
                    filename=orig_name,
                    source_type="csv",
                    raw_file_path=str(stored_path),
                    status="error",
                    error_message=str(exc),
                    delete_raw_on_commit=delete_raw_on_commit,
                )
                return {"import": staged}

        # 2. Digital PDF: extract text & scrub PII locally first!
        if ext == ".pdf":
            pdf_info = extract_pdf_text(stored_path)
            scrubbed_text = pdf_info["scrubbed_text"]
            scrubbed_path = stmt_dir / f"{stored_path.stem}_scrubbed.txt"
            if not pdf_info["is_scanned"] and scrubbed_text:
                scrubbed_path.write_text(scrubbed_text, encoding="utf-8")
                os.chmod(scrubbed_path, 0o600)
            staged = db.create_staged_import(
                user["id"],
                filename=orig_name,
                source_type="pdf",
                raw_file_path=str(stored_path),
                scrubbed_preview=scrubbed_text[:3000],
                pii_redactions=pdf_info["pii_redactions"],
                status="pending_ai",
                parsed_payload={
                    "parser_mode": "pdf_scanned" if pdf_info["is_scanned"] else "pdf_scrubbed_text",
                    "page_count": pdf_info["page_count"],
                    "is_scanned": pdf_info["is_scanned"],
                    "scrubbed_text_path": str(scrubbed_path)
                    if (not pdf_info["is_scanned"] and scrubbed_text)
                    else "",
                    "accounts": [],
                },
                delete_raw_on_commit=delete_raw_on_commit,
            )
            return {"import": staged}

        # 3. Screenshot / image statement (PNG, JPG, WEBP, HEIC)
        if ext in {".png", ".jpg", ".jpeg", ".webp", ".heic", ".heif"}:
            staged = db.create_staged_import(
                user["id"],
                filename=orig_name,
                source_type="screenshot",
                raw_file_path=str(stored_path),
                status="pending_ai",
                parsed_payload={
                    "parser_mode": "image_vision",
                    "is_scanned": True,
                    "accounts": [],
                },
                delete_raw_on_commit=delete_raw_on_commit,
            )
            return {"import": staged}

        delete_disk_file_safely(str(stored_path), stmt_dir)
        raise HTTPException(
            status_code=400,
            detail="Unsupported statement format. Upload a brokerage CSV, PDF, or screenshot image (PNG/JPG/WEBP/HEIC).",
        )

    return await asyncio.to_thread(_process_upload)


@router.post("/api/imports/{import_id}/parse-with-ai")
async def parse_import_with_ai(
    request: Request,
    import_id: str,
    allow_raw_image: bool = Query(default=False),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = request.app.state.settings
    db = request.app.state.db
    runner = request.app.state.runner

    def _prepare_ai_parse() -> tuple[dict[str, Any], Path, str, str]:
        imp = db.get_staged_import(user["id"], import_id)
        if not imp:
            raise HTTPException(status_code=404, detail="Staged import not found.")
        check_usage_limits(cfg, db, user, auth_mode=runner.auth_mode_for_role(user["role"]))

        if imp["status"] in {"committed", "discarded"}:
            raise HTTPException(status_code=409, detail="This import is already closed.")
        payload = imp.get("parsed_payload") or {}
        is_scanned = bool(payload.get("is_scanned"))
        if is_scanned and not allow_raw_image:
            raise HTTPException(
                status_code=400,
                detail="This statement is a scanned PDF or image that cannot be text-scrubbed locally. Confirm 'allow_raw_image=true' to send the image to sandboxed agy.",
            )

        ws_dir = cfg.user_workspace_dir(user["id"]) / "statement_parse" / import_id
        ws_dir.mkdir(parents=True, exist_ok=True)

        if not is_scanned and payload.get("scrubbed_text_path") and Path(payload["scrubbed_text_path"]).is_file():
            input_rel = "statement_scrubbed.txt"
            (ws_dir / input_rel).write_text(
                Path(payload["scrubbed_text_path"]).read_text(encoding="utf-8"), encoding="utf-8"
            )
        else:
            raw_path = Path(imp.get("raw_file_path") or "")
            if not raw_path.is_file():
                raise HTTPException(status_code=400, detail="Original statement file is no longer available on disk.")
            input_rel = f"statement{raw_path.suffix.lower()}"
            (ws_dir / input_rel).write_bytes(raw_path.read_bytes())

        prompt = build_statement_extraction_prompt(
            filename=imp["filename"],
            input_relpath=input_rel,
            is_image_or_scanned=is_scanned,
            existing_accounts=db.list_accounts(user["id"]),
        )
        model = cfg.resolve_auto_model(user["role"], workflow="statement_parse")
        if not db.update_staged_import(user["id"], import_id, {"status": "parsing", "error_message": ""}):
            (ws_dir / input_rel).unlink(missing_ok=True)
            raise HTTPException(status_code=409, detail="This import is already closed.")
        return payload, ws_dir, prompt, model

    payload, ws_dir, prompt, model = await asyncio.to_thread(_prepare_ai_parse)

    final_text = ""
    final_error = ""
    usage: dict[str, Any] = {}
    duration = 0.0
    async for ev in runner.run_turn(
        scope_key=f"parse:{user['id']}",
        turn_id=new_id("p"),
        user_id=user["id"],
        user_role=user["role"],
        workspace_dir=ws_dir,
        prompt=prompt,
        model=model,
    ):
        if ev["type"] == "error":
            final_error = ev["error"]
        elif ev["type"] == "result":
            final_text = ev.get("response") or ""
            final_error = ev.get("error") or ""
            usage = ev.get("usage") or {}
            duration = float(ev.get("duration_seconds") or 0.0)

    def _finalize_ai_parse() -> dict[str, Any]:
        # Clean temporary workspace copy immediately
        for child in ws_dir.glob("*"):
            if child.is_file():
                child.unlink(missing_ok=True)

        db.log_usage(
            user_id=user["id"],
            email=user["email"],
            user_role=user["role"],
            auth_mode=runner.auth_mode_for_role(user["role"]),
            workflow="statement_parse",
            model=model,
            usage=usage,
            duration_seconds=duration,
        )

        if final_error:
            updated = db.update_staged_import(
                user["id"], import_id, {"status": "error", "error_message": final_error}
            )
            return {"import": updated}

        try:
            extracted = extract_statement_json(final_text)
            target_buckets = db.list_target_buckets(user["id"])
            for acct in extracted.get("accounts", []):
                acct["account_mask"] = mask_account_number(acct.get("account_mask", ""))
                if not acct.get("tax_bucket"):
                    atype, tb = infer_account_classification(acct.get("account_name", ""))
                    acct["account_type"] = acct.get("account_type") or atype
                    acct["tax_bucket"] = tb
                for h in acct.get("holdings", []):
                    sugg = suggest_classification(
                        h.get("ticker", ""), h.get("name", ""), bool(h.get("is_cash")), target_buckets
                    )
                    h["suggested_asset_kind"] = sugg["asset_kind"]
                    h["suggested_splits"] = sugg["splits"]
            extracted["parser_mode"] = payload.get("parser_mode", "pdf_scrubbed_text")
            updated = db.update_staged_import(
                user["id"],
                import_id,
                {"status": "ready", "error_message": "", "parsed_payload": extracted},
            )
            return {"import": updated}
        except Exception as exc:
            updated = db.update_staged_import(
                user["id"],
                import_id,
                {"status": "error", "error_message": f"Failed to parse extracted JSON: {exc}"},
            )
            return {"import": updated}

    return await asyncio.to_thread(_finalize_ai_parse)


@router.patch("/api/imports/{import_id}")
def update_staged_import(
    request: Request,
    import_id: str,
    body: StagedImportUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    updated = request.app.state.db.update_staged_import(user["id"], import_id, body.model_dump(exclude_none=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Staged import not found.")
    return {"import": updated}


def _commit_ready_import(
    request: Request,
    import_id: str,
    body: StagedImportCommitRequest,
    user: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]], bool]:
    cfg = request.app.state.settings
    db = request.app.state.db
    runner = request.app.state.runner
    imp = db.get_staged_import(user["id"], import_id)
    if not imp:
        raise HTTPException(status_code=404, detail="Staged import not found.")
    if imp["status"] != "ready":
        raise HTTPException(status_code=409, detail=f"Cannot commit an import in state {imp['status']}.")
    check_usage_limits(cfg, db, user, auth_mode=runner.auth_mode_for_role(user["role"]))
    payload = body.parsed_payload if body.parsed_payload is not None else imp.get("parsed_payload") or {}
    accounts_data = [a for a in (payload.get("accounts") or []) if a.get("include_in_import", True)]
    if not accounts_data:
        raise HTTPException(status_code=400, detail="No included accounts or holdings to commit.")

    delete_raw = imp["delete_raw_on_commit"] if body.delete_raw_on_commit is None else body.delete_raw_on_commit
    existing_accounts = db.list_accounts(user["id"])
    existing_cls = db.list_classifications(user["id"])
    target_buckets = db.list_target_buckets(user["id"])

    created_snapshots: list[dict[str, Any]] = []
    raw_path_to_keep = "" if delete_raw else (imp.get("raw_file_path") or "")

    for acct_in in accounts_data:
        target_acc = None
        req_acc_id = str(acct_in.get("existing_account_id") or "").strip()
        if req_acc_id and req_acc_id != "__new__":
            target_acc = next((a for a in existing_accounts if a["id"] == req_acc_id), None)
        if not target_acc and req_acc_id != "__new__":
            in_mask = mask_account_number(acct_in.get("account_mask") or "")
            in_name = str(acct_in.get("account_name") or "").strip().lower()
            for a in existing_accounts:
                if in_mask and a["account_mask"] and a["account_mask"] == in_mask:
                    target_acc = a
                    break
                if in_name and a["name"].strip().lower() == in_name:
                    target_acc = a
                    break
        if not target_acc:
            in_name = str(acct_in.get("account_name") or "Imported Account").strip()
            in_type, in_tb = infer_account_classification(in_name, str(acct_in.get("account_type") or ""))
            target_acc = db.create_account(
                user["id"],
                name=in_name,
                institution=str(acct_in.get("institution") or "").strip(),
                account_mask=mask_account_number(acct_in.get("account_mask") or ""),
                account_type=str(acct_in.get("account_type") or in_type),
                tax_bucket=str(acct_in.get("tax_bucket") or in_tb),
                is_auto_rebalancing=bool(acct_in.get("is_auto_rebalancing")),
            )
            existing_accounts.append(target_acc)

        holdings_in = acct_in.get("holdings") or []
        snap = db.create_snapshot(
            user["id"],
            account_id=target_acc["id"],
            as_of_date=str(acct_in.get("as_of_date") or today_iso_in_tz(resolve_request_tz(request)))[:10],
            holdings=holdings_in,
            source_type=imp["source_type"],
            source_filename=imp["filename"],
            raw_file_path=raw_path_to_keep,
            reported_total_usd=acct_in.get("reported_total_usd"),
            notes=str(payload.get("reconciliation_notes") or ""),
        )
        created_snapshots.append(snap)

        for h in holdings_in:
            sym_key = normalize_symbol_key(h.get("ticker"), h.get("name", ""))
            splits = h.get("suggested_splits")
            if sym_key not in existing_cls and splits:
                db.upsert_classification(
                    user["id"],
                    symbol_key=sym_key,
                    display_name=str(h.get("name") or sym_key),
                    asset_kind=str(h.get("suggested_asset_kind") or "etf"),
                    splits=splits,
                    source="auto",
                )
                existing_cls[sym_key] = {"symbol_key": sym_key}
            elif sym_key not in existing_cls and target_buckets:
                sugg = suggest_classification(
                    h.get("ticker", ""), h.get("name", ""), bool(h.get("is_cash")), target_buckets
                )
                if sugg["splits"]:
                    db.upsert_classification(
                        user["id"],
                        symbol_key=sym_key,
                        display_name=str(h.get("name") or sym_key),
                        asset_kind=sugg["asset_kind"],
                        splits=sugg["splits"],
                        source="auto",
                    )
                    existing_cls[sym_key] = {"symbol_key": sym_key}

    db.update_staged_import(
        user["id"],
        import_id,
        {
            "status": "committed",
            "parsed_payload": {**payload, "committed_snapshot_ids": [snap["id"] for snap in created_snapshots]},
            "delete_raw_on_commit": delete_raw,
            "raw_file_path": "" if delete_raw else imp.get("raw_file_path", ""),
        },
    )
    return imp, created_snapshots, delete_raw


@router.post("/api/imports/{import_id}/commit")
def commit_staged_import(
    request: Request,
    import_id: str,
    body: StagedImportCommitRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = request.app.state.settings
    db = request.app.state.db
    with db.transaction():
        imp, created_snapshots, delete_raw = _commit_ready_import(request, import_id, body, user)

    stmt_dir = cfg.user_statements_dir(user["id"])
    scrubbed_file = str((imp.get("parsed_payload") or {}).get("scrubbed_text_path") or "")
    if scrubbed_file:
        delete_disk_file_safely(scrubbed_file, stmt_dir)
    raw_purged = False
    if delete_raw and imp.get("raw_file_path"):
        raw_purged = delete_disk_file_safely(imp["raw_file_path"], stmt_dir)

    return {
        "snapshots": created_snapshots,
        "raw_file_purged": raw_purged,
    }


@router.post("/api/imports/{import_id}/discard")
def discard_staged_import(
    request: Request,
    import_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    cfg = request.app.state.settings
    db = request.app.state.db
    runner = request.app.state.runner
    with db.transaction():
        imp = db.get_staged_import(user["id"], import_id)
        if not imp:
            raise HTTPException(status_code=404, detail="Staged import not found.")
        if imp["status"] == "committed":
            raise HTTPException(status_code=409, detail="This import has already been committed.")
        check_usage_limits(cfg, db, user, auth_mode=runner.auth_mode_for_role(user["role"]))
        db.update_staged_import(user["id"], import_id, {"status": "discarded", "raw_file_path": ""})
    stmt_dir = cfg.user_statements_dir(user["id"])
    if imp.get("raw_file_path"):
        delete_disk_file_safely(imp["raw_file_path"], stmt_dir)
    scrubbed_file = str((imp.get("parsed_payload") or {}).get("scrubbed_text_path") or "")
    if scrubbed_file:
        delete_disk_file_safely(scrubbed_file, stmt_dir)
    return {"ok": True}
