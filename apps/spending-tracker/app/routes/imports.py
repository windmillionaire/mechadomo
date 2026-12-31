"""CSV imports, sample demo data seeding, and workspace clear routes."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.db.sample_data import seed_demo_spending
from app.parsers import parse_transactions_csv
from app.routes.deps import (
    MAX_UPLOAD_BYTES,
    AppDeps,
    collect_uncategorized_merchant_groups,
    parse_form_or_json_request,
    reconcile_user_transfers,
    request_tz,
)
from toolbox_core.tz import today_in_tz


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

        seed_demo_spending(db, uid, today=today_in_tz(request_tz(request, user)))
        return {"ok": True}

    @router.post("/api/data/clear")
    def clear_data(body: ClearDataRequest, user: dict[str, Any] = user_dep) -> dict[str, Any]:
        deleted = db.clear_user_spending_data(user["id"], only_sample=(body.scope == "sample"))
        return {"ok": True, "deleted": deleted}

    return router
