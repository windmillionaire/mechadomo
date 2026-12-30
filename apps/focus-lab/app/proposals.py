"""Canonical Proposal Envelope v1 registry and 10s compensating Undo handlers for Focus Lab."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.catalog import CATALOG_BY_KEY, normalize_effort
from app.db import FocusDB, slugify_tag
from toolbox_core.proposals import ProposalApplyResult, ProposalEnvelope, ProposalError, ProposalRegistry

PROPOSAL_FENCE_TAG = "focus-proposal"

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _clean_date(raw: str | None, fallback: str) -> str:
    val = (raw or "").strip()[:10]
    if val and _DATE_RE.match(val):
        try:
            date.fromisoformat(val)
            return val
        except ValueError:
            pass
    return fallback


@dataclass
class FocusProposalContext:
    user_id: str
    db: FocusDB
    today_str: str
    fallback_title: str = ""
    fallback_summary: str = ""


class StartExperimentPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    catalog_key: str = ""
    title: str = ""
    rule_text: str = ""
    why_it_helps: str = ""
    goal: str = "custom"
    effort: str = ""
    lift: str = ""
    start_date: str = ""
    target_days: int = 7


class AddContextTagPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    tags: list[Any] | None = None
    label: str = ""
    tag: str = ""
    slug: str = ""
    category: str = "context"


class ManageTagsPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    add: list[Any] = Field(default_factory=list)
    tags: list[Any] = Field(default_factory=list)
    rename: list[Any] = Field(default_factory=list)
    merge: list[Any] = Field(default_factory=list)
    remove: list[Any] = Field(default_factory=list)


class UpdateFacetsPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    facets: dict[str, Any] = Field(default_factory=dict)
    show_meds: bool | None = None
    continuity: str = "mapped"
    value_maps: dict[str, Any] | None = None


class AddCatalogIdeaPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    key: str = ""
    title: str = ""
    rule_text: str = ""
    why_it_helps: str = ""
    goal: str = "custom"
    effort: str = ""
    lift: str = ""
    target_days: int = 7


class TransitionExperimentPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    experiment_id: str = Field(min_length=1)
    verdict_note: str = ""


def _apply_start_experiment(
    payload: StartExperimentPayload,
    ctx: FocusProposalContext,
) -> ProposalApplyResult:
    uid = ctx.user_id
    ckey = str(payload.catalog_key or "").strip()
    tpl: dict[str, Any] = CATALOG_BY_KEY.get(ckey) or next(
        (i for i in ctx.db.list_custom_ideas(uid) if i["key"] == ckey),
        {},
    )
    title = str(payload.title or tpl.get("title") or ctx.fallback_title).strip()
    if not title:
        raise ProposalError("Experiment title is required.", status_code=400)
    exp = ctx.db.create_experiment(
        uid,
        {
            "catalog_key": ckey if tpl else "",
            "title": title,
            "rule_text": str(payload.rule_text or tpl.get("rule_text") or ctx.fallback_summary or title),
            "why_it_helps": str(payload.why_it_helps or tpl.get("why_it_helps") or ""),
            "goal": str(payload.goal or tpl.get("goal") or "custom"),
            "effort": normalize_effort(payload.effort or payload.lift or tpl.get("effort") or "low"),
            "start_date": _clean_date(payload.start_date, ctx.today_str),
            "target_days": int(payload.target_days or 7),
        },
    )
    return ProposalApplyResult(
        summary=f'Started experiment "{exp["title"]}".',
        undo_payload={"experiment_id": exp["id"], "title": exp["title"]},
        data={"experiment": exp},
        refresh_hints=["dashboard", "experiments", "catalog"],
    )


def _undo_start_experiment(
    undo_payload: dict[str, Any],
    ctx: FocusProposalContext,
) -> ProposalApplyResult:
    eid = str(undo_payload.get("experiment_id") or "").strip()
    if not eid:
        raise ProposalError("Undo snapshot is missing experiment_id.", status_code=400)
    deleted = ctx.db.delete_experiment(ctx.user_id, eid)
    title = str(undo_payload.get("title") or "experiment")
    return ProposalApplyResult(
        summary=f'Removed experiment "{title}".' if deleted else f'"{title}" was already removed.',
        data={"deleted": deleted, "experiment_id": eid},
        refresh_hints=["dashboard", "experiments", "catalog"],
    )


def _apply_add_context_tag(
    payload: AddContextTagPayload,
    ctx: FocusProposalContext,
) -> ProposalApplyResult:
    uid = ctx.user_id
    raw = payload.model_dump()
    raw_tags = raw.get("tags")
    raw_list: list[Any] = raw_tags if isinstance(raw_tags, list) else [raw]
    snapshot = ctx.db.snapshot_tags_state(uid, include_entries=False)
    added_tags: list[dict[str, Any]] = []
    for item in raw_list:
        if isinstance(item, str):
            lbl, slg, cat = item, "", "context"
        elif isinstance(item, dict):
            lbl = str(item.get("label") or item.get("tag") or item.get("slug") or ctx.fallback_title)
            slg = str(item.get("slug") or "")
            cat = str(item.get("category") or "context")
        else:
            continue
        if lbl.strip():
            added_tags.append(
                ctx.db.add_user_tag(uid, label=lbl, slug=slg, category=cat, source="advisor")
            )
    if not added_tags:
        raise ProposalError("No valid tag found in proposal.", status_code=400)
    labels = ", ".join(t["label"] for t in added_tags)
    return ProposalApplyResult(
        summary=f"Added tag: {labels}." if len(added_tags) == 1 else f"Added tags: {labels}.",
        undo_payload={"snapshot": snapshot},
        data={"tags": added_tags},
        refresh_hints=["dashboard", "tags"],
    )


def _apply_manage_tags(
    payload: ManageTagsPayload,
    ctx: FocusProposalContext,
) -> ProposalApplyResult:
    uid = ctx.user_id
    raw = payload.model_dump()
    snapshot = ctx.db.snapshot_tags_state(uid, include_entries=True)

    added: list[dict[str, Any]] = []
    renamed: list[dict[str, Any]] = []
    merged: list[dict[str, Any]] = []
    removed: list[str] = []

    for item in raw.get("add") or raw.get("tags") or []:
        if isinstance(item, str):
            lbl, slg, cat = item, "", "context"
        elif isinstance(item, dict):
            lbl = str(item.get("label") or item.get("tag") or item.get("slug") or "")
            slg = str(item.get("slug") or "")
            cat = str(item.get("category") or "context")
        else:
            continue
        if lbl.strip():
            added.append(ctx.db.add_user_tag(uid, label=lbl, slug=slg, category=cat, source="advisor"))

    for item in raw.get("rename") or []:
        if not isinstance(item, dict):
            continue
        old_s = str(item.get("from_slug") or item.get("from") or item.get("old_slug") or "").strip()
        new_l = str(item.get("to_label") or item.get("to") or item.get("label") or "").strip()
        cat = item.get("category")
        if old_s and new_l:
            try:
                upd = ctx.db.rename_user_tag(uid, old_s, new_l, category=cat)
                if upd:
                    renamed.append(upd)
            except ValueError:
                pass

    for item in raw.get("merge") or []:
        if not isinstance(item, dict):
            continue
        into_slug = slugify_tag(str(item.get("into_slug") or item.get("into") or ""))
        into_label = str(item.get("into_label") or "").strip()
        raw_from = item.get("from_slugs") or item.get("from") or []
        from_slugs = [
            s
            for s in (slugify_tag(str(x)) for x in (raw_from if isinstance(raw_from, list) else [raw_from]))
            if s
        ]
        if not into_slug and into_label:
            into_slug = slugify_tag(into_label)
        if not into_slug or not from_slugs:
            continue
        existing = {t["slug"]: t for t in ctx.db.list_user_tags(uid, include_inactive=True)}
        target_label = into_label or str((existing.get(into_slug) or {}).get("label") or into_slug)
        try:
            if into_slug in existing:
                target = ctx.db.rename_user_tag(uid, into_slug, target_label, category=item.get("category"))
            else:
                target = ctx.db.add_user_tag(
                    uid,
                    label=target_label,
                    slug=into_slug,
                    category=str(item.get("category") or "context"),
                    source="advisor",
                )
        except ValueError:
            continue
        if not target:
            continue
        folded: list[str] = []
        for src in from_slugs:
            if src == target["slug"]:
                continue
            try:
                if ctx.db.rename_user_tag(uid, src, target["label"]):
                    folded.append(src)
            except ValueError:
                pass
        if folded:
            merged.append({"into": target, "from_slugs": folded})

    for item in raw.get("remove") or []:
        slg = (
            item
            if isinstance(item, str)
            else (str(item.get("slug") or item.get("label") or "") if isinstance(item, dict) else "")
        )
        if slg.strip() and ctx.db.remove_user_tag(uid, slg):
            removed.append(slg.strip())

    if not (added or renamed or merged or removed):
        raise ProposalError("No valid tag changes found in proposal.", status_code=400)

    parts: list[str] = []
    if added:
        parts.append(f"added {len(added)}")
    if renamed:
        parts.append(f"renamed {len(renamed)}")
    if merged:
        parts.append(f"merged {len(merged)}")
    if removed:
        parts.append(f"removed {len(removed)}")
    return ProposalApplyResult(
        summary=f"Updated tags ({', '.join(parts)}).",
        undo_payload={"snapshot": snapshot},
        data={"added": added, "renamed": renamed, "merged": merged, "removed": removed},
        refresh_hints=["dashboard", "tags"],
    )


def _undo_tags_mutation(
    undo_payload: dict[str, Any],
    ctx: FocusProposalContext,
) -> ProposalApplyResult:
    snapshot = undo_payload.get("snapshot")
    if not isinstance(snapshot, dict):
        raise ProposalError("Undo snapshot is missing tags state.", status_code=400)
    ctx.db.restore_tags_state(ctx.user_id, snapshot)
    return ProposalApplyResult(
        summary="Restored previous tags.",
        data={"restored": True},
        refresh_hints=["dashboard", "tags"],
    )


def _apply_update_facets(
    payload: UpdateFacetsPayload,
    ctx: FocusProposalContext,
) -> ProposalApplyResult:
    raw = payload.model_dump(exclude_unset=True)
    value_maps = payload.value_maps if isinstance(payload.value_maps, dict) else None
    snapshot = ctx.db.snapshot_facets_state(ctx.user_id, include_entries=bool(value_maps))
    updated_cfg = ctx.db.update_facet_config(
        ctx.user_id,
        raw,
        continuity=str(payload.continuity or "mapped"),
        value_maps=value_maps,
    )
    return ProposalApplyResult(
        summary="Updated button bars.",
        undo_payload={"snapshot": snapshot},
        data={"facet_config": updated_cfg},
        refresh_hints=["dashboard", "facets"],
    )


def _undo_update_facets(
    undo_payload: dict[str, Any],
    ctx: FocusProposalContext,
) -> ProposalApplyResult:
    snapshot = undo_payload.get("snapshot")
    if not isinstance(snapshot, dict):
        raise ProposalError("Undo snapshot is missing facets state.", status_code=400)
    restored = ctx.db.restore_facets_state(ctx.user_id, snapshot)
    return ProposalApplyResult(
        summary="Restored previous button bars.",
        data={"facet_config": restored},
        refresh_hints=["dashboard", "facets"],
    )


def _apply_add_catalog_idea(
    payload: AddCatalogIdeaPayload,
    ctx: FocusProposalContext,
) -> ProposalApplyResult:
    uid = ctx.user_id
    title = str(payload.title or ctx.fallback_title).strip()
    if not title:
        raise ProposalError("Idea title is required.", status_code=400)
    lookup_key = str(payload.key or title)
    previous = ctx.db.get_custom_idea_by_key(uid, lookup_key)
    idea = ctx.db.create_custom_idea(
        uid,
        {
            "key": str(payload.key or ""),
            "title": title,
            "rule_text": str(payload.rule_text or ctx.fallback_summary or title),
            "why_it_helps": str(payload.why_it_helps or ""),
            "goal": str(payload.goal or "custom"),
            "effort": normalize_effort(payload.effort or payload.lift or "low"),
            "target_days": int(payload.target_days or 7),
            "source": "advisor",
        },
    )
    undo_payload: dict[str, Any]
    if previous is None:
        undo_payload = {"mode": "delete", "idea_id": idea["id"], "title": idea["title"]}
    else:
        undo_payload = {"mode": "restore", "idea_id": previous["id"], "previous": previous}
    return ProposalApplyResult(
        summary=f'Saved idea "{idea["title"]}" to Lab deck.',
        undo_payload=undo_payload,
        data={"idea": idea},
        refresh_hints=["catalog"],
    )


def _undo_add_catalog_idea(
    undo_payload: dict[str, Any],
    ctx: FocusProposalContext,
) -> ProposalApplyResult:
    mode = str(undo_payload.get("mode") or "").strip().lower()
    if mode == "delete":
        iid = str(undo_payload.get("idea_id") or "").strip()
        deleted = ctx.db.delete_custom_idea(ctx.user_id, iid) if iid else False
        title = str(undo_payload.get("title") or "idea")
        return ProposalApplyResult(
            summary=f'Removed idea "{title}".' if deleted else f'"{title}" was already removed.',
            data={"deleted": deleted, "idea_id": iid},
            refresh_hints=["catalog"],
        )
    if mode == "restore":
        previous = undo_payload.get("previous")
        if not isinstance(previous, dict):
            raise ProposalError("Undo snapshot is missing previous idea state.", status_code=400)
        restored = ctx.db.restore_custom_idea_snapshot(ctx.user_id, previous)
        if not restored:
            raise ProposalError("Could not restore previous Lab idea.", status_code=404)
        return ProposalApplyResult(
            summary=f'Restored idea "{restored["title"]}".',
            data={"idea": restored},
            refresh_hints=["catalog"],
        )
    raise ProposalError(f"Unsupported idea undo mode: {mode!r}", status_code=400)


def _apply_transition_experiment(
    payload: TransitionExperimentPayload,
    ctx: FocusProposalContext,
    *,
    target_status: str,
    label: str,
) -> ProposalApplyResult:
    uid = ctx.user_id
    eid = str(payload.experiment_id or "").strip()
    previous = ctx.db.get_experiment(uid, eid)
    if not previous:
        raise ProposalError("Target experiment not found.", status_code=404)
    updated = ctx.db.update_experiment(
        uid,
        eid,
        {
            "status": target_status,
            "verdict_note": str(payload.verdict_note or ctx.fallback_summary or ""),
        },
    )
    if not updated:
        raise ProposalError("Target experiment not found.", status_code=404)
    return ProposalApplyResult(
        summary=f'{label} "{updated["title"]}".',
        undo_payload={"experiment_id": eid, "previous": previous},
        data={"experiment": updated},
        refresh_hints=["dashboard", "experiments"],
    )


def _undo_transition_experiment(
    undo_payload: dict[str, Any],
    ctx: FocusProposalContext,
) -> ProposalApplyResult:
    eid = str(undo_payload.get("experiment_id") or "").strip()
    previous = undo_payload.get("previous")
    if not eid or not isinstance(previous, dict):
        raise ProposalError("Undo snapshot is missing previous experiment state.", status_code=400)
    restored = ctx.db.restore_experiment_snapshot(ctx.user_id, eid, previous)
    if not restored:
        raise ProposalError("Could not restore previous experiment state.", status_code=404)
    return ProposalApplyResult(
        summary=f'Restored "{restored["title"]}" to previous state.',
        data={"experiment": restored},
        refresh_hints=["dashboard", "experiments"],
    )


class FocusProposalRegistry(ProposalRegistry):
    """ProposalRegistry injecting per-proposal title/summary fallbacks and legacy count/result keys."""

    @staticmethod
    def _bind_ctx(proposal: Mapping[str, Any] | ProposalEnvelope, context: Any) -> Any:
        if not isinstance(context, FocusProposalContext):
            return context
        if isinstance(proposal, Mapping):
            title = str(proposal.get("title") or "")
            summary = str(proposal.get("summary") or "")
        else:
            title = str(proposal.title or "")
            summary = str(proposal.summary or "")
        if context.fallback_title and context.fallback_summary:
            return context
        return FocusProposalContext(
            user_id=context.user_id,
            db=context.db,
            today_str=context.today_str,
            fallback_title=context.fallback_title or title,
            fallback_summary=context.fallback_summary or summary,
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
        if isinstance(res.get("proposal"), dict):
            res["proposal"].setdefault("action_type", res["proposal"].get("action", ""))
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
        res["applied_count"] = len(res.get("applied") or [])
        res["failed_count"] = len(res.get("failed") or [])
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
    """Create the canonical Focus Lab ProposalRegistry with 10-second compensating Undo."""
    registry = FocusProposalRegistry(
        app_key="focus",
        fence_tag=PROPOSAL_FENCE_TAG,
        undo_window_seconds=undo_window_seconds,
    )

    registry.register(
        "start_experiment",
        schema=StartExperimentPayload,
        description="Start a new 7-day behavioral experiment.",
        apply_fn=_apply_start_experiment,
        undo_fn=_undo_start_experiment,
        risk="low",
        refresh_hints=("dashboard", "experiments", "catalog"),
    )
    registry.register(
        "add_context_tag",
        schema=AddContextTagPayload,
        description="Add one or more 1-tap context or feel tags.",
        apply_fn=_apply_add_context_tag,
        undo_fn=_undo_tags_mutation,
        risk="low",
        refresh_hints=("dashboard", "tags"),
    )
    registry.register(
        "manage_tags",
        schema=ManageTagsPayload,
        description="Add, rename, merge, or remove tags (retagging past entries on rename/merge).",
        apply_fn=_apply_manage_tags,
        undo_fn=_undo_tags_mutation,
        risk="low",
        refresh_hints=("dashboard", "tags"),
    )
    registry.register(
        "update_facets",
        schema=UpdateFacetsPayload,
        description="Customize the 1-3 button bars (labels, options, visibility, continuity).",
        apply_fn=_apply_update_facets,
        undo_fn=_undo_update_facets,
        risk="low",
        refresh_hints=("dashboard", "facets"),
    )
    registry.register(
        "add_catalog_idea",
        schema=AddCatalogIdeaPayload,
        description="Save a custom experiment idea to the Lab deck for later.",
        apply_fn=_apply_add_catalog_idea,
        undo_fn=_undo_add_catalog_idea,
        risk="low",
        refresh_hints=("catalog",),
    )
    registry.register(
        "graduate_experiment",
        schema=TransitionExperimentPayload,
        description="Promote an active experiment into Habits.",
        apply_fn=lambda payload, ctx: _apply_transition_experiment(
            payload, ctx, target_status="playbook", label="Moved to Habits"
        ),
        undo_fn=_undo_transition_experiment,
        risk="low",
        refresh_hints=("dashboard", "experiments"),
    )
    registry.register(
        "shelve_experiment",
        schema=TransitionExperimentPayload,
        description="Pause an experiment to revisit later.",
        apply_fn=lambda payload, ctx: _apply_transition_experiment(
            payload, ctx, target_status="shelved", label="Paused"
        ),
        undo_fn=_undo_transition_experiment,
        risk="low",
        refresh_hints=("dashboard", "experiments"),
    )
    registry.register(
        "archive_experiment",
        schema=TransitionExperimentPayload,
        description="Archive an experiment permanently.",
        apply_fn=lambda payload, ctx: _apply_transition_experiment(
            payload, ctx, target_status="archived", label="Archived"
        ),
        undo_fn=_undo_transition_experiment,
        risk="low",
        refresh_hints=("dashboard", "experiments"),
    )

    return registry
