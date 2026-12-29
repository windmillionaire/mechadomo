"""Domains, user preferences, topic dealing, and surprise lesson routes."""

from __future__ import annotations

import asyncio
import random
from typing import Any

from fastapi import APIRouter, Depends, Query, Request

from app import learn_ai
from app.domains import pick_featured_domains
from app.routes.deps import (
    check_usage_caps,
    enrich_lesson_response,
    get_db,
    get_settings,
    get_signer,
    maybe_fetch_wikimedia,
    require_user,
    user_domains,
)
from app.routes.schemas import DealTopicsRequest, PreferencesPatchRequest, SurpriseRequest

router = APIRouter()


@router.get("/api/domains")
def get_domains(
    request: Request,
    count: int = Query(default=8, ge=4, le=20),
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    all_domains, prefs = user_domains(cfg, db, user["id"])
    featured = pick_featured_domains(all_domains, count=count)
    return {
        "featured": [{k: v for k, v in d.items() if k != "seeds"} for d in featured],
        "all": [{k: v for k, v in d.items() if k != "seeds"} for d in all_domains],
        "preferences": prefs,
    }


@router.patch("/api/preferences")
def patch_preferences(
    body: PreferencesPatchRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    prefs = db.update_preferences(
        user["id"],
        fast_mode=body.fast_mode,
        pinned_domains=body.pinned_domains,
        hidden_domains=body.hidden_domains,
        custom_domains=body.custom_domains,
    )
    return {"preferences": prefs}


@router.post("/api/domains/{domain_key}/deal")
async def api_deal_topics(
    domain_key: str,
    body: DealTopicsRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    check_usage_caps(cfg, db, user)
    all_domains, _ = user_domains(cfg, db, user["id"])
    norm_key = domain_key.strip().lower()
    domain: dict[str, Any] | None = next((d for d in all_domains if d["key"] == norm_key), None)
    if not domain:
        domain = {
            "key": norm_key or "general",
            "name": norm_key.replace("_", " ").title() or "General",
            "blurb": "",
            "seeds": [],
        }
    explored = db.list_explored_titles(user["id"], domain_key=str(domain["key"]), limit=50)
    picks, usage, model_used = await asyncio.to_thread(
        learn_ai.deal_topics,
        cfg,
        domain=domain,
        explored_titles=explored,
        count=body.count,
    )
    if usage.get("total_tokens"):
        db.record_usage(user["id"], workflow="deal_topics", model=model_used, usage=usage)
    return {
        "domain": {k: v for k, v in domain.items() if k != "seeds"},
        "topics": picks,
        "model_used": model_used,
    }


@router.post("/api/surprise")
async def api_surprise_lesson(
    body: SurpriseRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    signer = get_signer(request)
    check_usage_caps(cfg, db, user)
    all_domains, prefs = user_domains(cfg, db, user["id"])
    visible = [d for d in all_domains if not d.get("hidden")] or all_domains
    if body.domain_key:
        domain = next(
            (d for d in visible if d["key"] == body.domain_key.strip().lower()),
            random.SystemRandom().choice(visible),
        )
    else:
        domain = random.SystemRandom().choice(visible)

    explored = db.list_explored_titles(user["id"], domain_key=str(domain["key"]), limit=50)
    picks, deal_usage, deal_model = await asyncio.to_thread(
        learn_ai.deal_topics,
        cfg,
        domain=domain,
        explored_titles=explored,
        count=3,
    )
    if deal_usage.get("total_tokens"):
        db.record_usage(user["id"], workflow="surprise_deal", model=deal_model, usage=deal_usage)

    chosen = random.SystemRandom().choice(picks)
    use_fast = prefs["fast_mode"] if body.fast_mode is None else bool(body.fast_mode)
    use_admin_sub = user.get("role") == "admin" and cfg.admin_auth_mode != "api_key"
    generated, usage, model_used, auth_mode = await asyncio.to_thread(
        learn_ai.generate_lesson,
        cfg,
        topic=chosen["title"],
        domain_key=str(domain["key"]),
        domain_name=str(domain["name"]),
        deep=body.deep,
        fast_mode=use_fast,
        use_admin_subscription=use_admin_sub,
        user_id=user["id"],
    )
    if usage.get("total_tokens"):
        db.record_usage(
            user["id"],
            workflow="lesson_generate",
            model=model_used,
            usage=usage,
            auth_mode=auth_mode,
        )

    bundle = db.create_lesson(
        user["id"],
        domain_key=generated["domain_key"],
        domain_name=generated["domain_name"],
        title=generated["title"],
        subtitle=generated["subtitle"],
        hook=generated["hook"],
        connections=generated["connections"],
        key_takeaways=generated["key_takeaways"],
        threads=generated["threads"],
        sections=generated["sections"],
        depth_mode="deep" if body.deep else "standard",
        model_used=model_used,
    )
    if generated.get("wikimedia_queries"):
        await asyncio.to_thread(
            maybe_fetch_wikimedia,
            cfg,
            db,
            user["id"],
            bundle["id"],
            generated["wikimedia_queries"],
        )
        bundle = db.get_lesson_bundle(user["id"], bundle["id"]) or bundle
    return {"lesson": enrich_lesson_response(cfg, signer, user["id"], bundle)}
