"""Accounts, categories, merchant rules, and transfer reconciliation routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.parsers import is_generic_rule_pattern, rule_matches, validate_safe_regex
from app.routes.deps import (
    AppDeps,
    reapply_rules_to_user_transactions,
    reconcile_user_transfers,
)


class AccountCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    institution: str = Field(default="Chase", max_length=80)
    account_mask: str = Field(default="", max_length=24)
    account_type: str = Field(default="checking")
    entity_scope: str = Field(default="personal")
    notes: str = Field(default="", max_length=400)


class AccountUpdateRequest(BaseModel):
    name: str | None = None
    institution: str | None = None
    account_mask: str | None = None
    account_type: str | None = None
    entity_scope: str | None = None
    notes: str | None = Field(default=None, max_length=400)
    archived: bool | None = None


class CategoryCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    entity_scope: str = Field(default="personal")
    color: str = Field(default="#64748b", max_length=24)


class CategoryUpdateRequest(BaseModel):
    name: str | None = None
    entity_scope: str | None = None
    color: str | None = None
    sort_order: int | None = None


class RuleUpsertRequest(BaseModel):
    pattern: str = Field(..., min_length=2, max_length=120)
    match_type: str = Field(default="contains")
    account_scope: str = Field(default="any")
    clean_merchant: str = Field(default="", max_length=120)
    category_id: str | None = None
    category_slug: str = ""
    flow_kind: str = ""
    entity_scope: str = ""
    is_one_off: bool | None = None
    priority: int = Field(default=100, ge=1, le=999)
    apply_to_existing: bool = True


class RulePatchRequest(BaseModel):
    pattern: str | None = Field(default=None, min_length=2, max_length=120)
    match_type: str | None = None
    account_scope: str | None = None
    clean_merchant: str | None = Field(default=None, max_length=120)
    category_id: str | None = None
    category_slug: str | None = None
    flow_kind: str | None = None
    entity_scope: str | None = None
    is_one_off: bool | None = None
    priority: int | None = Field(default=None, ge=1, le=999)
    apply_to_existing: bool = True


class RulePreviewRequest(BaseModel):
    pattern: str = Field(default="", max_length=200)
    match_type: str = Field(default="contains")
    account_scope: str = Field(default="any")
    clean_merchant: str = Field(default="", max_length=120)
    category_id: str | None = None
    category_slug: str = ""
    flow_kind: str = ""
    entity_scope: str = ""
    is_one_off: bool | None = None
    priority: int = Field(default=100, ge=1, le=999)
    apply_to_existing: bool = True


def build_ledger_router(deps: AppDeps) -> APIRouter:
    router = APIRouter()
    db = deps.db
    user_dep = Depends(deps.get_current_user)

    # ── Accounts ──────────────────────────────────────────────────────────────

    @router.get("/api/accounts")
    def list_accounts(
        include_archived: bool = Query(default=False),
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        return {"accounts": db.list_accounts(user["id"], include_archived=include_archived)}

    @router.post("/api/accounts")
    def create_account(body: AccountCreateRequest, user: dict[str, Any] = user_dep) -> dict[str, Any]:
        acc = db.create_account(
            user["id"],
            name=body.name,
            institution=body.institution,
            account_mask=body.account_mask,
            account_type=body.account_type,
            entity_scope=body.entity_scope,
            notes=body.notes,
        )
        return {"account": acc}

    @router.patch("/api/accounts/{account_id}")
    def update_account(
        account_id: str,
        body: AccountUpdateRequest,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        acc = db.update_account(user["id"], account_id, body.model_dump(exclude_none=True))
        if not acc:
            raise HTTPException(status_code=404, detail="Account not found.")
        return {"account": acc}

    @router.delete("/api/accounts/{account_id}")
    def delete_account(account_id: str, user: dict[str, Any] = user_dep) -> dict[str, bool]:
        if not db.delete_account(user["id"], account_id):
            raise HTTPException(status_code=404, detail="Account not found.")
        db.prune_resolved_ai_suggestions(user["id"])
        return {"ok": True}

    # ── Categories ────────────────────────────────────────────────────────────

    @router.get("/api/categories")
    def list_categories(user: dict[str, Any] = user_dep) -> dict[str, Any]:
        return {"categories": db.list_categories(user["id"])}

    @router.post("/api/categories")
    def create_category(body: CategoryCreateRequest, user: dict[str, Any] = user_dep) -> dict[str, Any]:
        cat = db.create_category(
            user["id"],
            name=body.name,
            entity_scope=body.entity_scope,
            color=body.color,
        )
        return {"category": cat}

    @router.patch("/api/categories/{category_id}")
    def update_category(
        category_id: str,
        body: CategoryUpdateRequest,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        cat = db.update_category(user["id"], category_id, body.model_dump(exclude_none=True))
        if not cat:
            raise HTTPException(status_code=404, detail="Category not found.")
        return {"category": cat}

    @router.delete("/api/categories/{category_id}")
    def delete_category(
        category_id: str,
        reassign_to_id: str | None = Query(default=None),
        user: dict[str, Any] = user_dep,
    ) -> dict[str, bool]:
        if not db.delete_category(user["id"], category_id, reassign_to_id=reassign_to_id):
            raise HTTPException(status_code=404, detail="Category not found.")
        return {"ok": True}

    # ── Merchant Rules & Transfers ────────────────────────────────────────────

    @router.get("/api/rules")
    def list_rules(user: dict[str, Any] = user_dep) -> dict[str, Any]:
        return {"rules": db.list_rules(user["id"])}

    @router.post("/api/rules")
    def upsert_rule(body: RuleUpsertRequest, user: dict[str, Any] = user_dep) -> dict[str, Any]:
        if is_generic_rule_pattern(body.pattern):
            raise HTTPException(
                status_code=400,
                detail=f"Pattern '{body.pattern.strip()}' is too generic (e.g. checks or bare payment rails) and would match unrelated transactions.",
            )
        if body.match_type == "regex":
            try:
                validate_safe_regex(body.pattern)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        cat_id = body.category_id
        if not cat_id and body.category_slug:
            cats = {c["slug"]: c["id"] for c in db.list_categories(user["id"])}
            cat_id = cats.get(body.category_slug)
        rule = db.upsert_rule(
            user["id"],
            pattern=body.pattern,
            match_type=body.match_type,
            account_scope=body.account_scope,
            clean_merchant=body.clean_merchant,
            category_id=cat_id,
            flow_kind=body.flow_kind,
            entity_scope=body.entity_scope,
            is_one_off=body.is_one_off,
            priority=body.priority,
            source="user",
        )
        reapplied = reapply_rules_to_user_transactions(db, user["id"]) if body.apply_to_existing else 0
        return {"rule": rule, "reapplied_count": reapplied}

    @router.post("/api/rules/preview")
    def preview_rule(body: RulePreviewRequest, user: dict[str, Any] = user_dep) -> dict[str, Any]:
        """Read-only live dry-run match preview against existing user transactions."""
        pat = (body.pattern or "").strip()
        mtype = body.match_type if body.match_type in {"contains", "exact", "regex"} else "contains"
        ascope = body.account_scope if body.account_scope in {"any", "personal", "llc"} else "any"
        fkind = body.flow_kind if body.flow_kind in {"", "expense", "tax", "transfer", "income", "refund"} else ""
        escope = body.entity_scope if body.entity_scope in {"", "personal", "llc"} else ""

        def _invalid(msg: str) -> dict[str, Any]:
            return {
                "valid": False,
                "error": msg,
                "matched_count": 0,
                "matched_total_usd": 0.0,
                "unlocked_count": 0,
                "will_change_count": 0,
                "locked_count": 0,
                "samples": [],
                "locked_samples": [],
            }

        if len(pat) < 2:
            return _invalid("Enter at least 2 characters to preview matches.")
        if is_generic_rule_pattern(pat):
            return _invalid(
                f"Pattern '{pat}' is too generic (e.g. checks or bare payment rails) and would match unrelated transactions."
            )
        if mtype == "regex":
            try:
                validate_safe_regex(pat)
            except ValueError as exc:
                return _invalid(str(exc))

        uid = user["id"]
        accounts_by_id = {a["id"]: a for a in db.list_accounts(uid, include_archived=True)}
        categories = db.list_categories(uid)
        cat_by_id = {c["id"]: c for c in categories}
        cat_by_slug = {c["slug"]: c for c in categories}

        target_cat_id = body.category_id if (body.category_id and body.category_id in cat_by_id) else None
        if not target_cat_id and body.category_slug:
            found_cat = cat_by_slug.get(body.category_slug)
            target_cat_id = found_cat["id"] if found_cat else None

        candidate_rule = {
            "pattern": pat,
            "match_type": mtype,
            "account_scope": ascope,
            "clean_merchant": (body.clean_merchant or "").strip()[:120],
            "category_id": target_cat_id,
            "flow_kind": fkind,
            "entity_scope": escope,
            "is_one_off": body.is_one_off,
            "priority": int(body.priority),
        }

        txs = db.list_transactions(uid, limit=25000)
        matched_count = 0
        matched_total_usd = 0.0
        unlocked_count = 0
        will_change_count = 0
        locked_count = 0
        samples: list[dict[str, Any]] = []
        locked_samples: list[dict[str, Any]] = []

        for t in txs:
            acct = accounts_by_id.get(t["account_id"])
            if not acct:
                continue
            acct_scope = "llc" if acct.get("entity_scope") == "llc" else "personal"
            acct_type = str(acct.get("account_type") or "checking")
            if not rule_matches(
                candidate_rule,
                raw_description=str(t.get("raw_description") or ""),
                merchant_name=str(t.get("merchant_name") or ""),
                merchant_key=str(t.get("merchant_key") or ""),
                account_scope=acct_scope,
            ):
                continue

            amt = float(t.get("amount_usd") or 0.0)
            matched_count += 1
            matched_total_usd += abs(amt)

            is_split = bool(t.get("is_split") or t.get("splits"))
            is_locked = bool(t.get("manual_lock")) or is_split

            next_scope = escope or acct_scope
            next_flow = fkind or (
                "refund" if (amt > 0 and acct_type == "credit_card") else ("income" if amt > 0 else "expense")
            )
            next_cat_id = None if next_flow in {"transfer", "tax", "income"} else target_cat_id
            next_cat_name = cat_by_id[next_cat_id]["name"] if (next_cat_id and next_cat_id in cat_by_id) else (
                "Uncategorized" if next_flow in {"expense", "refund"} else next_flow.title()
            )
            next_merchant = candidate_rule["clean_merchant"] or str(t.get("merchant_name") or "")
            next_one_off = bool(body.is_one_off) if body.is_one_off is not None else bool(t.get("is_one_off"))

            cur_cat_id = t.get("category_id")
            cur_flow = str(t.get("flow_kind") or "expense")
            cur_scope = str(t.get("entity_scope") or "personal")
            cur_one_off = bool(t.get("is_one_off"))
            cur_merchant = str(t.get("merchant_name") or "")
            cur_cat_name = str(t.get("category_name") or (
                "Uncategorized" if cur_flow in {"expense", "refund"} else cur_flow.title()
            ))

            will_change = (
                not is_locked
                and bool(body.apply_to_existing)
                and (
                    next_cat_id != cur_cat_id
                    or next_flow != cur_flow
                    or next_scope != cur_scope
                    or next_one_off != cur_one_off
                    or next_merchant != cur_merchant
                )
            )

            entry = {
                "id": t["id"],
                "tx_date": t["tx_date"],
                "account_name": t.get("account_name") or acct.get("name") or "",
                "account_scope": acct_scope,
                "raw_description": t.get("raw_description") or "",
                "merchant_name": cur_merchant,
                "amount_usd": round(amt, 2),
                "manual_lock": bool(t.get("manual_lock")),
                "is_split": is_split,
                "categorized_by": str(t.get("categorized_by") or "uncategorized"),
                "will_change": will_change,
                "current": {
                    "category_id": cur_cat_id,
                    "category_name": cur_cat_name,
                    "entity_scope": cur_scope,
                    "flow_kind": cur_flow,
                    "is_one_off": cur_one_off,
                    "merchant_name": cur_merchant,
                },
                "proposed": {
                    "category_id": next_cat_id,
                    "category_name": next_cat_name,
                    "entity_scope": next_scope,
                    "flow_kind": next_flow,
                    "is_one_off": next_one_off,
                    "merchant_name": next_merchant,
                },
            }

            if is_locked:
                locked_count += 1
                if len(locked_samples) < 25:
                    locked_samples.append(entry)
                if len(samples) < 25:
                    samples.append(entry)
            else:
                unlocked_count += 1
                if will_change:
                    will_change_count += 1
                if len(samples) < 25:
                    samples.append(entry)

        return {
            "valid": True,
            "error": "",
            "matched_count": matched_count,
            "matched_total_usd": round(matched_total_usd, 2),
            "unlocked_count": unlocked_count,
            "will_change_count": will_change_count,
            "locked_count": locked_count,
            "samples": samples,
            "locked_samples": locked_samples,
        }

    @router.post("/api/rules/reapply")
    def reapply_rules(user: dict[str, Any] = user_dep) -> dict[str, Any]:
        count = reapply_rules_to_user_transactions(db, user["id"])
        xfer = reconcile_user_transfers(db, user["id"])
        return {"reapplied_count": count, "transfers": xfer}

    @router.post("/api/transfers/reconcile")
    def reconcile_transfers(user: dict[str, Any] = user_dep) -> dict[str, int]:
        reclassified = reapply_rules_to_user_transactions(db, user["id"])
        xfer = reconcile_user_transfers(db, user["id"])
        xfer["reclassified_count"] = reclassified
        return xfer

    @router.patch("/api/rules/{rule_id}")
    def update_rule(
        rule_id: str,
        body: RulePatchRequest,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        existing = db.get_rule(user["id"], rule_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Rule not found.")

        fields_set = body.model_fields_set
        pattern = body.pattern if ("pattern" in fields_set and body.pattern is not None) else str(existing["pattern"])
        match_type = (
            body.match_type
            if ("match_type" in fields_set and body.match_type is not None)
            else str(existing.get("match_type") or "contains")
        )
        account_scope = (
            body.account_scope
            if ("account_scope" in fields_set and body.account_scope is not None)
            else str(existing.get("account_scope") or "any")
        )
        clean_merchant = (
            body.clean_merchant
            if ("clean_merchant" in fields_set and body.clean_merchant is not None)
            else str(existing.get("clean_merchant") or "")
        )
        flow_kind = (
            body.flow_kind
            if ("flow_kind" in fields_set and body.flow_kind is not None)
            else str(existing.get("flow_kind") or "")
        )
        entity_scope = (
            body.entity_scope
            if ("entity_scope" in fields_set and body.entity_scope is not None)
            else str(existing.get("entity_scope") or "")
        )
        is_one_off = (
            body.is_one_off
            if "is_one_off" in fields_set
            else existing.get("is_one_off")
        )
        raw_prio = existing.get("priority")
        priority = (
            int(body.priority)
            if ("priority" in fields_set and body.priority is not None)
            else (int(raw_prio) if raw_prio is not None else 100)
        )

        if is_generic_rule_pattern(pattern):
            raise HTTPException(
                status_code=400,
                detail=f"Pattern '{pattern.strip()}' is too generic (e.g. checks or bare payment rails) and would match unrelated transactions.",
            )
        if match_type == "regex":
            try:
                validate_safe_regex(pattern)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        if "category_id" in fields_set:
            cat_id = body.category_id
        elif "category_slug" in fields_set and body.category_slug:
            cats = {c["slug"]: c["id"] for c in db.list_categories(user["id"])}
            cat_id = cats.get(body.category_slug)
        else:
            cat_id = existing.get("category_id")

        if not cat_id and body.category_slug:
            cats = {c["slug"]: c["id"] for c in db.list_categories(user["id"])}
            cat_id = cats.get(body.category_slug)

        try:
            rule = db.update_rule(
                user["id"],
                rule_id,
                pattern=pattern,
                match_type=match_type,
                account_scope=account_scope,
                clean_merchant=clean_merchant,
                category_id=cat_id,
                flow_kind=flow_kind,
                entity_scope=entity_scope,
                is_one_off=is_one_off,
                priority=priority,
                source="user",
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if not rule:
            raise HTTPException(status_code=404, detail="Rule not found.")
        reapplied = reapply_rules_to_user_transactions(db, user["id"]) if body.apply_to_existing else 0
        return {"rule": rule, "reapplied_count": reapplied}

    @router.delete("/api/rules/{rule_id}")
    def delete_rule(rule_id: str, user: dict[str, Any] = user_dep) -> dict[str, bool]:
        if not db.delete_rule(user["id"], rule_id):
            raise HTTPException(status_code=404, detail="Rule not found.")
        return {"ok": True}

    return router
