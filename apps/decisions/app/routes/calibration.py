"""Outcome check-ins, worry calibration summary, and Markdown/JSON export routes."""

from __future__ import annotations

import json
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from app.analytics import build_calibration_summary, evaluate_decision, render_decision_markdown
from app.db import utc_now_iso
from app.routes.deps import bundle_response, get_current_user, get_db, user_tz
from app.routes.schemas import OutcomeCreateRequest
from toolbox_core.tz import today_iso_in_tz

router = APIRouter()


@router.post("/api/decisions/{decision_id}/outcomes")
def create_outcome(
    request: Request,
    decision_id: str,
    req: OutcomeCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    try:
        outcome = db.add_outcome(
            uid,
            decision_id,
            outcome_rating=req.outcome_rating,
            worry_happened=req.worry_happened,
            takeaway=req.takeaway,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not outcome:
        raise HTTPException(status_code=404, detail="Decision not found.")
    tz = user_tz(request, db, uid)
    today_str = today_iso_in_tz(tz)
    calibration = build_calibration_summary(db.list_decisions(uid), db.list_all_outcomes(uid), today_str)
    bundle = db.get_decision_bundle(uid, decision_id)
    assert bundle is not None
    return {"outcome": outcome, "calibration": calibration, **bundle_response(bundle)}


@router.get("/api/calibration")
def get_calibration(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    tz = user_tz(request, db, uid)
    today_str = today_iso_in_tz(tz)
    return {
        "calibration": build_calibration_summary(
            db.list_decisions(uid),
            db.list_all_outcomes(uid),
            today_str,
        )
    }


@router.get("/api/export")
def export_data(
    request: Request,
    format: str = Query(default="json"),
    decision_id: str = Query(default=""),
    user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    db = get_db(request)
    uid = user["id"]
    tz = user_tz(request, db, uid)
    today_local = today_iso_in_tz(tz)
    fmt = (format or "json").strip().lower()

    if decision_id:
        bundle = db.get_decision_bundle(uid, decision_id)
        if not bundle:
            raise HTTPException(status_code=404, detail="Decision not found.")
        analysis = evaluate_decision(bundle)
        if fmt == "md" or fmt == "markdown":
            md = render_decision_markdown(bundle, analysis)
            slug = re.sub(r"[^a-z0-9]+", "-", bundle["title"].lower()).strip("-")[:48] or "decision"
            return Response(
                content=md.encode("utf-8"),
                media_type="text/markdown; charset=utf-8",
                headers={
                    "Content-Disposition": f'attachment; filename="{slug}-{today_local}.md"',
                    "Cache-Control": "no-store",
                    "X-Content-Type-Options": "nosniff",
                },
            )
        return Response(
            content=json.dumps({"decision": bundle, "analysis": analysis}, indent=2, ensure_ascii=False).encode(
                "utf-8"
            ),
            media_type="application/json; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="decision-{decision_id}-{today_local}.json"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    decisions_summary = db.list_decisions(uid)
    full_bundles = [
        b for d in decisions_summary if (b := db.get_decision_bundle(uid, d["id"])) is not None
    ]
    profile = db.get_profile(uid)
    payload = {
        "schema_version": 1,
        "app": "decisions",
        "exported_at": utc_now_iso(),
        "user": {"id": uid, "email": user["email"]},
        "data": {
            "profile": {**profile, "effective_timezone": tz},
            "decisions": full_bundles,
            "outcomes": db.list_all_outcomes(uid),
        },
    }
    return Response(
        content=json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8"),
        media_type="application/json; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="decisions-export-{today_local}.json"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
