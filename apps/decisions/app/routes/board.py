"""Decision board routes: options, criteria, pairwise weights, scores, and worries jar."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app.analytics import compute_pairwise_weights
from app.guided import ai_context_bundle
from app.routes.deps import (
    bundle_response,
    check_usage_limits,
    get_current_user,
    get_db,
    get_guided_advisor,
    get_priority_generator,
    get_settings,
    record_guide_usage,
)
from app.routes.schemas import (
    CriterionCreateRequest,
    CriterionPatchRequest,
    GenerateOptionsRequest,
    GeneratePrioritiesRequest,
    GenerateScoresRequest,
    OptionCreateRequest,
    OptionPatchRequest,
    OptionRefineRequest,
    PairwiseWeightsRequest,
    ParkedCreateRequest,
    ParkedPatchRequest,
    PriorityRefineRequest,
    ScoreUpsertRequest,
)

router = APIRouter()


# ── Options ──────────────────────────────────────────────────────────────────


@router.post("/api/decisions/{decision_id}/options")
def create_option(
    request: Request,
    decision_id: str,
    req: OptionCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    try:
        opt = db.add_option(uid, decision_id, title=req.title, summary=req.summary, pros=req.pros, cons=req.cons)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not opt:
        raise HTTPException(status_code=404, detail="Decision not found.")
    bundle = db.get_decision_bundle(uid, decision_id)
    assert bundle is not None
    return {"option": opt, **bundle_response(bundle)}


@router.post("/api/decisions/{decision_id}/options/generate")
def generate_options(
    request: Request,
    decision_id: str,
    req: GenerateOptionsRequest | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    cfg = get_settings(request)
    prio_gen = get_priority_generator(request)
    uid = user["id"]
    check_usage_limits(db, cfg, user, "api_key")
    bundle = db.get_decision_bundle(uid, decision_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Decision not found.")
    count = req.count if req is not None else 4
    items, source, usage = prio_gen.generate_options(ai_context_bundle(bundle), count=count)
    created: list[dict[str, Any]] = []
    for item in items:
        opt = db.add_option(uid, decision_id, title=item["title"], summary=item.get("summary", ""))
        if opt:
            created.append(opt)
    if usage:
        db.record_usage(
            uid,
            workflow="generate_options",
            model=getattr(prio_gen, "usage_model", "gemini-4-neon-high"),
            auth_mode="api_key",
            usage=usage,
        )
    updated = db.get_decision_bundle(uid, decision_id)
    assert updated is not None
    return {"generated": created, "source": source, **bundle_response(updated)}


@router.post("/api/decisions/{decision_id}/options/refine")
def refine_and_create_option(
    request: Request,
    decision_id: str,
    req: OptionRefineRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    cfg = get_settings(request)
    guide = get_guided_advisor(request)
    uid = user["id"]
    check_usage_limits(db, cfg, user, "api_key")
    bundle = db.get_decision_bundle(uid, decision_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Decision not found.")
    refined, source, usage = guide.refine_option(ai_context_bundle(bundle), req.text)
    record_guide_usage(db, uid, "refine_option", usage, guide)
    try:
        opt = db.add_option(
            uid,
            decision_id,
            title=refined["title"],
            summary=refined.get("summary", ""),
            pros=refined.get("pros", []),
            cons=refined.get("cons", []),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not opt:
        raise HTTPException(status_code=404, detail="Decision not found.")
    updated = db.get_decision_bundle(uid, decision_id)
    assert updated is not None
    return {"option": opt, "source": source, **bundle_response(updated)}


@router.post("/api/decisions/{decision_id}/options/{option_id}/refine")
def refine_existing_option(
    request: Request,
    decision_id: str,
    option_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    cfg = get_settings(request)
    guide = get_guided_advisor(request)
    uid = user["id"]
    check_usage_limits(db, cfg, user, "api_key")
    bundle = db.get_decision_bundle(uid, decision_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Decision not found.")
    target = next((o for o in (bundle.get("options") or []) if o["id"] == option_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Option not found.")
    raw_parts = [str(target.get("title") or "").strip()]
    if target.get("summary"):
        raw_parts.append(str(target["summary"]).strip())
    refined, source, usage = guide.refine_option(ai_context_bundle(bundle), " — ".join(raw_parts))
    record_guide_usage(db, uid, "refine_option", usage, guide)
    patch: dict[str, Any] = {
        "title": refined["title"],
        "summary": refined.get("summary", ""),
    }
    if refined.get("pros") and not target.get("pros"):
        patch["pros"] = refined["pros"]
    if refined.get("cons") and not target.get("cons"):
        patch["cons"] = refined["cons"]
    opt = db.update_option(uid, decision_id, option_id, patch)
    if not opt:
        raise HTTPException(status_code=404, detail="Option not found.")
    updated = db.get_decision_bundle(uid, decision_id)
    assert updated is not None
    return {"option": opt, "source": source, **bundle_response(updated)}


@router.patch("/api/decisions/{decision_id}/options/{option_id}")
def patch_option(
    request: Request,
    decision_id: str,
    option_id: str,
    req: OptionPatchRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    try:
        opt = db.update_option(uid, decision_id, option_id, req.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not opt:
        raise HTTPException(status_code=404, detail="Option not found.")
    bundle = db.get_decision_bundle(uid, decision_id)
    assert bundle is not None
    return {"option": opt, **bundle_response(bundle)}


@router.post("/api/decisions/{decision_id}/options/{option_id}/eliminate")
def eliminate_option(
    request: Request,
    decision_id: str,
    option_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    opt = db.eliminate_option(uid, decision_id, option_id)
    if not opt:
        raise HTTPException(status_code=404, detail="Option not found.")
    bundle = db.get_decision_bundle(uid, decision_id)
    assert bundle is not None
    return {"option": opt, **bundle_response(bundle)}


@router.post("/api/decisions/{decision_id}/options/{option_id}/restore")
def restore_option(
    request: Request,
    decision_id: str,
    option_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    opt = db.restore_option(uid, decision_id, option_id)
    if not opt:
        raise HTTPException(status_code=404, detail="Option not found.")
    bundle = db.get_decision_bundle(uid, decision_id)
    assert bundle is not None
    return {"option": opt, **bundle_response(bundle)}


@router.delete("/api/decisions/{decision_id}/options/{option_id}")
def delete_option(
    request: Request,
    decision_id: str,
    option_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    if not db.delete_option(uid, decision_id, option_id):
        raise HTTPException(status_code=404, detail="Option not found.")
    bundle = db.get_decision_bundle(uid, decision_id)
    assert bundle is not None
    return {"ok": True, **bundle_response(bundle)}


# ── Criteria & Pairwise Priority Helper ──────────────────────────────────────


@router.post("/api/decisions/{decision_id}/criteria")
def create_criterion(
    request: Request,
    decision_id: str,
    req: CriterionCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    try:
        crit = db.add_criterion(
            uid,
            decision_id,
            name=req.name,
            description=req.description,
            weight=req.weight,
            is_dealbreaker=req.is_dealbreaker,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not crit:
        raise HTTPException(status_code=404, detail="Decision not found.")
    bundle = db.get_decision_bundle(uid, decision_id)
    assert bundle is not None
    return {"criterion": crit, **bundle_response(bundle)}


@router.post("/api/decisions/{decision_id}/criteria/refine")
def refine_and_create_criterion(
    request: Request,
    decision_id: str,
    req: PriorityRefineRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    cfg = get_settings(request)
    guide = get_guided_advisor(request)
    uid = user["id"]
    check_usage_limits(db, cfg, user, "api_key")
    bundle = db.get_decision_bundle(uid, decision_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Decision not found.")
    refined, source, usage = guide.refine_priority(ai_context_bundle(bundle), req.text)
    record_guide_usage(db, uid, "refine_priority", usage, guide)
    try:
        crit = db.add_criterion(
            uid,
            decision_id,
            name=refined["name"],
            description=refined.get("description", ""),
            weight=4 if bundle.get("mode") == "guided" else 3,
            is_dealbreaker=bool(refined.get("is_dealbreaker", False)),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not crit:
        raise HTTPException(status_code=404, detail="Decision not found.")
    updated = db.get_decision_bundle(uid, decision_id)
    assert updated is not None
    return {"criterion": crit, "source": source, **bundle_response(updated)}


@router.patch("/api/decisions/{decision_id}/criteria/{criterion_id}")
def patch_criterion(
    request: Request,
    decision_id: str,
    criterion_id: str,
    req: CriterionPatchRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    updates = req.model_dump(exclude_unset=True)
    clear_scores = bool(updates.pop("clear_scores", False))
    crit = db.update_criterion(uid, decision_id, criterion_id, updates)
    if not crit:
        raise HTTPException(status_code=404, detail="Criterion not found.")
    if clear_scores:
        db.clear_scores_for_criterion(uid, decision_id, criterion_id)
    bundle = db.get_decision_bundle(uid, decision_id)
    assert bundle is not None
    return {"criterion": crit, **bundle_response(bundle)}


@router.post("/api/decisions/{decision_id}/criteria/{criterion_id}/clarify")
def clarify_criterion(
    request: Request,
    decision_id: str,
    criterion_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    cfg = get_settings(request)
    guide = get_guided_advisor(request)
    uid = user["id"]
    check_usage_limits(db, cfg, user, "api_key")
    bundle = db.get_decision_bundle(uid, decision_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Decision not found.")
    crit = next((c for c in (bundle.get("criteria") or []) if c["id"] == criterion_id), None)
    if not crit:
        raise HTTPException(status_code=404, detail="Criterion not found.")
    data, source, usage = guide.clarify_criterion(ai_context_bundle(bundle), crit)
    record_guide_usage(db, uid, "clarify_criterion", usage, guide)
    return {"criterion_id": criterion_id, "clarify": data, "source": source}


@router.post("/api/decisions/{decision_id}/criteria/generate")
def generate_criteria(
    request: Request,
    decision_id: str,
    req: GeneratePrioritiesRequest | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    cfg = get_settings(request)
    prio_gen = get_priority_generator(request)
    uid = user["id"]
    check_usage_limits(db, cfg, user, "api_key")
    bundle = db.get_decision_bundle(uid, decision_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Decision not found.")
    count = req.count if req is not None else 5
    items, source, usage = prio_gen.generate(ai_context_bundle(bundle), count=count)
    created: list[dict[str, Any]] = []
    for item in items:
        crit = db.add_criterion(
            uid,
            decision_id,
            name=item["name"],
            description=item.get("description", ""),
            weight=int(item.get("weight") or 3),
            is_dealbreaker=bool(item.get("is_dealbreaker")),
        )
        if crit:
            created.append(crit)
    if usage:
        db.record_usage(
            uid,
            workflow="generate_priorities",
            model=getattr(prio_gen, "usage_model", "gemini-4-neon-high"),
            auth_mode="api_key",
            usage=usage,
        )
    updated = db.get_decision_bundle(uid, decision_id)
    assert updated is not None
    return {
        "generated": created,
        "source": source,
        **bundle_response(updated),
    }


@router.post("/api/decisions/{decision_id}/criteria/pairwise")
def apply_pairwise_weights(
    request: Request,
    decision_id: str,
    req: PairwiseWeightsRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    bundle = db.get_decision_bundle(uid, decision_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Decision not found.")
    crit_ids = [c["id"] for c in bundle["criteria"]]
    if len(crit_ids) < 2:
        raise HTTPException(status_code=400, detail="Add at least 2 criteria before running pairwise priorities.")
    computed = compute_pairwise_weights(crit_ids, req.comparisons)
    db.batch_update_criteria_weights(uid, decision_id, computed)
    updated = db.get_decision_bundle(uid, decision_id)
    assert updated is not None
    return {"weights": computed, **bundle_response(updated)}


@router.delete("/api/decisions/{decision_id}/criteria/{criterion_id}")
def delete_criterion(
    request: Request,
    decision_id: str,
    criterion_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    if not db.delete_criterion(uid, decision_id, criterion_id):
        raise HTTPException(status_code=404, detail="Criterion not found.")
    bundle = db.get_decision_bundle(uid, decision_id)
    assert bundle is not None
    return {"ok": True, **bundle_response(bundle)}


# ── Scores ───────────────────────────────────────────────────────────────────


@router.put("/api/decisions/{decision_id}/scores")
def put_score(
    request: Request,
    decision_id: str,
    req: ScoreUpsertRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    saved = db.upsert_score(
        uid,
        decision_id,
        option_id=req.option_id,
        criterion_id=req.criterion_id,
        score=req.score,
        dealbreaker_failed=req.dealbreaker_failed,
        note=req.note,
    )
    if not saved:
        raise HTTPException(status_code=404, detail="Option or criterion not found in this decision.")
    bundle = db.get_decision_bundle(uid, decision_id)
    assert bundle is not None
    return {"score": saved, **bundle_response(bundle)}


@router.post("/api/decisions/{decision_id}/scores/generate")
def generate_scores(
    request: Request,
    decision_id: str,
    req: GenerateScoresRequest | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    cfg = get_settings(request)
    prio_gen = get_priority_generator(request)
    uid = user["id"]
    check_usage_limits(db, cfg, user, "api_key")
    bundle = db.get_decision_bundle(uid, decision_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Decision not found.")
    only_missing = bool(req.only_missing) if req is not None else False
    items, source, usage = prio_gen.generate_scores(ai_context_bundle(bundle), only_missing=only_missing)
    applied = 0
    for item in items:
        saved = db.upsert_score(
            uid,
            decision_id,
            option_id=item["option_id"],
            criterion_id=item["criterion_id"],
            score=int(item.get("score") or 3),
            note=item.get("note", ""),
        )
        if saved:
            applied += 1
    if usage:
        db.record_usage(
            uid,
            workflow="generate_scores",
            model=getattr(prio_gen, "usage_model", "gemini-4-neon-high"),
            auth_mode="api_key",
            usage=usage,
        )
    updated = db.get_decision_bundle(uid, decision_id)
    assert updated is not None
    return {"applied": applied, "source": source, **bundle_response(updated)}


# ── Worries Jar / Parked Thoughts ────────────────────────────────────────────


@router.post("/api/decisions/{decision_id}/parked")
def create_parked(
    request: Request,
    decision_id: str,
    req: ParkedCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    try:
        item = db.add_parked(uid, decision_id, text=req.text, kind=req.kind)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not item:
        raise HTTPException(status_code=404, detail="Decision not found.")
    bundle = db.get_decision_bundle(uid, decision_id)
    assert bundle is not None
    return {"parked_item": item, **bundle_response(bundle)}


@router.patch("/api/decisions/{decision_id}/parked/{parked_id}")
def patch_parked(
    request: Request,
    decision_id: str,
    parked_id: str,
    req: ParkedPatchRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    item = db.update_parked(
        uid,
        decision_id,
        parked_id,
        resolved=req.resolved,
        text=req.text,
        kind=req.kind,
    )
    if not item:
        raise HTTPException(status_code=404, detail="Parked thought not found.")
    bundle = db.get_decision_bundle(uid, decision_id)
    assert bundle is not None
    return {"parked_item": item, **bundle_response(bundle)}


@router.delete("/api/decisions/{decision_id}/parked/{parked_id}")
def delete_parked(
    request: Request,
    decision_id: str,
    parked_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    if not db.delete_parked(uid, decision_id, parked_id):
        raise HTTPException(status_code=404, detail="Parked thought not found.")
    bundle = db.get_decision_bundle(uid, decision_id)
    assert bundle is not None
    return {"ok": True, **bundle_response(bundle)}
