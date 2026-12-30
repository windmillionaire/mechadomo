"""CSV imports, sample demo data seeding, and workspace clear routes."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.db import SAMPLE_LIFE_NOTES
from app.parsers import parse_transactions_csv
from app.routes.deps import (
    MAX_UPLOAD_BYTES,
    AppDeps,
    collect_uncategorized_merchant_groups,
    parse_form_or_json_request,
    reconcile_user_transfers,
)
from toolbox_core.tz import resolve_request_tz, today_in_tz


class ClearDataRequest(BaseModel):
    scope: str = Field(default="sample", pattern="^(sample|all)$")


def build_imports_router(deps: AppDeps) -> APIRouter:
    router = APIRouter()
    db = deps.db
    dup_review_manager = deps.duplicate_review_manager
    user_dep = Depends(deps.get_current_user)

    @router.get("/api/imports")
    def list_imports(user: dict[str, Any] = user_dep) -> dict[str, Any]:
        return {"imports": db.list_imports(user["id"])}

    @router.post("/api/imports/csv")
    async def import_csv_files(
        request: Request,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        fields, uploaded = await parse_form_or_json_request(request)
        account_id = (fields.get("account_id") or [""])[0].strip()
        if not account_id:
            raise HTTPException(status_code=422, detail="account_id is required.")
        force_raw = (fields.get("force") or ["false"])[0].strip().lower()
        force = force_raw in {"1", "true", "yes", "on"}
        file_list = uploaded.get("files") or uploaded.get("file") or []
        if not file_list:
            raise HTTPException(status_code=422, detail="At least one CSV file is required.")

        def _process_csv_imports() -> dict[str, Any]:
            account = db.get_account(user["id"], account_id)
            if not account:
                raise HTTPException(status_code=404, detail="Account not found.")
            categories = db.list_categories(user["id"])
            rules = db.list_rules(user["id"])

            results: list[dict[str, Any]] = []
            total_inserted = 0
            total_duplicates = 0
            total_skipped = 0

            inst_low = str(account.get("institution") or "").lower()
            name_low = str(account.get("name") or "").lower()
            acct_type = str(account.get("account_type") or "checking")

            for fname, _mime, raw_bytes in file_list:
                display_name = fname or "CSV"
                if len(raw_bytes) > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail=f"{display_name} exceeds 20 MB limit.")
                try:
                    text = raw_bytes.decode("utf-8-sig")
                except UnicodeDecodeError:
                    text = raw_bytes.decode("latin-1", errors="replace")

                try:
                    parsed = parse_transactions_csv(text, account=account, categories=categories, rules=rules)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=f"{display_name}: {exc}") from exc

                if not force:
                    fmt = parsed["detected_format"]
                    is_schwab_acct = "schwab" in inst_low or "schwab" in name_low
                    is_chase_acct = "chase" in inst_low or "chase" in name_low
                    if fmt == "chase_checking" and (is_schwab_acct or acct_type == "credit_card"):
                        raise HTTPException(
                            status_code=409,
                            detail=f"'{display_name}' looks like a Chase Checking CSV, but Target Account is '{account['name']}'. Switch Target Account to a Chase Checking account first.",
                        )
                    if fmt == "chase_credit_card" and (is_schwab_acct or acct_type != "credit_card"):
                        raise HTTPException(
                            status_code=409,
                            detail=f"'{display_name}' looks like a Chase Credit Card CSV, but Target Account is '{account['name']}'. Switch Target Account to a Credit Card account first.",
                        )
                    if fmt.startswith("schwab_") and (is_chase_acct or acct_type == "credit_card"):
                        raise HTTPException(
                            status_code=409,
                            detail=f"'{display_name}' looks like a Schwab CSV, but Target Account is '{account['name']}'. Switch Target Account to a Schwab account first.",
                        )

                imp = db.create_import_and_insert_transactions(
                    user["id"],
                    account_id=account["id"],
                    filename=fname or "import.csv",
                    detected_format=parsed["detected_format"],
                    rows_total=parsed["rows_total"],
                    rows_skipped=parsed["rows_skipped"],
                    parsed_rows=parsed["parsed_rows"],
                )
                results.append(imp)
                total_inserted += int(imp["rows_inserted"])
                total_duplicates += int(imp["rows_duplicate"])
                total_skipped += int(imp["rows_skipped"])

            xfer = reconcile_user_transfers(db, user["id"])
            if total_inserted > 0 and dup_review_manager.enabled:
                dup_review_manager.schedule_screen(user)
            unknown_groups = collect_uncategorized_merchant_groups(db, user["id"])
            return {
                "imports": results,
                "summary": {
                    "files_processed": len(results),
                    "rows_inserted": total_inserted,
                    "rows_duplicate": total_duplicates,
                    "rows_skipped": total_skipped,
                    "matched_transfer_pairs": xfer["pairs_newly_matched"],
                    "matched_transfer_txs": xfer["transactions_updated"],
                    "uncategorized_merchant_groups": len(unknown_groups),
                },
            }

        return await asyncio.to_thread(_process_csv_imports)

    @router.delete("/api/imports/{import_id}")
    def delete_import(import_id: str, user: dict[str, Any] = user_dep) -> dict[str, int]:
        res = db.delete_import(user["id"], import_id)
        if res["deleted_imports"] == 0:
            raise HTTPException(status_code=404, detail="Import batch not found.")
        db.prune_resolved_ai_suggestions(user["id"])
        return res

    @router.post("/api/demo/seed")
    def seed_demo_data(request: Request, user: dict[str, Any] = user_dep) -> dict[str, Any]:
        uid = user["id"]
        if db.list_accounts(uid):
            raise HTTPException(status_code=400, detail="Accounts already exist. Clear data first before loading demo.")

        acc_p_chk = db.create_account(uid, name="Chase Personal Checking", institution="Chase", account_mask="****4120", account_type="checking", entity_scope="personal", is_sample=True)
        acc_p_cc = db.create_account(uid, name="Chase Sapphire Reserve", institution="Chase", account_mask="****8891", account_type="credit_card", entity_scope="personal", is_sample=True)
        acc_llc = db.create_account(uid, name="Hobby LLC Business Checking", institution="Chase", account_mask="****7734", account_type="checking", entity_scope="llc", is_sample=True)
        acc_schwab = db.create_account(uid, name="Schwab Investor Checking", institution="Schwab", account_mask="****3055", account_type="checking", entity_scope="personal", is_sample=True)

        categories = db.list_categories(uid)
        rules = db.list_rules(uid)

        today = today_in_tz(resolve_request_tz(request))
        p_chk_lines = ["Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #"]
        p_cc_lines = ["Transaction Date,Post Date,Description,Category,Type,Amount,Memo"]
        llc_lines = ["Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #"]
        schwab_lines = ["Date,Status,Type,CheckNumber,Description,Withdrawal,Deposit,RunningBalance"]

        for m_offset in range(6):
            ref = today.replace(day=15) - timedelta(days=30 * m_offset)
            ym = ref.strftime("%Y-%m")
            d05 = f"{ym}-05"
            d10 = f"{ym}-10"
            d14 = f"{ym}-14"
            d18 = f"{ym}-18"
            d22 = f"{ym}-22"

            schwab_lines.append(f"{d05},Posted,TRANSFER,,Funds Transfer from Brokerage ...465,,$12000.00,$30500.00")
            schwab_lines.append(f"{d05},Posted,ACH,,Electronic Withdrawal,$12000.00,,$18500.00")
            p_chk_lines.append(f"CREDIT,{d05},CHARLES SCHWAB MONEYLINK TRANSFER,12000.00,ACH_CREDIT,24500.00,")
            p_chk_lines.append(f"DEBIT,{d10},ONLINE TRANSFER TO BUSINESS LLC CHK 7734,-4200.00,ACCT_XFER,20300.00,")
            llc_lines.append(f"CREDIT,{d10},ONLINE TRANSFER FROM PERSONAL CHK 4120,4200.00,ACCT_XFER,16200.00,")
            p_chk_lines.append(f"DEBIT,{d05},CHASE HOME LENDING MORTGAGE,-3450.00,ACH_DEBIT,21050.00,")
            p_chk_lines.append(f"DEBIT,{d14},DUKE ENERGY ELECTRIC CO,-215.40,ACH_DEBIT,20084.60,")
            p_chk_lines.append(f"DEBIT,{d22},PAYMENT TO CHASE CARD ENDING IN 8891,-3120.00,ACH_DEBIT,16964.60,")
            p_cc_lines.append(f"{d22},{d22},AUTOMATIC PAYMENT - THANK,,Payment,3120.00,")

            p_cc_lines.append(f"{d05},{d05},WHOLE FOODS MARKET 10244,Groceries,Sale,-685.30,")
            p_cc_lines.append(f"{d10},{d10},TRADER JOES #118,Groceries,Sale,-242.15,")
            p_cc_lines.append(f"{d14},{d14},SWEETGREEN & LOCAL BISTRO,Food & Drink,Sale,-465.80,")
            p_cc_lines.append(f"{d18},{d18},AMZN MKTP US*2K9P11,Shopping,Sale,-389.45,")
            p_cc_lines.append(f"{d18},{d18},DELTA AIR LINES,Travel,Sale,-620.00,")
            p_cc_lines.append(f"{d22},{d22},NETFLIX.COM,Entertainment,Sale,-22.99,")
            p_cc_lines.append(f"{d22},{d22},SHELL OIL 57442,Gas,Sale,-118.40,")

            llc_lines.append(f"DEBIT,{d05},ORIG CO NAME:AMAZON WEB SERVICES,-1480.00,ACH_DEBIT,14720.00,")
            llc_lines.append(f"DEBIT,{d10},ORIG CO NAME:ANTHROPIC API,-620.00,ACH_DEBIT,14100.00,")
            llc_lines.append(f"DEBIT,{d14},ORIG CO NAME:NORTHSTAR LABS CONSULTING,-1650.00,ACH_DEBIT,12450.00,")
            llc_lines.append(f"DEBIT,{d18},ORIG CO NAME:MCMASTER-CARR SUPPLY,-395.00,ACH_DEBIT,12055.00,")

        recent = (today - timedelta(days=20)).isoformat()
        p_chk_lines.append(f"DEBIT,{recent},IRS USATAXPYMT ESTIMATED TAX,-11500.00,ACH_DEBIT,9500.00,")
        p_chk_lines.append(f"CHECK,{recent},CHECK #1042,-850.00,CHECK_PAID,8650.00,1042")
        p_chk_lines.append(f"DEBIT,{recent},ZELLE PAYMENT TO ALEX RIVERA,-420.00,QUICKPAY_DEBIT,8230.00,")
        p_cc_lines.append(f"{recent},{recent},APEX ROOFING & SOLAR REPAIR,Home,Sale,-8400.00,")

        for acc, fname, lines in (
            (acc_p_chk, "sample_chase_personal_checking.csv", p_chk_lines),
            (acc_p_cc, "sample_chase_credit_card.csv", p_cc_lines),
            (acc_llc, "sample_chase_llc_checking.csv", llc_lines),
            (acc_schwab, "sample_schwab_checking.csv", schwab_lines),
        ):
            parsed = parse_transactions_csv("\n".join(lines), account=acc, categories=categories, rules=rules)
            db.create_import_and_insert_transactions(
                uid,
                account_id=acc["id"],
                filename=fname,
                detected_format=parsed["detected_format"],
                rows_total=parsed["rows_total"],
                rows_skipped=parsed["rows_skipped"],
                parsed_rows=parsed["parsed_rows"],
                is_sample=True,
            )
        reconcile_user_transfers(db, uid)

        for t in db.list_transactions(uid, search="APEX ROOFING", limit=5):
            db.update_transaction(uid, t["id"], {"is_one_off": True, "memo": "One-time roof repair"}, mark_manual=True)

        if not db.get_settings(uid).get("life_notes"):
            db.update_settings(uid, {"life_notes": SAMPLE_LIFE_NOTES})
        return {"ok": True}

    @router.post("/api/data/clear")
    def clear_data(body: ClearDataRequest, user: dict[str, Any] = user_dep) -> dict[str, Any]:
        deleted = db.clear_user_spending_data(user["id"], only_sample=(body.scope == "sample"))
        return {"ok": True, "deleted": deleted}

    return router
