"""Guided mode routes: step guide notes, frame answers, conflict ranking, and head-to-head checks."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app.analytics import compute_pairwise_weights
from app.guided import (
    GUIDED_STEPS,
    apply_check_answer,
    check_key,
    detect_intransitive_cycles,
    find_decisive_calls,
    find_priority_tensions,
    infer_full_comparisons,
    step_fingerprint,
)
from app.routes.deps import (
    bundle_response,
    check_usage_limits,
    ensure_scores,
    get_current_user,
    get_db,
    get_guided_advisor,
    get_priority_generator,
    get_settings,
    record_guide_usage,
)
from app.routes.schemas import (
    GuidedCheckRequest,
    GuidedFrameRequest,
    GuidedRankRequest,
    GuideRequest,
)

router = APIRouter()


@router.post("/api/decisions/{decision_id}/guide")
def guide_step(
    request: Request,
    decision_id: str,
    req: GuideRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    cfg = get_settings(request)
    prio_gen = get_priority_generator(request)
    guide = get_guided_advisor(request)
    uid = user["id"]
    check_usage_limits(db, cfg, user, "api_key")
    bundle = db.get_decision_bundle(uid, decision_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Decision not found.")
    step = req.step.strip().lower()
    if step not in GUIDED_STEPS:
        raise HTTPException(status_code=400, detail="Unknown guided step.")

    if step in ("rank", "check", "decide"):
        bundle = ensure_scores(db, cfg, prio_gen, uid, decision_id, bundle)

    guided = dict(bundle.get("guided") or {})
    if step == "rank":
        # Snapshot starting weights once per priority so unasked pairs can fall back to them.
        db.ensure_guided_rank_base(
            uid,
            decision_id,
            {c["id"]: int(c.get("weight") or 3) for c in (bundle.get("criteria") or [])},
        )

    notes = dict(guided.get("notes") or {})
    fp = step_fingerprint(bundle, step)
    cached = notes.get(step) if isinstance(notes.get(step), dict) else None
    if cached and cached.get("fp") == fp and not req.refresh:
        data, source = cached.get("data") or {}, "cache"
    else:
        if step == "frame":
            data, source, usage = guide.frame(bundle)
        elif step == "options":
            if not bundle.get("options"):
                drafted_opts, data, source, usage = guide.draft_options(bundle, count=5)
                for item in drafted_opts:
                    db.add_option(uid, decision_id, title=item["title"], summary=item.get("summary", ""))
                bundle = db.get_decision_bundle(uid, decision_id) or bundle
                fp = step_fingerprint(bundle, step)
            else:
                data, source, usage = guide.options(bundle)
        elif step == "priorities":
            if not bundle.get("criteria"):
                drafted_crits, data, source, usage = guide.draft_priorities(bundle, count=5)
                for item in drafted_crits:
                    db.add_criterion(
                        uid,
                        decision_id,
                        name=item["name"],
                        description=item.get("description", ""),
                        weight=int(item.get("weight") or 3),
                        is_dealbreaker=bool(item.get("is_dealbreaker")),
                    )
                bundle = db.get_decision_bundle(uid, decision_id) or bundle
                fp = step_fingerprint(bundle, step)
            else:
                data, source, usage = guide.priorities(bundle)
        elif step == "rank":
            data, source, usage = guide.rank(bundle, find_priority_tensions(bundle))
        elif step == "check":
            data, source, usage = guide.check(bundle, find_decisive_calls(bundle))
        else:
            data, source, usage = guide.decide(bundle)
            # Pre-populate empty stress-test safeguard fields from the combined decide pass
            # without ever overwriting anything the user already typed.
            existing_stress = dict(bundle.get("stress_test") or {})
            stress_changed = False
            for field in ("premortem", "mitigation", "info_check"):
                drafted_val = str(data.get(field) or "").strip()
                if drafted_val and not str(existing_stress.get(field) or "").strip():
                    existing_stress[field] = drafted_val
                    stress_changed = True
            if stress_changed:
                db.update_decision(uid, decision_id, {"stress_test": existing_stress})
        db.set_guided_note(uid, decision_id, step, {"fp": fp, "data": data})
        record_guide_usage(db, uid, f"guide_{step}", usage, guide)

    updated = db.get_decision_bundle(uid, decision_id)
    if not updated:
        raise HTTPException(status_code=404, detail="Decision not found.")
    return {"step": step, "guide": data, "source": source, **bundle_response(updated)}


@router.post("/api/decisions/{decision_id}/guided/frame")
def guided_frame_answers(
    request: Request,
    decision_id: str,
    req: GuidedFrameRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    bundle = db.get_decision_bundle(uid, decision_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Decision not found.")
    patch: dict[str, str] = {}
    for q, a in list(req.answers.items())[:12]:
        q_txt = " ".join(str(q or "").split())[:200]
        a_txt = " ".join(str(a or "").split())[:300]
        if q_txt:
            patch[q_txt] = a_txt
    db.merge_guided_dict(uid, decision_id, "frame_answers", patch, max_keys=24)
    updated = db.get_decision_bundle(uid, decision_id)
    assert updated is not None
    return bundle_response(updated)


@router.post("/api/decisions/{decision_id}/guided/rank")
def guided_rank(
    request: Request,
    decision_id: str,
    req: GuidedRankRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    bundle = db.get_decision_bundle(uid, decision_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Decision not found.")
    crit_ids = [c["id"] for c in bundle["criteria"]]
    if len(crit_ids) < 2:
        raise HTTPException(status_code=400, detail="Add at least 2 priorities before ranking.")
    guided = bundle.get("guided") or {}
    base = {cid: int(w) for cid, w in (guided.get("rank_base_weights") or {}).items()}
    for c in bundle["criteria"]:
        base.setdefault(c["id"], int(c.get("weight") or 3))
    merged: dict[str, dict[str, str]] = {}
    for ans in list(guided.get("rank_answers") or []) + list(req.answers):
        a, b = str(ans.get("a") or ""), str(ans.get("b") or "")
        if a in crit_ids and b in crit_ids and a != b:
            winner = str(ans.get("winner") or "tie")
            if winner not in (a, b):
                winner = "tie"
            merged["|".join(sorted([a, b]))] = {"a": a, "b": b, "winner": winner}
    answers = list(merged.values())
    comparisons = infer_full_comparisons(crit_ids, answers, base)
    intransitive_cycles = detect_intransitive_cycles(crit_ids, answers)
    computed = compute_pairwise_weights(crit_ids, comparisons)
    # Guided floor: nothing the user kept on the list drops to "barely matters" (1/5).
    computed = {cid: max(2, w) for cid, w in computed.items()}
    db.batch_update_criteria_weights(uid, decision_id, computed)
    db.update_guided(uid, decision_id, {"rank_answers": answers})
    updated = db.get_decision_bundle(uid, decision_id)
    assert updated is not None
    return {
        "weights": computed,
        "intransitive_cycles": intransitive_cycles,
        "has_intransitive_cycle": bool(intransitive_cycles),
        **bundle_response(updated),
    }


@router.post("/api/decisions/{decision_id}/guided/check")
def guided_check(
    request: Request,
    decision_id: str,
    req: GuidedCheckRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    bundle = db.get_decision_bundle(uid, decision_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Decision not found.")
    active_opt_ids = {o["id"] for o in (bundle.get("options") or []) if o.get("status", "active") == "active"}
    if req.option_a not in active_opt_ids or req.option_b not in active_opt_ids:
        raise HTTPException(status_code=400, detail="Restore ruled-out options before comparing them.")
    score_rows = {(s["option_id"], s["criterion_id"]): s for s in bundle.get("scores") or []}
    row_a = score_rows.get((req.option_a, req.criterion_id))
    row_b = score_rows.get((req.option_b, req.criterion_id))
    if not row_a or not row_b or req.option_a == req.option_b:
        raise HTTPException(status_code=400, detail="Both options need a rating on this priority first.")
    new_a, new_b = apply_check_answer(int(row_a["score"]), int(row_b["score"]), req.answer)
    for oid, row, val in ((req.option_a, row_a, new_a), (req.option_b, row_b, new_b)):
        if val != int(row["score"]):
            db.upsert_score(
                uid,
                decision_id,
                option_id=oid,
                criterion_id=req.criterion_id,
                score=val,
                dealbreaker_failed=bool(row.get("dealbreaker_failed")),
                note=str(row.get("note") or ""),
            )
    key = check_key(req.option_a, req.option_b, req.criterion_id)
    chosen = req.option_a if req.answer == "a" else req.option_b if req.answer == "b" else "same"
    db.record_guided_check(uid, decision_id, key, chosen, max_items=60)
    updated = db.get_decision_bundle(uid, decision_id)
    assert updated is not None
    return bundle_response(updated)
