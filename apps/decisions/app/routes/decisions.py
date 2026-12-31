"""Decisions CRUD, promote, commit, commit-draft, and reopen routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.analytics import build_calibration_summary
from app.db import DEFAULT_MODE, max_step_for_mode
from app.guided import ai_context_bundle
from app.push_reminders import schedule_revisit_push_check
from app.routes.deps import (
    bundle_response,
    check_usage_limits,
    get_current_user,
    get_db,
    get_priority_generator,
    get_settings,
    get_suite_prefs_db,
    user_tz,
    validate_date,
)
from app.routes.schemas import (
    CommitDecisionRequest,
    DecisionCreateRequest,
    DecisionPatchRequest,
    GenerateCommitDraftRequest,
)
from app.templates_catalog import TEMPLATES_BY_KEY
from toolbox_core.shares import revoke_item_share_best_effort
from toolbox_core.tz import today_iso_in_tz

router = APIRouter()


@router.get("/api/decisions")
def list_decisions(
    request: Request,
    status: str = Query(default=""),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    tz = user_tz(request, db, uid)
    today_str = today_iso_in_tz(tz)
    all_items = db.list_decisions(uid)
    outcomes = db.list_all_outcomes(uid)
    calibration = build_calibration_summary(all_items, outcomes, today_str)
    filtered = db.list_decisions(uid, status=status) if status else all_items
    return {
        "decisions": filtered,
        "calibration": calibration,
    }


@router.post("/api/decisions")
def create_decision(
    request: Request,
    req: DecisionCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    tpl = TEMPLATES_BY_KEY.get((req.template_key or "").strip())
    mode = req.mode
    reversibility = req.reversibility
    good_enough = req.good_enough_bar
    options = list(req.options)
    criteria = list(req.criteria)

    if tpl:
        if not req.mode:
            mode = tpl["mode"]
        if not req.reversibility:
            reversibility = tpl["reversibility"]
        if not good_enough:
            good_enough = tpl.get("good_enough_bar", "")
        if not options:
            options = [dict(o) for o in tpl.get("options", [])]
        if not criteria:
            criteria = [dict(c) for c in tpl.get("criteria", [])]

    bundle = db.create_decision(
        uid,
        title=req.title,
        mode=mode or DEFAULT_MODE,
        template_key=req.template_key,
        brain_dump=req.brain_dump,
        core_question=req.core_question,
        reversibility=reversibility,
        deadline=req.deadline,
        good_enough_bar=good_enough,
        out_of_scope=req.out_of_scope,
        options=options,
        criteria=criteria,
        parked=req.parked,
    )
    return bundle_response(bundle)


@router.get("/api/decisions/{decision_id}")
def get_decision(
    request: Request,
    decision_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    bundle = db.get_decision_bundle(user["id"], decision_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Decision not found.")
    return bundle_response(bundle)


@router.patch("/api/decisions/{decision_id}")
def patch_decision(
    request: Request,
    decision_id: str,
    req: DecisionPatchRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    payload = req.model_dump(exclude_unset=True)
    if "revisit_date" in payload and payload["revisit_date"]:
        valid_d = validate_date(payload["revisit_date"])
        if not valid_d:
            raise HTTPException(status_code=400, detail="Revisit date must be YYYY-MM-DD.")
        payload["revisit_date"] = valid_d
    bundle = db.update_decision(user["id"], decision_id, payload)
    if not bundle:
        raise HTTPException(status_code=404, detail="Decision not found.")
    if bundle.get("status") == "decided" and bundle.get("revisit_date"):
        schedule_revisit_push_check(
            db,
            getattr(request.app.state, "push_client", None),
            getattr(request.app.state, "push_dispatcher", None),
            get_suite_prefs_db(request),
            user,
            tz_override=user_tz(request, db, user["id"], user=user),
        )
    return bundle_response(bundle)


@router.post("/api/decisions/{decision_id}/promote")
def promote_decision(
    request: Request,
    decision_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    bundle = db.promote_to_deep(user["id"], decision_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Decision not found.")
    return bundle_response(bundle)


@router.post("/api/decisions/{decision_id}/commit")
def commit_decision(
    request: Request,
    decision_id: str,
    req: CommitDecisionRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    existing = db.get_decision_bundle(uid, decision_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Decision not found.")

    chosen_id = req.chosen_option_id.strip()
    if chosen_id:
        opt_by_id = {o["id"]: o for o in existing["options"]}
        if chosen_id not in opt_by_id:
            raise HTTPException(status_code=400, detail="Chosen option does not belong to this decision.")
        if opt_by_id[chosen_id].get("status", "active") != "active":
            raise HTTPException(
                status_code=400,
                detail="Chosen option is ruled out; restore it before committing.",
            )

    revisit = validate_date(req.revisit_date) if req.revisit_date.strip() else ""
    if req.revisit_date.strip() and not revisit:
        raise HTTPException(status_code=400, detail="Revisit date must be YYYY-MM-DD.")

    final_step = max_step_for_mode(existing["mode"])
    bundle = db.update_decision(
        uid,
        decision_id,
        {
            "status": "decided",
            "current_step": final_step,
            "chosen_option_id": chosen_id,
            "decision_reason": req.decision_reason,
            "first_step": req.first_step,
            "pivot_trigger": req.pivot_trigger,
            "confidence": req.confidence,
            "revisit_date": revisit,
        },
    )
    assert bundle is not None
    if revisit:
        schedule_revisit_push_check(
            db,
            getattr(request.app.state, "push_client", None),
            getattr(request.app.state, "push_dispatcher", None),
            get_suite_prefs_db(request),
            user,
            tz_override=user_tz(request, db, uid, user=user),
        )
    return bundle_response(bundle)


@router.post("/api/decisions/{decision_id}/commit/draft")
def draft_commit(
    request: Request,
    decision_id: str,
    req: GenerateCommitDraftRequest | None = None,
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
    chosen_id = (req.chosen_option_id if req is not None else "") or bundle.get("chosen_option_id") or ""
    draft, source, usage = prio_gen.generate_commit_draft(ai_context_bundle(bundle), chosen_option_id=chosen_id)
    if usage:
        db.record_usage(
            uid,
            workflow="draft_commit",
            model=getattr(prio_gen, "usage_model", "gemini-4-neon-high"),
            auth_mode="api_key",
            usage=usage,
        )
    return {"draft": draft, "source": source}


@router.post("/api/decisions/{decision_id}/reopen")
def reopen_decision(
    request: Request,
    decision_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    bundle = db.update_decision(user["id"], decision_id, {"status": "active"})
    if not bundle:
        raise HTTPException(status_code=404, detail="Decision not found.")
    return bundle_response(bundle)


@router.delete("/api/decisions/{decision_id}")
def delete_decision(
    request: Request,
    decision_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    db = get_db(request)
    if not db.delete_decision(user["id"], decision_id):
        raise HTTPException(status_code=404, detail="Decision not found.")
    revoke_item_share_best_effort(
        request.app,
        getattr(request.app.state, "share_client", None),
        str(user["email"]).strip().lower(),
        "decision",
        decision_id,
    )
    return {"ok": True}
