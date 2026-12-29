"""Accounts, categories, merchant rules, and transfer reconciliation routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.parsers import is_generic_rule_pattern, validate_safe_regex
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
    notes: str | None = None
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
    priority: int = 100
    apply_to_existing: bool = True


def build_ledger_router(deps: AppDeps) -> APIRouter:
    router = APIRouter()
    db = deps.db
    user_dep = Depends(deps.get_current_user)

    # ── Accounts ──────────────────────────────────────────────────────────────

    @router.get("/api/accounts")
    def list_accounts(user: dict[str, Any] = user_dep) -> dict[str, Any]:
        return {"accounts": db.list_accounts(user["id"])}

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
        body: RuleUpsertRequest,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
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
        try:
            rule = db.update_rule(
                user["id"],
                rule_id,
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
