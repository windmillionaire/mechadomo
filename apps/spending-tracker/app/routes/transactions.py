"""Transactions ledger CRUD, receipt extraction, exports, and Quick Triage routes."""

from __future__ import annotations

import asyncio
import csv
import io
import json
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.analytics import compute_overview, expand_split_transactions
from app.duplicate_reviewer import DuplicateReviewError
from app.extractor import HELIUM_MODEL, MAX_EXTRACT_BYTES, ExtractionError
from app.parsers import is_generic_rule_pattern, normalize_merchant
from app.routes.deps import (
    AppDeps,
    check_spending_usage_budget,
    parse_form_or_json_request,
    reapply_rules_to_user_transactions,
    reconcile_user_transfers,
    request_tz,
)
from toolbox_core.csv_safe import sanitize_csv_row
from toolbox_core.tz import today_in_tz, today_iso_in_tz


class TransactionCreateRequest(BaseModel):
    client_id: str = Field(default="", max_length=128)
    account_id: str = Field(..., min_length=1)
    tx_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    merchant_name: str = Field(..., min_length=1, max_length=140)
    amount_usd: float
    flow_kind: str = Field(default="expense")
    entity_scope: str = Field(default="")
    category_id: str | None = None
    is_one_off: bool = False
    memo: str = Field(default="", max_length=400)
    raw_description: str = Field(default="", max_length=300)


class TransactionUpdateRequest(BaseModel):
    category_id: str | None = None
    merchant_name: str | None = None
    flow_kind: str | None = None
    transfer_subtype: str | None = None
    entity_scope: str | None = None
    is_one_off: bool | None = None
    triage_reviewed: bool | None = None
    manual_lock: bool | None = None
    memo: str | None = None
    save_as_rule: bool = False
    rule_pattern: str = ""


class TransactionSplitItem(BaseModel):
    category_id: str | None = None
    entity_scope: str = Field(default="")
    flow_kind: str = Field(default="")
    is_one_off: bool = False
    amount_usd: float
    memo: str = Field(default="", max_length=400)


class TransactionSplitsPutRequest(BaseModel):
    splits: list[TransactionSplitItem] = Field(..., min_length=2, max_length=25)


class TransactionBulkUpdateRequest(BaseModel):
    tx_ids: list[str] = Field(..., min_length=1)
    category_id: str | None = None
    flow_kind: str | None = None
    entity_scope: str | None = None
    is_one_off: bool | None = None
    triage_reviewed: bool | None = None
    memo: str | None = None


class TriageDismissRequest(BaseModel):
    tx_ids: list[str] = Field(default_factory=list)
    pair_key: str = ""
    kind: str = ""


def build_transactions_router(deps: AppDeps) -> APIRouter:
    router = APIRouter()
    cfg = deps.settings
    db = deps.db
    receipt_extractor = deps.extractor
    dup_review_manager = deps.duplicate_review_manager
    user_dep = Depends(deps.get_current_user)

    @router.get("/api/transactions")
    def list_transactions(
        scope: str = Query(default="combined", pattern="^(combined|personal|llc)$"),
        account_id: str = Query(default=""),
        category_id: str = Query(default=""),
        flow_kind: str = Query(default=""),
        date_from: str = Query(default=""),
        date_to: str = Query(default=""),
        search: str = Query(default=""),
        merchant_key: str = Query(default=""),
        only_uncategorized: bool = Query(default=False),
        only_one_off: bool = Query(default=False),
        min_amount: float | None = Query(default=None, ge=0.0),
        max_amount: float | None = Query(default=None, ge=0.0),
        sort_by: str = Query(default="date", pattern="^(date|amount|merchant|account|category|flow)$"),
        sort_dir: str = Query(default="desc", pattern="^(asc|desc)$"),
        limit: int = Query(default=300, ge=1, le=2000),
        offset: int = Query(default=0, ge=0),
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        rows = db.list_transactions(
            user["id"],
            scope=scope,
            account_id=account_id,
            category_id=category_id,
            flow_kind=flow_kind,
            date_from=date_from,
            date_to=date_to,
            search=search,
            merchant_key=merchant_key,
            only_uncategorized=only_uncategorized,
            only_one_off=only_one_off,
            min_amount=min_amount,
            max_amount=max_amount,
            sort_by=sort_by,
            sort_dir=sort_dir,
            limit=limit,
            offset=offset,
        )
        summary = db.summarize_transactions(
            user["id"],
            scope=scope,
            account_id=account_id,
            category_id=category_id,
            flow_kind=flow_kind,
            date_from=date_from,
            date_to=date_to,
            search=search,
            merchant_key=merchant_key,
            only_uncategorized=only_uncategorized,
            only_one_off=only_one_off,
            min_amount=min_amount,
            max_amount=max_amount,
        )
        return {
            "transactions": rows,
            "count": len(rows),
            "total_count": summary["total_count"],
            "summary": summary,
        }

    @router.post("/api/transactions")
    def create_transaction(
        body: TransactionCreateRequest,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        account = db.get_account(user["id"], body.account_id)
        if not account:
            raise HTTPException(status_code=404, detail="Account not found.")
        fkind = body.flow_kind if body.flow_kind in {"expense", "tax", "transfer", "income", "refund"} else "expense"
        escope = (
            body.entity_scope
            if body.entity_scope in {"personal", "llc"}
            else (account.get("entity_scope") or "personal")
        )
        raw_desc = (body.raw_description or body.merchant_name).strip()
        _, norm_key = normalize_merchant(raw_desc)
        mkey = norm_key or body.merchant_name.strip().upper()
        tx = db.create_manual_transaction(
            user["id"],
            client_id=body.client_id,
            account_id=account["id"],
            tx_date=body.tx_date,
            merchant_name=body.merchant_name,
            merchant_key=mkey,
            amount_usd=body.amount_usd,
            flow_kind=fkind,
            entity_scope=escope,
            category_id=body.category_id,
            is_one_off=body.is_one_off,
            memo=body.memo,
            raw_description=raw_desc,
        )
        if fkind == "transfer":
            reconcile_user_transfers(db, user["id"])
            tx = db.get_transaction(user["id"], tx["id"]) or tx
        if dup_review_manager.enabled:
            dup_review_manager.schedule_screen(user)
        return {"transaction": tx}

    @router.post("/api/transactions/extract-receipt")
    async def extract_receipt_transaction(
        request: Request,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        await asyncio.to_thread(check_spending_usage_budget, db, cfg, user, auth_mode="api_key")

        fields, uploaded = await parse_form_or_json_request(
            request,
            max_file_bytes=MAX_EXTRACT_BYTES,
            max_files=4,
        )
        text = (fields.get("text") or [""])[0]
        scope = (fields.get("scope") or [""])[0]
        clean_text = (text or "").strip()[:16000]
        raw_bytes: bytes | None = None
        mime_type = ""
        filename = ""
        file_entries = uploaded.get("file") or []
        if file_entries:
            filename, mime_type, raw_bytes = file_entries[0]
            if len(raw_bytes) > MAX_EXTRACT_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="Receipt file is too large for instant extraction (12 MiB max).",
                )
            if not raw_bytes:
                if not clean_text:
                    raise HTTPException(status_code=400, detail="Uploaded receipt file is empty.")
                raw_bytes = None

        if raw_bytes is None and not clean_text:
            raise HTTPException(
                status_code=400,
                detail="Provide receipt text or upload an image/PDF to extract.",
            )

        def _load_extract_context() -> tuple[list[dict[str, Any]], dict[str, Any]]:
            return db.list_categories(user["id"]), db.get_settings(user["id"])

        categories, user_settings = await asyncio.to_thread(_load_extract_context)
        llc_lbl = (user_settings.get("llc_label") or "LLC").strip() or "LLC"
        default_scope = scope if scope in {"personal", "llc"} else "personal"

        today_local = today_iso_in_tz(request_tz(request, user))
        try:
            result = await asyncio.to_thread(
                receipt_extractor.extract,
                raw_bytes=raw_bytes,
                mime_type=mime_type,
                filename=filename,
                text=clean_text,
                categories=categories,
                llc_label=llc_lbl,
                default_scope=default_scope,
                today_iso=today_local,
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=getattr(exc, "status_code", 400), detail=str(exc)) from exc

        usage = result.get("usage") or {}
        if usage.get("input_tokens") or usage.get("output_tokens"):
            await asyncio.to_thread(
                db.record_usage,
                user_id=user["id"],
                email=user["email"],
                user_role=user["role"],
                auth_mode="api_key",
                workflow="receipt_extract",
                model=str(result.get("model") or HELIUM_MODEL),
                input_tokens=int(usage.get("input_tokens") or 0),
                output_tokens=int(usage.get("output_tokens") or 0),
                cached_tokens=0,
                duration_seconds=0.0,
            )

        return {
            "extracted": result.get("extracted") or {},
            "model": str(result.get("model") or HELIUM_MODEL),
        }

    @router.patch("/api/transactions/{tx_id}")
    def update_transaction(
        tx_id: str,
        body: TransactionUpdateRequest,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        patch = body.model_dump(exclude_unset=True)
        save_as_rule = bool(patch.pop("save_as_rule", False))
        rule_pattern = str(patch.pop("rule_pattern", "") or "").strip()

        tx = db.update_transaction(user["id"], tx_id, patch, mark_manual=True)
        if not tx:
            raise HTTPException(status_code=404, detail="Transaction not found.")

        created_rule = None
        reapplied = 0
        if save_as_rule:
            pat = rule_pattern or tx.get("merchant_key") or tx.get("merchant_name") or ""
            if is_generic_rule_pattern(pat):
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot save a generic rule for '{pat}' — edit this transaction individually instead.",
                )
            if len(pat) >= 2:
                created_rule = db.upsert_rule(
                    user["id"],
                    pattern=pat,
                    match_type="contains",
                    account_scope=tx.get("entity_scope") or "any",
                    clean_merchant=tx.get("merchant_name") or "",
                    category_id=tx.get("category_id"),
                    flow_kind=tx.get("flow_kind") or "expense",
                    entity_scope=tx.get("entity_scope") or "",
                    is_one_off=tx.get("is_one_off") if "is_one_off" in patch else None,
                    source="user",
                )
                reapplied = reapply_rules_to_user_transactions(db, user["id"])
        db.prune_resolved_ai_suggestions(user["id"])
        return {"transaction": tx, "rule": created_rule, "reapplied_count": reapplied}

    @router.get("/api/transactions/{tx_id}/splits")
    def get_transaction_splits(tx_id: str, user: dict[str, Any] = user_dep) -> dict[str, Any]:
        tx = db.get_transaction(user["id"], tx_id)
        if not tx:
            raise HTTPException(status_code=404, detail="Transaction not found.")
        return {"transaction": tx, "splits": tx.get("splits") or []}

    @router.put("/api/transactions/{tx_id}/splits")
    def put_transaction_splits(
        tx_id: str,
        body: TransactionSplitsPutRequest,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        try:
            tx = db.replace_transaction_splits(
                user["id"],
                tx_id,
                [item.model_dump() for item in body.splits],
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not tx:
            raise HTTPException(status_code=404, detail="Transaction not found.")
        db.prune_resolved_ai_suggestions(user["id"])
        return {"transaction": tx, "splits": tx.get("splits") or []}

    @router.delete("/api/transactions/{tx_id}/splits")
    def delete_transaction_splits(tx_id: str, user: dict[str, Any] = user_dep) -> dict[str, Any]:
        tx, deleted_count = db.delete_transaction_splits(user["id"], tx_id)
        if not tx:
            raise HTTPException(status_code=404, detail="Transaction not found.")
        return {"transaction": tx, "deleted_count": deleted_count}

    @router.post("/api/transactions/bulk-update")
    def bulk_update_transactions(
        body: TransactionBulkUpdateRequest,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, int]:
        patch = body.model_dump(exclude={"tx_ids"}, exclude_unset=True)
        unique_ids = list(dict.fromkeys(str(tid).strip() for tid in body.tx_ids if str(tid).strip()))
        split_ids = db.get_split_transaction_ids(user["id"], unique_ids)
        eligible_ids = [tid for tid in unique_ids if tid not in split_ids]
        updated = (
            db.bulk_update_transactions(user["id"], eligible_ids, patch, mark_manual=True)
            if eligible_ids
            else 0
        )
        db.prune_resolved_ai_suggestions(user["id"])
        return {"updated_count": updated, "skipped_split_count": len(split_ids)}

    @router.get("/api/export")
    def export_data(
        request: Request,
        format: str = Query(default="json", pattern="^(json|csv|tax_csv)$"),
        scope: str = Query(default="combined", pattern="^(combined|personal|llc)$"),
        timeframe: str = Query(default="all", pattern="^(12m|ytd|full_year|month|all|custom)$"),
        year: int | None = Query(default=None),
        month: str = Query(default=""),
        account_id: str = Query(default=""),
        category_id: str = Query(default=""),
        flow_kind: str = Query(default=""),
        date_from: str = Query(default=""),
        date_to: str = Query(default=""),
        search: str = Query(default=""),
        only_uncategorized: bool = Query(default=False),
        only_one_off: bool = Query(default=False),
        min_amount: float | None = Query(default=None, ge=0.0),
        max_amount: float | None = Query(default=None, ge=0.0),
        user: dict[str, Any] = user_dep,
    ) -> Response:
        now_utc = datetime.now(UTC)
        ref_today = today_in_tz(request_tz(request, user))
        today_str = ref_today.isoformat()
        base_headers = {
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        }

        if format == "json":
            payload = {
                "schema_version": 1,
                "app": "spending",
                "exported_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "user": {"id": user["id"], "email": user["email"]},
                "data": {
                    "settings": db.get_settings(user["id"]),
                    "accounts": db.list_accounts(user["id"], include_archived=True),
                    "categories": db.list_categories(user["id"]),
                    "rules": db.list_rules(user["id"]),
                    "transactions": db.list_transactions(user["id"], limit=25000),
                },
            }
            return Response(
                content=json.dumps(payload, indent=2),
                media_type="application/json; charset=utf-8",
                headers={
                    **base_headers,
                    "Content-Disposition": f'attachment; filename="spending-export-{today_str}.json"',
                },
            )

        if format == "csv":
            rows = db.list_transactions(
                user["id"],
                scope=scope,
                account_id=account_id,
                category_id=category_id,
                flow_kind=flow_kind,
                date_from=date_from,
                date_to=date_to,
                search=search,
                only_uncategorized=only_uncategorized,
                only_one_off=only_one_off,
                min_amount=min_amount,
                max_amount=max_amount,
                limit=25000,
            )
            expanded_rows = expand_split_transactions(rows)
            q_low = search.strip().lower()
            filtered_export: list[dict[str, Any]] = []
            for t in expanded_rows:
                if scope in {"personal", "llc"} and t.get("entity_scope") != scope:
                    continue
                if category_id == "__uncategorized__":
                    if t.get("category_id") is not None or t.get("flow_kind") not in {"expense", "refund"}:
                        continue
                elif category_id and t.get("category_id") != category_id:
                    continue
                if flow_kind and t.get("flow_kind") != flow_kind:
                    continue
                if only_uncategorized and (t.get("category_id") is not None or t.get("flow_kind") not in {"expense", "refund"}):
                    continue
                if only_one_off and not t.get("is_one_off"):
                    continue
                if q_low and t.get("is_split_child"):
                    hay = f"{t.get('merchant_name') or ''} {t.get('raw_description') or ''} {t.get('memo') or ''} {t.get('category_name') or ''}".lower()
                    if q_low not in hay:
                        continue
                filtered_export.append(t)

            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(
                [
                    "Date",
                    "Merchant",
                    "Account",
                    "Scope",
                    "Flow",
                    "Category",
                    "One-Off",
                    "Amount USD",
                    "Memo",
                    "Raw Description",
                ]
            )
            for t in filtered_export:
                writer.writerow(
                    sanitize_csv_row(
                        [
                            t["tx_date"],
                            t.get("merchant_name") or "",
                            t.get("account_name") or "",
                            t.get("entity_scope") or "personal",
                            t.get("flow_kind") or "expense",
                            t.get("category_name") or "",
                            "Yes" if t.get("is_one_off") else "No",
                            f"{float(t.get('amount_usd') or 0.0):.2f}",
                            t.get("memo") or "",
                            t.get("raw_description") or "",
                        ]
                    )
                )
            return Response(
                content=buf.getvalue(),
                media_type="text/csv; charset=utf-8",
                headers={
                    **base_headers,
                    "Content-Disposition": f'attachment; filename="spending-transactions-{today_str}.csv"',
                },
            )

        all_txs = db.list_transactions(user["id"], limit=25000)
        accounts = db.list_accounts(user["id"], include_archived=True)
        categories = db.list_categories(user["id"])
        user_settings = db.get_settings(user["id"])
        effective_tf = "full_year" if (year is not None and timeframe == "all") else timeframe
        ov = compute_overview(
            all_transactions=all_txs,
            accounts=accounts,
            categories=categories,
            user_settings=user_settings,
            scope="combined",
            timeframe=effective_tf,
            year=year,
            month=month,
            date_from=date_from,
            date_to=date_to,
            today=ref_today,
        )
        llc_lbl = (user_settings.get("llc_label") or "LLC").strip() or "LLC"
        win_from = ov.get("date_from") or ""
        win_to = ov.get("date_to") or ""
        expanded_all = expand_split_transactions(all_txs)
        in_win = [
            t
            for t in expanded_all
            if (not win_from or t["tx_date"] >= win_from) and (not win_to or t["tx_date"] <= win_to)
        ]
        tax_rows = [t for t in in_win if t.get("flow_kind") == "tax"]
        llc_cats = [c for c in (ov.get("categories") or []) if c.get("entity_scope") == "llc" and c.get("total_usd", 0) > 0]
        k = ov.get("kpis") or {}

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["Section", "Date", "Scope", "Category / Item", "Account", "Amount USD", "Notes"])
        writer.writerow(sanitize_csv_row(["SUMMARY", f"{win_from}..{win_to}", "combined", "Taxes Paid (Gross)", "", f"{float(k.get('taxes_paid_gross_usd') or 0.0):.2f}", ov.get("timeframe_label") or ""]))
        writer.writerow(sanitize_csv_row(["SUMMARY", f"{win_from}..{win_to}", "combined", "Tax Refunds", "", f"{float(k.get('tax_refunds_usd') or 0.0):.2f}", ""]))
        writer.writerow(sanitize_csv_row(["SUMMARY", f"{win_from}..{win_to}", "combined", "Taxes Paid (Net)", "", f"{float(k.get('taxes_usd') or 0.0):.2f}", ""]))
        for c in llc_cats:
            writer.writerow(
                sanitize_csv_row(
                    [
                        f"{llc_lbl.upper()}_CATEGORY",
                        f"{win_from}..{win_to}",
                        "llc",
                        c["name"],
                        "",
                        f"{float(c['total_usd']):.2f}",
                        f"Baseline ${float(c.get('baseline_usd') or 0.0):.2f}, One-offs ${float(c.get('one_off_usd') or 0.0):.2f}, {c.get('tx_count', 0)} txs",
                    ]
                )
            )
        for t in sorted(tax_rows, key=lambda x: x["tx_date"]):
            writer.writerow(
                sanitize_csv_row(
                    [
                        "TAX_TX",
                        t["tx_date"],
                        t.get("entity_scope") or "personal",
                        t.get("merchant_name") or t.get("raw_description") or "",
                        t.get("account_name") or "",
                        f"{float(t.get('amount_usd') or 0.0):.2f}",
                        t.get("memo") or "",
                    ]
                )
            )
        tax_filename_suffix = str(year) if (effective_tf in {"full_year", "ytd"} and year is not None) else today_str
        return Response(
            content=buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={
                **base_headers,
                "Content-Disposition": f'attachment; filename="spending-tax-summary-{tax_filename_suffix}.csv"',
            },
        )

    @router.delete("/api/transactions/{tx_id}")
    def delete_transaction(tx_id: str, user: dict[str, Any] = user_dep) -> dict[str, bool]:
        if not db.delete_transaction(user["id"], tx_id):
            raise HTTPException(status_code=404, detail="Transaction not found.")
        return {"ok": True}

    @router.post("/api/triage/dismiss")
    def dismiss_triage(body: TriageDismissRequest, user: dict[str, Any] = user_dep) -> dict[str, int]:
        count = db.dismiss_triage_items(
            user["id"],
            body.tx_ids or None,
            pair_key=body.pair_key,
            kind=body.kind,
        )
        return {"dismissed_count": count}

    @router.post("/api/triage/screen-duplicates")
    def screen_duplicates(user: dict[str, Any] = user_dep) -> dict[str, int]:
        check_spending_usage_budget(db, cfg, user, auth_mode="api_key")
        try:
            return dup_review_manager.screen_user_now(user)
        except DuplicateReviewError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    return router
