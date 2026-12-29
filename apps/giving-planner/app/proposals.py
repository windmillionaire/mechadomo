"""Canonical Proposal Envelope v1 registry and 10s compensating Undo handlers for Giving Planner."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field

from app.db import Database, normalize_ein, normalize_org_key
from toolbox_core.proposals import ProposalApplyResult, ProposalError, ProposalRegistry

PROPOSAL_FENCE_TAG = "giving-proposal"

_CAUSE_PALETTE = (
    "#4a6318",
    "#11645c",
    "#1e663b",
    "#1e4e79",
    "#a84624",
    "#7d2e5c",
    "#8f510c",
    "#4a3b96",
)


@dataclass
class GivingProposalContext:
    user_id: str
    db: Database


class UpsertOrgAuditPayload(BaseModel):
    org_id: str = ""
    org_name: str = ""
    ein: str = ""
    cause_slug: str = ""
    verdict: str = "keep"
    score_evidence: int | None = None
    score_cost_effectiveness: int | None = None
    score_room_for_funding: int | None = None
    score_transparency: int | None = None
    score_alignment: int | None = None
    external_ratings: dict[str, Any] = Field(default_factory=dict)
    rationale_md: str = ""


class AddCandidateOrgPayload(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    ein: str = ""
    cause_slug: str = ""
    status: str = "candidate"
    verdict: str = "unreviewed"
    website: str = ""
    summary_notes: str = ""


class ProposeGrantSlatePayload(BaseModel):
    title: str = "AI Draft Grant Slate"
    target_budget_usd: float | None = None
    notes: str = ""
    items: list[dict[str, Any]] = Field(default_factory=list)


class UpdateCauseTargetsPayload(BaseModel):
    causes: list[dict[str, Any]] = Field(default_factory=list)
    delete_slugs: list[str] = Field(default_factory=list)
    assignments: list[dict[str, Any]] = Field(default_factory=list)


class AssignOrgCausesPayload(BaseModel):
    assignments: list[dict[str, Any]] = Field(default_factory=list)


class UpdateGivingThesisPayload(BaseModel):
    mode: str = "append"
    thesis_notes: str = ""
    annual_giving_target_usd: float | None = None


def _slim_org_snapshot(org: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": org["id"],
        "name": org.get("name", ""),
        "ein": org.get("ein", ""),
        "cause_bucket_id": org.get("cause_bucket_id"),
        "status": org.get("status", "active"),
        "verdict": org.get("verdict", "unreviewed"),
        "city": org.get("city", ""),
        "state": org.get("state", ""),
        "website": org.get("website", ""),
        "summary_notes": org.get("summary_notes", ""),
        "last_reviewed_at": org.get("last_reviewed_at", ""),
    }


def _find_existing_org_by_identity(
    db: Database, user_id: str, *, org_id: str = "", name: str = "", ein: str = ""
) -> dict[str, Any] | None:
    if org_id:
        found = db.get_org(user_id, org_id)
        if found:
            return found
    norm_ein = normalize_ein(ein)
    ckey = normalize_org_key(name) if name.strip() else ""
    for o in db.list_orgs(user_id):
        if norm_ein and o.get("ein") == norm_ein:
            return o
        if ckey and o.get("canonical_key") == ckey:
            return o
    return None


def _apply_upsert_org_audit(payload: UpsertOrgAuditPayload, ctx: GivingProposalContext) -> ProposalApplyResult:
    causes = ctx.db.list_causes(ctx.user_id)
    cause_by_slug = {c["slug"]: c["id"] for c in causes}

    oid = payload.org_id.strip()
    existing_org = _find_existing_org_by_identity(
        ctx.db, ctx.user_id, org_id=oid, name=payload.org_name, ein=payload.ein
    )
    created_org = False
    previous_org = _slim_org_snapshot(existing_org) if existing_org is not None else None

    org = existing_org
    if org is None and payload.org_name.strip():
        org, created_org = ctx.db.find_or_create_org(
            ctx.user_id,
            name=payload.org_name.strip(),
            ein=payload.ein,
            cause_bucket_id=cause_by_slug.get(payload.cause_slug.strip()),
        )
    if org is None:
        raise ProposalError("Target organization not found.", status_code=400)

    org_updates: dict[str, Any] = {}
    if payload.ein.strip():
        org_updates["ein"] = payload.ein.strip()
    c_slug = payload.cause_slug.strip()
    if c_slug and c_slug in cause_by_slug:
        org_updates["cause_bucket_id"] = cause_by_slug[c_slug]
    if org_updates:
        ctx.db.update_org(ctx.user_id, org["id"], org_updates)

    updated_org = ctx.db.add_org_audit(
        ctx.user_id,
        org["id"],
        verdict=payload.verdict or "keep",
        score_evidence=payload.score_evidence,
        score_cost_effectiveness=payload.score_cost_effectiveness,
        score_room_for_funding=payload.score_room_for_funding,
        score_transparency=payload.score_transparency,
        score_alignment=payload.score_alignment,
        external_ratings=payload.external_ratings if isinstance(payload.external_ratings, dict) else {},
        rationale_md=payload.rationale_md,
        created_by="advisor",
    )
    audit_id = (
        str((updated_org.get("latest_audit") or {}).get("id") or "")
        if isinstance(updated_org, dict)
        else ""
    )
    return ProposalApplyResult(
        summary=f"Saved audit for {org['name']} (verdict: {payload.verdict or 'keep'}).",
        undo_payload={
            "org_id": org["id"],
            "org_name": org["name"],
            "audit_id": audit_id,
            "created_org": created_org,
            "previous_org": previous_org,
        },
        data={"org_id": org["id"], "audit_id": audit_id},
        refresh_hints=["overview", "orgs", "org_detail"],
    )


def _undo_upsert_org_audit(undo_payload: dict[str, Any], ctx: GivingProposalContext) -> ProposalApplyResult:
    org_id = str(undo_payload.get("org_id") or "").strip()
    org_name = str(undo_payload.get("org_name") or "organization")
    audit_id = str(undo_payload.get("audit_id") or "").strip()
    if audit_id:
        ctx.db.delete_org_audit(ctx.user_id, audit_id)
    if undo_payload.get("created_org") and org_id:
        ctx.db.delete_org(ctx.user_id, org_id)
    elif isinstance(undo_payload.get("previous_org"), dict) and org_id:
        ctx.db.restore_org_snapshot(ctx.user_id, org_id, undo_payload["previous_org"])
    return ProposalApplyResult(
        summary=f"Reverted audit for {org_name}.",
        data={"org_id": org_id},
        refresh_hints=["overview", "orgs", "org_detail"],
    )


def _apply_add_candidate_org(payload: AddCandidateOrgPayload, ctx: GivingProposalContext) -> ProposalApplyResult:
    nm = payload.name.strip()
    if not nm:
        raise ProposalError("Candidate organization name is required.", status_code=400)
    causes = ctx.db.list_causes(ctx.user_id)
    cause_by_slug = {c["slug"]: c["id"] for c in causes}
    existing = _find_existing_org_by_identity(ctx.db, ctx.user_id, name=nm, ein=payload.ein)
    previous = _slim_org_snapshot(existing) if existing is not None else None

    org, created = ctx.db.find_or_create_org(
        ctx.user_id,
        name=nm,
        ein=payload.ein,
        cause_bucket_id=cause_by_slug.get(payload.cause_slug.strip()),
        status=payload.status or "candidate",
        verdict=payload.verdict or "unreviewed",
        website=payload.website,
        summary_notes=payload.summary_notes,
    )
    undo_payload: dict[str, Any] = (
        {"mode": "delete", "org_id": org["id"], "name": org["name"]}
        if created or previous is None
        else {"mode": "restore", "org_id": org["id"], "name": org["name"], "previous": previous}
    )
    return ProposalApplyResult(
        summary=f"{'Added' if created else 'Updated'} {org['name']} in roster.",
        undo_payload=undo_payload,
        data={"org_id": org["id"], "created": created},
        refresh_hints=["overview", "orgs"],
    )


def _undo_add_candidate_org(undo_payload: dict[str, Any], ctx: GivingProposalContext) -> ProposalApplyResult:
    mode = str(undo_payload.get("mode") or "").lower()
    org_id = str(undo_payload.get("org_id") or "").strip()
    name = str(undo_payload.get("name") or "organization")
    if mode == "delete" and org_id:
        ctx.db.delete_org(ctx.user_id, org_id)
        return ProposalApplyResult(
            summary=f"Removed {name} from roster.",
            data={"deleted": True, "org_id": org_id},
            refresh_hints=["overview", "orgs"],
        )
    if mode == "restore" and org_id and isinstance(undo_payload.get("previous"), dict):
        ctx.db.restore_org_snapshot(ctx.user_id, org_id, undo_payload["previous"])
        return ProposalApplyResult(
            summary=f"Restored {name} to previous state.",
            data={"org_id": org_id},
            refresh_hints=["overview", "orgs"],
        )
    raise ProposalError("Undo snapshot is incomplete for organization.", status_code=400)


def _apply_propose_grant_slate(payload: ProposeGrantSlatePayload, ctx: GivingProposalContext) -> ProposalApplyResult:
    resolved_items: list[dict[str, Any]] = []
    created_org_ids: list[str] = []
    for it in payload.items or []:
        if not isinstance(it, dict):
            continue
        oid = str(it.get("org_id") or "").strip()
        if not oid or not ctx.db.get_org(ctx.user_id, oid):
            nm = str(it.get("org_name") or "").strip()
            if not nm:
                continue
            org, was_new = ctx.db.find_or_create_org(ctx.user_id, name=nm, status="active")
            oid = org["id"]
            if was_new:
                created_org_ids.append(oid)
        amt = float(it.get("amount_usd") or 0.0)
        if amt <= 0:
            continue
        resolved_items.append(
            {
                "org_id": oid,
                "amount_usd": amt,
                "designation": str(it.get("designation") or ""),
                "rationale": str(it.get("rationale") or ""),
            }
        )
    if not resolved_items:
        raise ProposalError("Grant slate proposal contains no valid items.", status_code=400)
    slate = ctx.db.create_or_replace_slate(
        ctx.user_id,
        title=str(payload.title or "AI Draft Grant Slate"),
        target_budget_usd=float(
            payload.target_budget_usd or sum(i["amount_usd"] for i in resolved_items)
        ),
        notes=str(payload.notes or ""),
        items=resolved_items,
    )
    return ProposalApplyResult(
        summary=(
            f"Created draft slate '{slate['title']}' "
            f"(${slate['total_planned_usd']:,.0f} across {len(resolved_items)} orgs)."
        ),
        undo_payload={
            "slate_id": slate["id"],
            "title": slate["title"],
            "created_org_ids": created_org_ids,
        },
        data={"slate_id": slate["id"]},
        refresh_hints=["overview", "slates", "orgs"],
    )


def _undo_propose_grant_slate(undo_payload: dict[str, Any], ctx: GivingProposalContext) -> ProposalApplyResult:
    slate_id = str(undo_payload.get("slate_id") or "").strip()
    title = str(undo_payload.get("title") or "draft slate")
    if slate_id:
        ctx.db.delete_slate(ctx.user_id, slate_id)
    for oid in undo_payload.get("created_org_ids") or []:
        if oid:
            ctx.db.delete_org(ctx.user_id, str(oid))
    return ProposalApplyResult(
        summary=f"Removed draft slate '{title}'.",
        data={"slate_id": slate_id},
        refresh_hints=["overview", "slates", "orgs"],
    )


def _apply_update_cause_targets(
    payload: UpdateCauseTargetsPayload, ctx: GivingProposalContext
) -> ProposalApplyResult:
    snapshot = ctx.db.snapshot_causes_and_assignments(ctx.user_id)
    causes = ctx.db.list_causes(ctx.user_id)
    cause_by_slug = {c["slug"]: c["id"] for c in causes}

    updated_cnt = 0
    deleted_cnt = 0
    assigned_cnt = 0
    for c_item in payload.causes or []:
        if not isinstance(c_item, dict):
            continue
        slug = str(c_item.get("slug") or "").strip()
        if slug in cause_by_slug:
            upd: dict[str, Any] = {}
            if c_item.get("target_pct") is not None:
                upd["target_pct"] = float(c_item["target_pct"])
            if c_item.get("name"):
                upd["name"] = str(c_item["name"])
            if c_item.get("color"):
                upd["color"] = str(c_item["color"])
            if c_item.get("description") is not None:
                upd["description"] = str(c_item["description"])
            ctx.db.update_cause(ctx.user_id, cause_by_slug[slug], upd)
            updated_cnt += 1
        elif c_item.get("name"):
            color = str(c_item.get("color") or _CAUSE_PALETTE[len(cause_by_slug) % len(_CAUSE_PALETTE)])
            created = ctx.db.create_cause(
                ctx.user_id,
                name=str(c_item["name"]),
                target_pct=float(c_item.get("target_pct") or 0.0),
                color=color,
                description=str(c_item.get("description") or ""),
                slug=slug,
            )
            cause_by_slug[created["slug"]] = created["id"]
            updated_cnt += 1

    for del_slug in payload.delete_slugs or []:
        ds = str(del_slug or "").strip()
        if ds and ds in cause_by_slug and ctx.db.delete_cause(ctx.user_id, cause_by_slug[ds]):
            cause_by_slug.pop(ds, None)
            deleted_cnt += 1

    if payload.assignments:
        all_orgs = ctx.db.list_orgs(ctx.user_id)
        org_by_key = {o["canonical_key"]: o["id"] for o in all_orgs}
        for a in payload.assignments:
            if not isinstance(a, dict):
                continue
            oid = str(a.get("org_id") or "").strip()
            if not oid and a.get("org_name"):
                oid = org_by_key.get(normalize_org_key(str(a["org_name"])), "")
            slug = str(a.get("cause_slug") or "").strip()
            if oid and slug in cause_by_slug:
                if ctx.db.update_org(ctx.user_id, oid, {"cause_bucket_id": cause_by_slug[slug]}):
                    assigned_cnt += 1

    parts = [f"Updated {updated_cnt} cause bucket(s)"]
    if deleted_cnt:
        parts.append(f"removed {deleted_cnt}")
    if assigned_cnt:
        parts.append(f"assigned {assigned_cnt} org(s)")
    return ProposalApplyResult(
        summary=", ".join(parts) + ".",
        undo_payload={"snapshot": snapshot},
        data={"updated": updated_cnt, "deleted": deleted_cnt, "assigned": assigned_cnt},
        refresh_hints=["overview", "causes", "orgs"],
    )


def _apply_assign_org_causes(payload: AssignOrgCausesPayload, ctx: GivingProposalContext) -> ProposalApplyResult:
    snapshot = ctx.db.snapshot_causes_and_assignments(ctx.user_id)
    causes = ctx.db.list_causes(ctx.user_id)
    cause_by_slug = {c["slug"]: c["id"] for c in causes}
    all_orgs = ctx.db.list_orgs(ctx.user_id)
    org_by_key = {o["canonical_key"]: o["id"] for o in all_orgs}

    cnt = 0
    for a in payload.assignments or []:
        if not isinstance(a, dict):
            continue
        oid = str(a.get("org_id") or "").strip()
        if not oid and a.get("org_name"):
            oid = org_by_key.get(normalize_org_key(str(a["org_name"])), "")
        slug = str(a.get("cause_slug") or "").strip()
        if slug and slug not in cause_by_slug and a.get("cause_name"):
            created = ctx.db.create_cause(ctx.user_id, name=str(a["cause_name"]), target_pct=0.0, slug=slug)
            cause_by_slug[created["slug"]] = created["id"]
        if oid and slug in cause_by_slug:
            if ctx.db.update_org(ctx.user_id, oid, {"cause_bucket_id": cause_by_slug[slug]}):
                cnt += 1
    return ProposalApplyResult(
        summary=f"Assigned cause bucket for {cnt} organization(s).",
        undo_payload={"snapshot": snapshot},
        data={"assigned": cnt},
        refresh_hints=["overview", "causes", "orgs"],
    )


def _undo_causes_snapshot(undo_payload: dict[str, Any], ctx: GivingProposalContext) -> ProposalApplyResult:
    snapshot = undo_payload.get("snapshot")
    if not isinstance(snapshot, dict):
        raise ProposalError("Cause snapshot missing from undo payload.", status_code=400)
    ctx.db.restore_causes_and_assignments(ctx.user_id, snapshot)
    return ProposalApplyResult(
        summary="Restored previous cause buckets and organization assignments.",
        refresh_hints=["overview", "causes", "orgs"],
    )


def _apply_update_giving_thesis(
    payload: UpdateGivingThesisPayload, ctx: GivingProposalContext
) -> ProposalApplyResult:
    cur = ctx.db.get_user_settings(ctx.user_id)
    previous = {
        "thesis_notes": cur.get("thesis_notes", ""),
        "annual_giving_target_usd": float(cur.get("annual_giving_target_usd") or 0.0),
    }
    mode = (payload.mode or "append").strip().lower()
    new_txt = (payload.thesis_notes or "").strip()
    upd: dict[str, Any] = {}
    if new_txt:
        if mode == "replace" or not (cur.get("thesis_notes") or "").strip():
            upd["thesis_notes"] = new_txt
        else:
            upd["thesis_notes"] = cur["thesis_notes"].rstrip() + "\n" + new_txt
    if payload.annual_giving_target_usd is not None:
        upd["annual_giving_target_usd"] = max(0.0, float(payload.annual_giving_target_usd))
    ctx.db.update_user_settings(ctx.user_id, upd)
    return ProposalApplyResult(
        summary="Updated Giving Thesis & targets.",
        undo_payload={"previous": previous},
        refresh_hints=["overview", "settings"],
    )


def _undo_update_giving_thesis(undo_payload: dict[str, Any], ctx: GivingProposalContext) -> ProposalApplyResult:
    previous = undo_payload.get("previous")
    if not isinstance(previous, dict):
        raise ProposalError("Previous thesis snapshot missing.", status_code=400)
    ctx.db.update_user_settings(
        ctx.user_id,
        {
            "thesis_notes": str(previous.get("thesis_notes") or ""),
            "annual_giving_target_usd": float(previous.get("annual_giving_target_usd") or 0.0),
        },
    )
    return ProposalApplyResult(
        summary="Restored previous Giving Thesis & targets.",
        refresh_hints=["overview", "settings"],
    )


def build_proposal_registry(*, undo_window_seconds: float = 10.0) -> ProposalRegistry:
    """Create the canonical Giving Planner ProposalRegistry with 10-second compensating Undo."""
    registry = ProposalRegistry(
        app_key="giving",
        fence_tag=PROPOSAL_FENCE_TAG,
        undo_window_seconds=undo_window_seconds,
    )

    registry.register(
        "upsert_org_audit",
        schema=UpsertOrgAuditPayload,
        description="Save a 5-axis charity effectiveness audit scorecard and verdict.",
        apply_fn=_apply_upsert_org_audit,
        undo_fn=_undo_upsert_org_audit,
        risk="low",
        refresh_hints=("overview", "orgs", "org_detail"),
    )
    registry.register(
        "add_candidate_org",
        schema=AddCandidateOrgPayload,
        description="Add or update a vetted candidate charity in the organization roster.",
        apply_fn=_apply_add_candidate_org,
        undo_fn=_undo_add_candidate_org,
        risk="low",
        refresh_hints=("overview", "orgs"),
    )
    registry.register(
        "propose_grant_slate",
        schema=ProposeGrantSlatePayload,
        description="Create a draft grant slate with dollar allocations across charities.",
        apply_fn=_apply_propose_grant_slate,
        undo_fn=_undo_propose_grant_slate,
        risk="low",
        refresh_hints=("overview", "slates", "orgs"),
    )
    registry.register(
        "update_cause_targets",
        schema=UpdateCauseTargetsPayload,
        description="Update/create/prune cause buckets and assign organizations atomically.",
        apply_fn=_apply_update_cause_targets,
        undo_fn=_undo_causes_snapshot,
        risk="medium",
        refresh_hints=("overview", "causes", "orgs"),
    )
    registry.register(
        "assign_org_causes",
        schema=AssignOrgCausesPayload,
        description="Assign one or more charities to cause buckets.",
        apply_fn=_apply_assign_org_causes,
        undo_fn=_undo_causes_snapshot,
        risk="low",
        refresh_hints=("overview", "causes", "orgs"),
    )
    registry.register(
        "update_giving_thesis",
        schema=UpdateGivingThesisPayload,
        description="Append or replace Giving Thesis notes and optional annual target.",
        apply_fn=_apply_update_giving_thesis,
        undo_fn=_undo_update_giving_thesis,
        risk="low",
        refresh_hints=("overview", "settings"),
    )
    return registry
