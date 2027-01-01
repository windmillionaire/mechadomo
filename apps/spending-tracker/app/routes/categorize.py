"""Parallel AI merchant categorizer swarm & persistent suggestions routes."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.db import new_id
from app.parsers import is_generic_rule_pattern
from app.routes.deps import (
    AppDeps,
    check_spending_usage_budget,
    collect_uncategorized_merchant_groups,
    sse_event,
)


class CategorizeApplyItem(BaseModel):
    merchant_key: str
    clean_name: str = ""
    flow_kind: str = "expense"
    category_slug: str = ""
    entity_scope: str = "personal"
    rule_pattern: str = ""
    save_rule: bool = True


class CategorizeApplyRequest(BaseModel):
    items: list[CategorizeApplyItem]


def build_categorize_router(deps: AppDeps) -> APIRouter:
    router = APIRouter()
    cfg = deps.settings
    db = deps.db
    runner = deps.runner
    user_dep = Depends(deps.get_current_user)

    @router.get("/api/categorize/unknowns")
    def preview_unknowns(user: dict[str, Any] = user_dep) -> dict[str, Any]:
        groups = collect_uncategorized_merchant_groups(db, user["id"])
        chunk_size = cfg.categorize_chunk_size
        total_chunks = (len(groups) + chunk_size - 1) // chunk_size if groups else 0
        return {
            "merchant_groups": groups,
            "total_groups": len(groups),
            "total_transactions": sum(int(g["tx_count"]) for g in groups),
            "planned_chunks": total_chunks,
            "max_workers": min(cfg.categorize_max_workers, max(1, total_chunks)),
            "model": cfg.categorize_model,
        }

    @router.delete("/api/categorize/suggestions/{suggestion_id}")
    def delete_categorize_suggestion(
        suggestion_id: str,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, bool]:
        if not db.delete_ai_suggestion(user["id"], suggestion_id):
            raise HTTPException(status_code=404, detail="Suggestion not found.")
        return {"ok": True}

    @router.post("/api/categorize/suggestions/clear")
    def clear_categorize_suggestions(user: dict[str, Any] = user_dep) -> dict[str, int]:
        return {"cleared": db.clear_ai_suggestions(user["id"])}

    @router.post("/api/categorize/cancel")
    async def cancel_categorize_swarm(user: dict[str, Any] = user_dep) -> dict[str, int]:
        killed = await runner.cancel_swarm(user["id"])
        return {"cancelled_workers": killed}

    @router.post("/api/categorize/swarm")
    async def run_categorize_swarm_stream(user: dict[str, Any] = user_dep) -> StreamingResponse:
        def _prepare_swarm() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            check_spending_usage_budget(db, cfg, user, auth_mode=runner.auth_mode_for_role(user["role"]))
            return (
                collect_uncategorized_merchant_groups(db, user["id"]),
                db.list_categories(user["id"]),
            )

        groups, categories = await asyncio.to_thread(_prepare_swarm)
        cat_by_slug = {c["slug"]: c for c in categories}
        group_by_key = {(g["merchant_key"], g["entity_scope"]): g for g in groups}
        groups_by_mkey: dict[str, list[dict[str, Any]]] = {}
        for g in groups:
            groups_by_mkey.setdefault(g["merchant_key"], []).append(g)
        job_id = new_id("catjob")

        def _persist_swarm_done(
            ev: dict[str, Any],
            enriched: list[dict[str, Any]],
        ) -> list[dict[str, Any]]:
            usage = ev.get("usage") or {}
            if usage.get("input_tokens") or usage.get("output_tokens"):
                db.record_usage(
                    user_id=user["id"],
                    email=user["email"],
                    user_role=user["role"],
                    auth_mode=ev.get("auth_mode") or "subscription",
                    workflow="categorize_swarm",
                    model=ev.get("model") or cfg.categorize_model,
                    input_tokens=int(usage.get("input_tokens") or 0),
                    output_tokens=int(usage.get("output_tokens") or 0),
                    cached_tokens=int(usage.get("cached_tokens") or 0),
                    duration_seconds=float(ev.get("duration_seconds") or 0.0),
                )
            return db.upsert_ai_suggestions(user["id"], enriched)

        async def event_gen() -> AsyncIterator[str]:
            async for ev in runner.run_categorize_swarm(
                job_id=job_id,
                user_id=user["id"],
                user_role=user["role"],
                merchant_groups=groups,
                categories=categories,
            ):
                if ev["type"] == "done":
                    enriched: list[dict[str, Any]] = []
                    seen_keys: set[tuple[str, str]] = set()
                    for item in ev.get("suggestions") or []:
                        mkey = str(item.get("merchant_key") or "").strip()
                        if not mkey:
                            continue
                        raw_scope = str(item.get("entity_scope") or "").strip().lower()
                        slug = str(item.get("category_slug") or "").strip()
                        cat = cat_by_slug.get(slug)
                        meta: dict[str, Any] | None = None
                        if raw_scope in {"personal", "llc"}:
                            meta = group_by_key.get((mkey, raw_scope))
                        if meta is None:
                            candidates = groups_by_mkey.get(mkey) or []
                            cat_scope = str(cat.get("entity_scope") or "") if cat else ""
                            if cat_scope in {"personal", "llc"}:
                                meta = next(
                                    (
                                        g
                                        for g in candidates
                                        if g["entity_scope"] == cat_scope
                                        and (mkey, g["entity_scope"]) not in seen_keys
                                    ),
                                    None,
                                )
                            if meta is None:
                                meta = next(
                                    (g for g in candidates if (mkey, g["entity_scope"]) not in seen_keys),
                                    None,
                                )
                        if not meta:
                            continue
                        dedup_key = (mkey, meta["entity_scope"])
                        if dedup_key in seen_keys:
                            continue
                        seen_keys.add(dedup_key)
                        fkind = str(item.get("flow_kind") or "expense").strip()
                        if fkind not in {"expense", "tax", "transfer", "income", "refund"}:
                            fkind = "expense"
                        if fkind in {"expense", "refund"} and not cat:
                            fallback_slug = "llc_other" if meta["entity_scope"] == "llc" else "misc"
                            cat = cat_by_slug.get(fallback_slug)
                            slug = cat["slug"] if cat else ""
                        raw_pat = str(item.get("rule_pattern") or mkey).strip()[:100]
                        unsafe_rule = is_generic_rule_pattern(raw_pat) or is_generic_rule_pattern(mkey)
                        enriched.append(
                            {
                                "merchant_key": mkey,
                                "sample_description": meta["sample_description"],
                                "entity_scope": meta["entity_scope"],
                                "tx_count": meta["tx_count"],
                                "total_usd": meta["total_usd"],
                                "clean_name": str(item.get("clean_name") or meta["current_name"]).strip()[:100],
                                "flow_kind": fkind,
                                "category_slug": slug if fkind in {"expense", "refund"} else "",
                                "category_name": cat["name"] if (cat and fkind in {"expense", "refund"}) else fkind.title(),
                                "rule_pattern": "" if unsafe_rule else raw_pat,
                                "save_rule": False if unsafe_rule else bool(item.get("save_rule", not meta.get("is_opaque"))),
                                "confidence": str(item.get("confidence") or "medium").lower(),
                                "reason": str(item.get("reason") or "").strip()[:160],
                            }
                        )
                    persisted = await asyncio.to_thread(_persist_swarm_done, ev, enriched)
                    yield sse_event(
                        "done",
                        {
                            "suggestions": persisted,
                            "classified_now": len(enriched),
                            "errors": ev.get("errors") or [],
                            "duration_seconds": ev.get("duration_seconds") or 0.0,
                            "model": ev.get("model") or cfg.categorize_model,
                        },
                    )
                else:
                    yield sse_event(ev["type"], ev)

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.post("/api/categorize/apply")
    def apply_categorize_suggestions(
        body: CategorizeApplyRequest,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, int]:
        categories = db.list_categories(user["id"])
        cat_by_slug = {c["slug"]: c for c in categories}
        all_txs = db.list_transactions(user["id"], limit=25000)

        rules_saved = 0
        txs_updated = 0

        for item in body.items:
            cat = cat_by_slug.get(item.category_slug)
            fkind = item.flow_kind if item.flow_kind in {"expense", "tax", "transfer", "income", "refund"} else "expense"
            cat_id = cat["id"] if (cat and fkind in {"expense", "refund"}) else None

            if item.save_rule and len(item.rule_pattern.strip()) >= 2 and not is_generic_rule_pattern(item.rule_pattern):
                db.upsert_rule(
                    user["id"],
                    pattern=item.rule_pattern.strip(),
                    match_type="contains",
                    account_scope=item.entity_scope if item.entity_scope in {"personal", "llc"} else "any",
                    clean_merchant=item.clean_name.strip(),
                    category_id=cat_id,
                    flow_kind=fkind,
                    entity_scope=item.entity_scope if item.entity_scope in {"personal", "llc"} else "",
                    source="ai",
                )
                rules_saved += 1

            matching_ids = [
                t["id"]
                for t in all_txs
                if t.get("merchant_key") == item.merchant_key
                and t.get("entity_scope") == (item.entity_scope if item.entity_scope in {"personal", "llc"} else t.get("entity_scope"))
                and not t.get("manual_lock")
            ]
            if matching_ids:
                patch: dict[str, Any] = {
                    "category_id": cat_id,
                    "flow_kind": fkind,
                    "triage_reviewed": True,
                }
                if item.clean_name.strip():
                    patch["merchant_name"] = item.clean_name.strip()
                txs_updated += db.bulk_update_transactions(
                    user["id"],
                    matching_ids,
                    patch,
                    mark_manual=True,
                    categorized_by="ai",
                )

        db.delete_ai_suggestions_by_keys(
            user["id"],
            [(item.merchant_key, item.entity_scope) for item in body.items],
        )
        db.prune_resolved_ai_suggestions(user["id"])
        return {"rules_saved": rules_saved, "transactions_updated": txs_updated}

    return router
