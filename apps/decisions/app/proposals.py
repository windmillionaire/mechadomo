"""Canonical Proposal Envelope v1 registry and 10s compensating Undo handlers for Decisions."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from functools import wraps
from typing import Any

from app.analytics import evaluate_decision
from app.db import DEFAULT_MODE, DecisionsDB
from toolbox_core.proposals import ProposalApplyResult, ProposalEnvelope, ProposalError, ProposalRegistry

PROPOSAL_FENCE_TAG = "decisions-proposal"
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass
class DecisionsProposalContext:
    user_id: str
    db: DecisionsDB
    default_decision_id: str = ""


def _validate_date(raw: str | None, fallback: str = "") -> str:
    val = (raw or "").strip()[:10]
    if val and _DATE_RE.match(val):
        try:
            date.fromisoformat(val)
            return val
        except ValueError:
            pass
    return fallback


def _norm_label(raw: Any) -> str:
    return " ".join(str(raw or "").split()).casefold()


def _resolve_board_id(
    items: list[dict[str, Any]],
    ref: Any,
    *,
    id_key: str,
    name_keys: tuple[str, ...],
    item_name_field: str,
) -> str:
    by_id = {str(it["id"]): it for it in items}
    if isinstance(ref, str):
        candidates_id: list[Any] = [ref]
        candidates_name: list[Any] = [ref]
    elif isinstance(ref, dict):
        candidates_id = [ref.get(id_key), ref.get("id")]
        candidates_name = [ref.get(k) for k in name_keys]
    else:
        return ""
    for cand in candidates_id:
        cid = str(cand or "").strip()
        if cid and cid in by_id:
            return cid
    for cand in candidates_name:
        want = _norm_label(cand)
        if not want:
            continue
        for it in items:
            if _norm_label(it.get(item_name_field)) == want:
                return str(it["id"])
    return ""


def _resolve_criterion_id(bundle: dict[str, Any], ref: Any) -> str:
    return _resolve_board_id(
        bundle.get("criteria") or [],
        ref,
        id_key="criterion_id",
        name_keys=("criterion_name", "current_name"),
        item_name_field="name",
    )


def _resolve_option_id(bundle: dict[str, Any], ref: Any) -> str:
    return _resolve_board_id(
        bundle.get("options") or [],
        ref,
        id_key="option_id",
        name_keys=("option_title",),
        item_name_field="title",
    )


def _resolve_parked_id(bundle: dict[str, Any], ref: Any) -> str:
    return _resolve_board_id(
        bundle.get("parked") or [],
        ref,
        id_key="parked_id",
        name_keys=("match_text", "current_text"),
        item_name_field="text",
    )


def _require_decision(ctx: DecisionsProposalContext, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    dec_id = str(payload.get("decision_id") or ctx.default_decision_id or "").strip()
    if not dec_id:
        raise ProposalError("Proposal missing target decision_id.", status_code=400)
    bundle = ctx.db.get_decision_bundle(ctx.user_id, dec_id)
    if not bundle:
        raise ProposalError("Target decision not found.", status_code=404)
    return dec_id, bundle


def _revision(bundle: dict[str, Any]) -> str:
    # Child edits can happen within the same second. Compare the full content,
    # excluding the parent timestamp refreshed even by a successful restore.
    content = {key: value for key, value in bundle.items() if key != "updated_at"}
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def _guarded_apply(fn: Callable) -> Callable:
    @wraps(fn)
    def apply(payload: dict[str, Any], ctx: DecisionsProposalContext) -> ProposalApplyResult:
        with ctx.db.transaction():
            result = fn(payload, ctx)
            if result.undo_payload is not None:
                result.undo_payload["expected_revision"] = _revision(result.data["decision"])
            return result

    return apply


def _undo_restore_decision(undo_payload: dict[str, Any], ctx: DecisionsProposalContext) -> ProposalApplyResult:
    mode = str(undo_payload.get("mode") or "").strip().lower()
    dec_id = str(undo_payload.get("decision_id") or "").strip()
    if not dec_id:
        raise ProposalError("Undo snapshot is missing decision_id.", status_code=400)

    with ctx.db.transaction():
        current = ctx.db.get_decision_bundle(ctx.user_id, dec_id)
        if not current or undo_payload.get("expected_revision") != _revision(current):
            raise ProposalError("This decision has changed. Undo would remove later edits.", status_code=409)
        return _restore_revision(mode, dec_id, undo_payload, ctx)


def _restore_revision(
    mode: str, dec_id: str, undo_payload: dict[str, Any], ctx: DecisionsProposalContext,
) -> ProposalApplyResult:
    if mode == "delete_decision":
        deleted = ctx.db.delete_decision(ctx.user_id, dec_id)
        title = str(undo_payload.get("title") or "decision")
        return ProposalApplyResult(
            summary=f'Removed "{title}".' if deleted else f'"{title}" was already removed.',
            data={"deleted": deleted, "decision_id": dec_id, "deleted_decision_id": dec_id},
            refresh_hints=["decisions"],
        )

    if mode == "restore_bundle":
        snapshot = undo_payload.get("snapshot")
        if not isinstance(snapshot, dict):
            raise ProposalError("Undo snapshot is missing previous decision state.", status_code=400)
        restored = ctx.db.restore_decision_full_state(ctx.user_id, dec_id, snapshot)
        if restored is None:
            raise ProposalError("Could not restore previous decision state.", status_code=404)
        return ProposalApplyResult(
            summary=f'Restored "{restored["title"]}" to its previous state.',
            data={
                "decision_id": dec_id,
                "decision": restored,
                "analysis": evaluate_decision(restored),
            },
            refresh_hints=["decision", "decisions"],
        )

    raise ProposalError(f"Unsupported undo mode: {mode!r}", status_code=400)


@_guarded_apply
def _apply_create_decision(payload: dict[str, Any], ctx: DecisionsProposalContext) -> ProposalApplyResult:
    raw_title = str(payload.get("title") or "").strip()
    raw_cq = str(payload.get("core_question") or "").strip()
    raw_dump = str(payload.get("brain_dump") or "").strip()
    eff_title = raw_title or raw_cq or "Untitled decision"
    eff_dump = raw_dump
    if raw_cq and raw_cq.lower() != eff_title.lower() and raw_cq not in eff_dump:
        eff_dump = f"{raw_cq}\n\n{eff_dump}" if eff_dump else raw_cq
    bundle = ctx.db.create_decision(
        ctx.user_id,
        title=eff_title,
        mode=str(payload.get("mode") or DEFAULT_MODE),
        brain_dump=eff_dump,
        core_question="",
        reversibility=str(payload.get("reversibility") or "two_way"),
        deadline=str(payload.get("deadline") or ""),
        good_enough_bar=str(payload.get("good_enough_bar") or ""),
        out_of_scope=str(payload.get("out_of_scope") or ""),
        options=payload.get("options") if isinstance(payload.get("options"), list) else [],
        criteria=payload.get("criteria") if isinstance(payload.get("criteria"), list) else [],
        parked=payload.get("parked") if isinstance(payload.get("parked"), list) else [],
    )
    return ProposalApplyResult(
        summary=f'Created decision "{bundle["title"]}".',
        undo_payload={"mode": "delete_decision", "decision_id": bundle["id"], "title": bundle["title"]},
        data={"decision_id": bundle["id"], "decision": bundle, "analysis": evaluate_decision(bundle)},
        refresh_hints=["decision", "decisions"],
    )


@_guarded_apply
def _apply_update_frame(payload: dict[str, Any], ctx: DecisionsProposalContext) -> ProposalApplyResult:
    dec_id, before = _require_decision(ctx, payload)
    allowed_fields: dict[str, Any] = {
        k: payload[k]
        for k in (
            "title",
            "mode",
            "reversibility",
            "deadline",
            "good_enough_bar",
            "out_of_scope",
            "brain_dump",
        )
        if k in payload
    }
    raw_cq = str(payload.get("core_question") or "").strip()
    if raw_cq:
        eff_title = str(allowed_fields.get("title") or "").strip()
        if not eff_title:
            allowed_fields["title"] = raw_cq[:160]
        elif raw_cq.lower() != eff_title.lower():
            base_dump = str(
                allowed_fields["brain_dump"] if "brain_dump" in allowed_fields else before.get("brain_dump") or ""
            ).strip()
            if raw_cq not in base_dump:
                allowed_fields["brain_dump"] = f"{raw_cq}\n\n{base_dump}" if base_dump else raw_cq
        allowed_fields["core_question"] = ""
    elif "title" in allowed_fields:
        allowed_fields["core_question"] = ""
    bundle = ctx.db.update_decision(ctx.user_id, dec_id, allowed_fields)
    if not bundle:
        raise ProposalError("Target decision not found.", status_code=404)
    return ProposalApplyResult(
        summary=f'Updated framing for "{bundle["title"]}".',
        undo_payload={"mode": "restore_bundle", "decision_id": dec_id, "snapshot": before},
        data={"decision_id": bundle["id"], "decision": bundle, "analysis": evaluate_decision(bundle)},
        refresh_hints=["decision", "decisions"],
    )


@_guarded_apply
def _apply_manage_options(payload: dict[str, Any], ctx: DecisionsProposalContext) -> ProposalApplyResult:
    dec_id, before = _require_decision(ctx, payload)
    added_opts = []
    for item in payload.get("add") or []:
        if isinstance(item, str) and item.strip():
            opt = ctx.db.add_option(ctx.user_id, dec_id, title=item.strip())
            if opt:
                added_opts.append(opt)
        elif isinstance(item, dict) and str(item.get("title") or "").strip():
            opt = ctx.db.add_option(
                ctx.user_id,
                dec_id,
                title=str(item["title"]),
                summary=str(item.get("summary") or ""),
                pros=item.get("pros") if isinstance(item.get("pros"), list) else [],
                cons=item.get("cons") if isinstance(item.get("cons"), list) else [],
            )
            if opt:
                added_opts.append(opt)
    for item in payload.get("update") or []:
        if isinstance(item, dict):
            cur = ctx.db.get_decision_bundle(ctx.user_id, dec_id) or {}
            oid = _resolve_option_id(cur, item)
            if oid:
                ctx.db.update_option(ctx.user_id, dec_id, oid, item)
    for oid_raw in payload.get("eliminate") or []:
        cur = ctx.db.get_decision_bundle(ctx.user_id, dec_id) or {}
        oid = _resolve_option_id(cur, oid_raw)
        if oid:
            ctx.db.update_option(ctx.user_id, dec_id, oid, {"status": "eliminated"})
    for oid_raw in payload.get("restore") or []:
        cur = ctx.db.get_decision_bundle(ctx.user_id, dec_id) or {}
        oid = _resolve_option_id(cur, oid_raw)
        if oid:
            ctx.db.update_option(ctx.user_id, dec_id, oid, {"status": "active"})
    bundle = ctx.db.get_decision_bundle(ctx.user_id, dec_id)
    assert bundle is not None
    return ProposalApplyResult(
        summary=f'Updated options for "{bundle["title"]}".',
        undo_payload={"mode": "restore_bundle", "decision_id": dec_id, "snapshot": before},
        data={
            "decision_id": dec_id,
            "added_count": len(added_opts),
            "decision": bundle,
            "analysis": evaluate_decision(bundle),
        },
        refresh_hints=["decision", "decisions"],
    )


@_guarded_apply
def _apply_manage_criteria(payload: dict[str, Any], ctx: DecisionsProposalContext) -> ProposalApplyResult:
    dec_id, before = _require_decision(ctx, payload)
    for item in payload.get("add") or []:
        if isinstance(item, str) and item.strip():
            ctx.db.add_criterion(ctx.user_id, dec_id, name=item.strip())
        elif isinstance(item, dict) and str(item.get("name") or "").strip():
            ctx.db.add_criterion(
                ctx.user_id,
                dec_id,
                name=str(item["name"]),
                description=str(item.get("description") or ""),
                weight=int(item.get("weight") or 3),
                is_dealbreaker=bool(item.get("is_dealbreaker")),
            )
    for item in payload.get("update") or []:
        if not isinstance(item, dict):
            continue
        cur_bundle = ctx.db.get_decision_bundle(ctx.user_id, dec_id) or {}
        cid = _resolve_criterion_id(cur_bundle, item)
        if not cid:
            continue
        crit_updates = {
            k: item[k] for k in ("name", "description", "weight", "is_dealbreaker") if k in item
        }
        if crit_updates:
            ctx.db.update_criterion(ctx.user_id, dec_id, cid, crit_updates)
    for raw in payload.get("remove") or []:
        cur_bundle = ctx.db.get_decision_bundle(ctx.user_id, dec_id) or {}
        cid = _resolve_criterion_id(cur_bundle, raw)
        if cid:
            ctx.db.delete_criterion(ctx.user_id, dec_id, cid)
    bundle = ctx.db.get_decision_bundle(ctx.user_id, dec_id)
    assert bundle is not None
    return ProposalApplyResult(
        summary=f'Updated priorities for "{bundle["title"]}".',
        undo_payload={"mode": "restore_bundle", "decision_id": dec_id, "snapshot": before},
        data={"decision_id": dec_id, "decision": bundle, "analysis": evaluate_decision(bundle)},
        refresh_hints=["decision", "decisions"],
    )


@_guarded_apply
def _apply_suggest_scores(payload: dict[str, Any], ctx: DecisionsProposalContext) -> ProposalApplyResult:
    dec_id, before = _require_decision(ctx, payload)
    applied_scores = 0
    score_bundle = ctx.db.get_decision_bundle(ctx.user_id, dec_id) or {}
    for item in payload.get("scores") or []:
        if not isinstance(item, dict):
            continue
        oid = _resolve_option_id(score_bundle, item)
        cid = _resolve_criterion_id(score_bundle, item)
        if not oid or not cid:
            continue
        saved = ctx.db.upsert_score(
            ctx.user_id,
            dec_id,
            option_id=oid,
            criterion_id=cid,
            score=int(item.get("score") or 3),
            dealbreaker_failed=bool(item.get("dealbreaker_failed")),
            note=str(item.get("note") or ""),
        )
        if saved:
            applied_scores += 1
    if applied_scores == 0:
        raise ProposalError("No valid option/criterion scores matched.", status_code=400)
    bundle = ctx.db.get_decision_bundle(ctx.user_id, dec_id)
    assert bundle is not None
    return ProposalApplyResult(
        summary=f"Applied {applied_scores} suggested rating{'s' if applied_scores != 1 else ''}.",
        undo_payload={"mode": "restore_bundle", "decision_id": dec_id, "snapshot": before},
        data={
            "decision_id": dec_id,
            "applied_scores": applied_scores,
            "decision": bundle,
            "analysis": evaluate_decision(bundle),
        },
        refresh_hints=["decision", "decisions"],
    )


@_guarded_apply
def _apply_add_parked_thoughts(payload: dict[str, Any], ctx: DecisionsProposalContext) -> ProposalApplyResult:
    dec_id, before = _require_decision(ctx, payload)
    maybe_items = payload.get("items")
    raw_items: list[Any] = maybe_items if isinstance(maybe_items, list) else []
    added_parked = 0
    for item in raw_items:
        if isinstance(item, str) and item.strip():
            ctx.db.add_parked(ctx.user_id, dec_id, text=item.strip(), kind="worry")
            added_parked += 1
        elif isinstance(item, dict) and str(item.get("text") or "").strip():
            ctx.db.add_parked(
                ctx.user_id,
                dec_id,
                text=str(item["text"]),
                kind=str(item.get("kind") or "worry"),
            )
            added_parked += 1
    if added_parked == 0:
        raise ProposalError("No valid parked items found in proposal.", status_code=400)
    bundle = ctx.db.get_decision_bundle(ctx.user_id, dec_id)
    assert bundle is not None
    return ProposalApplyResult(
        summary=f"Parked {added_parked} thought{'s' if added_parked != 1 else ''} in the Worries Jar.",
        undo_payload={"mode": "restore_bundle", "decision_id": dec_id, "snapshot": before},
        data={"decision_id": dec_id, "decision": bundle, "analysis": evaluate_decision(bundle)},
        refresh_hints=["decision", "decisions"],
    )


@_guarded_apply
def _apply_manage_parked(payload: dict[str, Any], ctx: DecisionsProposalContext) -> ProposalApplyResult:
    dec_id, before = _require_decision(ctx, payload)
    changed = {"added": 0, "updated": 0, "resolved": 0, "reopened": 0, "removed": 0}
    for item in payload.get("add") or []:
        if isinstance(item, str) and item.strip():
            ctx.db.add_parked(ctx.user_id, dec_id, text=item.strip(), kind="worry")
            changed["added"] += 1
        elif isinstance(item, dict) and str(item.get("text") or "").strip():
            ctx.db.add_parked(
                ctx.user_id,
                dec_id,
                text=str(item["text"]),
                kind=str(item.get("kind") or "worry"),
            )
            changed["added"] += 1
    for item in payload.get("update") or []:
        if not isinstance(item, dict):
            continue
        pid = _resolve_parked_id(before, item)
        if pid and ctx.db.update_parked(
            ctx.user_id,
            dec_id,
            pid,
            text=str(item["text"]) if item.get("text") is not None else None,
            kind=str(item["kind"]) if item.get("kind") is not None else None,
        ):
            changed["updated"] += 1
    for key, flag in (("resolve", True), ("reopen", False)):
        for raw in payload.get(key) or []:
            pid = _resolve_parked_id(before, raw)
            if pid and ctx.db.update_parked(ctx.user_id, dec_id, pid, resolved=flag):
                changed["resolved" if flag else "reopened"] += 1
    for raw in payload.get("remove") or []:
        pid = _resolve_parked_id(before, raw)
        if pid and ctx.db.delete_parked(ctx.user_id, dec_id, pid):
            changed["removed"] += 1
    if not any(changed.values()):
        raise ProposalError("No matching parked items found in proposal.", status_code=400)
    bundle = ctx.db.get_decision_bundle(ctx.user_id, dec_id)
    assert bundle is not None
    return ProposalApplyResult(
        summary=f'Updated Worries Jar for "{bundle["title"]}".',
        undo_payload={"mode": "restore_bundle", "decision_id": dec_id, "snapshot": before},
        data={
            "decision_id": dec_id,
            "parked_changes": changed,
            "decision": bundle,
            "analysis": evaluate_decision(bundle),
        },
        refresh_hints=["decision", "decisions"],
    )


@_guarded_apply
def _apply_add_stress_test(payload: dict[str, Any], ctx: DecisionsProposalContext) -> ProposalApplyResult:
    dec_id, before = _require_decision(ctx, payload)
    stress_updates = {
        k: payload[k]
        for k in ("premortem", "mitigation", "ten_days", "ten_months", "ten_years", "info_check")
        if k in payload
    }
    bundle = ctx.db.update_decision(ctx.user_id, dec_id, {"stress_test": stress_updates})
    if not bundle:
        raise ProposalError("Target decision not found.", status_code=404)
    return ProposalApplyResult(
        summary=f'Updated stress-test notes for "{bundle["title"]}".',
        undo_payload={"mode": "restore_bundle", "decision_id": dec_id, "snapshot": before},
        data={"decision_id": dec_id, "decision": bundle, "analysis": evaluate_decision(bundle)},
        refresh_hints=["decision", "decisions"],
    )


@_guarded_apply
def _apply_draft_commitment(payload: dict[str, Any], ctx: DecisionsProposalContext) -> ProposalApplyResult:
    dec_id, before = _require_decision(ctx, payload)
    commit_updates = {
        k: payload[k]
        for k in (
            "chosen_option_id",
            "decision_reason",
            "first_step",
            "pivot_trigger",
            "confidence",
            "revisit_date",
        )
        if k in payload
    }
    if commit_updates.get("revisit_date"):
        commit_updates["revisit_date"] = _validate_date(str(commit_updates["revisit_date"]))
    bundle = ctx.db.update_decision(ctx.user_id, dec_id, commit_updates)
    if not bundle:
        raise ProposalError("Target decision not found.", status_code=404)
    return ProposalApplyResult(
        summary=f'Drafted commitment for "{bundle["title"]}".',
        undo_payload={"mode": "restore_bundle", "decision_id": dec_id, "snapshot": before},
        data={"decision_id": dec_id, "decision": bundle, "analysis": evaluate_decision(bundle)},
        refresh_hints=["decision", "decisions"],
    )


class DecisionsProposalRegistry(ProposalRegistry):
    """ProposalRegistry binding per-proposal ``decision_id`` and preserving ``result`` response keys."""

    @staticmethod
    def _bind_ctx(proposal: Mapping[str, Any] | ProposalEnvelope, context: Any) -> Any:
        if not isinstance(context, DecisionsProposalContext) or context.default_decision_id:
            return context
        if isinstance(proposal, Mapping):
            raw_meta = proposal.get("meta")
            meta: Mapping[str, Any] = raw_meta if isinstance(raw_meta, Mapping) else {}
            dec_id = str(proposal.get("decision_id") or meta.get("decision_id") or "").strip()
        else:
            dec_id = str((proposal.meta or {}).get("decision_id") or "").strip()
        if not dec_id:
            return context
        return DecisionsProposalContext(
            user_id=context.user_id,
            db=context.db,
            default_decision_id=dec_id,
        )

    def apply_one(
        self,
        proposal: Mapping[str, Any] | ProposalEnvelope,
        *,
        context: Any = None,
        now: datetime | None = None,
        raise_on_error: bool = False,
    ) -> dict[str, Any]:
        bound = self._bind_ctx(proposal, context)
        res = super().apply_one(proposal, context=bound, now=now, raise_on_error=raise_on_error)
        if res.get("ok") and isinstance(res.get("data"), dict):
            data = dict(res["data"])
            data["result"] = dict(data)
            res["data"] = data
        return res

    def apply_batch(
        self,
        proposals: Sequence[Mapping[str, Any] | ProposalEnvelope],
        *,
        context: Any = None,
        now: datetime | None = None,
        stop_on_error: bool = False,
    ) -> dict[str, Any]:
        res = super().apply_batch(proposals, context=context, now=now, stop_on_error=stop_on_error)
        latest_result: dict[str, Any] = {}
        for item in res.get("results") or []:
            if isinstance(item, Mapping) and item.get("ok") and isinstance(item.get("data"), Mapping):
                data = {k: v for k, v in item["data"].items() if k != "result"}
                if data.get("decision"):
                    latest_result = data
        res["result"] = latest_result
        return res

    def undo_applied(
        self,
        proposal: Mapping[str, Any] | ProposalEnvelope,
        *,
        context: Any = None,
        now: datetime | None = None,
        window_seconds: float | None = None,
    ) -> dict[str, Any]:
        bound = self._bind_ctx(proposal, context)
        return super().undo_applied(
            proposal,
            context=bound,
            now=now,
            window_seconds=window_seconds,
        )


def build_proposal_registry(*, undo_window_seconds: float = 10.0) -> ProposalRegistry:
    """Create the canonical Decisions ProposalRegistry with 10-second compensating Undo."""
    registry = DecisionsProposalRegistry(
        app_key="decisions",
        fence_tag=PROPOSAL_FENCE_TAG,
        undo_window_seconds=undo_window_seconds,
    )

    registry.register(
        "create_decision",
        description="Turn a brain dump or dilemma into a new structured decision with starter options, criteria, and parked worries.",
        apply_fn=_apply_create_decision,
        undo_fn=_undo_restore_decision,
        risk="low",
        refresh_hints=("decision", "decisions"),
    )
    registry.register(
        "update_frame",
        description="Refine the title, reversibility, deadline, good-enough bar, notes, or scope of an open decision.",
        apply_fn=_apply_update_frame,
        undo_fn=_undo_restore_decision,
        risk="low",
        refresh_hints=("decision", "decisions"),
    )
    registry.register(
        "manage_options",
        description="Add, update, eliminate, or restore options on the open decision.",
        apply_fn=_apply_manage_options,
        undo_fn=_undo_restore_decision,
        risk="low",
        refresh_hints=("decision", "decisions"),
    )
    registry.register(
        "manage_criteria",
        description="Add, update in place, or remove priorities/criteria on the open decision.",
        apply_fn=_apply_manage_criteria,
        undo_fn=_undo_restore_decision,
        risk="low",
        refresh_hints=("decision", "decisions"),
    )
    registry.register(
        "suggest_scores",
        description="Draft tentative 1-5 scores for option x priority pairs on the open decision.",
        apply_fn=_apply_suggest_scores,
        undo_fn=_undo_restore_decision,
        risk="low",
        refresh_hints=("decision", "decisions"),
    )
    registry.register(
        "add_parked_thoughts",
        description="Move circling worries or open unknowns into the Worries Jar.",
        apply_fn=_apply_add_parked_thoughts,
        undo_fn=_undo_restore_decision,
        risk="low",
        refresh_hints=("decision", "decisions"),
    )
    registry.register(
        "manage_parked",
        description="Resolve, reopen, update, add, or remove items in the Worries Jar.",
        apply_fn=_apply_manage_parked,
        undo_fn=_undo_restore_decision,
        risk="low",
        refresh_hints=("decision", "decisions"),
    )
    registry.register(
        "add_stress_test",
        description="Add premortem, mitigation, or 15-minute info check notes.",
        apply_fn=_apply_add_stress_test,
        undo_fn=_undo_restore_decision,
        risk="low",
        refresh_hints=("decision", "decisions"),
    )
    registry.register(
        "draft_commitment",
        description="Draft the chosen option, 1-sentence reason, tiny first step, and revisit date.",
        apply_fn=_apply_draft_commitment,
        undo_fn=_undo_restore_decision,
        risk="low",
        refresh_hints=("decision", "decisions"),
    )

    return registry
