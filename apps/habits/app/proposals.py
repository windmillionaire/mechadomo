"""Canonical Proposal Envelope v1 registry and 10s compensating Undo handlers for Habits."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.catalog import CATALOG_BY_KEY, normalize_effort
from app.db import VALID_REMINDER_TARGET_TYPES, FocusDB, slugify_tag
from app.presets import normalize_metric
from toolbox_core.proposals import ProposalApplyResult, ProposalEnvelope, ProposalError, ProposalRegistry

PROPOSAL_FENCE_TAG = "habits-proposal"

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
    on_reminders_changed: Callable[[], Any] | None = None


class StartExperimentPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    catalog_key: str = ""
    title: str = ""
    rule_text: str = ""
    why_it_helps: str = ""
    goal: str = "custom"
    effort: str = ""
    lift: str = ""
    kind: str = "lever"
    cadence: str = "daily"
    variable_config: dict[str, Any] | None = None
    variable: dict[str, Any] | None = None
    outcome_config: dict[str, Any] | None = None
    outcome: dict[str, Any] | None = None
    metric: dict[str, Any] | None = None
    target_metric: str = ""
    track_time: bool = False
    status: str = "active"
    waiting_on_experiment_id: str = ""
    parent_experiment_id: str = ""
    start_date: str = ""
    target_days: int = 7
    reminder_time: str = ""
    reminder_days: list[int] | None = None
    reminder_skip_if_done: bool = True


class PauseAndStartExperimentPayload(StartExperimentPayload):
    pause_experiment_id: str = Field(min_length=1)
    pause_note: str = ""


class UpdateMetricsPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    goal_preset: str | None = None
    goal_statement: str | None = None
    metrics: list[dict[str, Any]] | None = None
    apply_preset: bool = False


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
    kind: str = "lever"
    target_metric: str = ""
    track_time: bool = False
    target_days: int = 7


class TransitionExperimentPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    experiment_id: str = Field(min_length=1)
    verdict_note: str = ""


class ManageRemindersPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    upsert: list[Any] = Field(default_factory=list)
    reminders: list[Any] = Field(default_factory=list)
    remove: list[Any] = Field(default_factory=list)


def _ensure_outcome_metric_in_profile(
    ctx: FocusProposalContext,
    raw_outcome: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Attach/enable a supplied outcome metric in user_profile.metrics_config_json, returning (norm, snapshot)."""
    if not isinstance(raw_outcome, dict) or not raw_outcome:
        return None, None
    norm_m = normalize_metric(raw_outcome)
    if norm_m is None:
        return None, None
    snap = ctx.db.snapshot_metrics_state(ctx.user_id)
    gm = ctx.db.get_goal_and_metrics(ctx.user_id)
    cur_metrics = list(gm["metrics"])
    existing_idx = next((idx for idx, m in enumerate(cur_metrics) if m["key"] == norm_m["key"]), None)
    if existing_idx is not None:
        cur_metrics[existing_idx] = {**cur_metrics[existing_idx], **norm_m, "enabled": True}
    else:
        cur_metrics.append({**norm_m, "enabled": True})
    ctx.db.update_goal_and_metrics(ctx.user_id, metrics=cur_metrics)
    return norm_m, snap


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
    raw_status = str(payload.status or "active").strip().lower()
    if raw_status in {"playbook", "habit"}:
        eff_status = "playbook"
    elif raw_status == "queued":
        eff_status = "queued"
    else:
        eff_status = "active"

    raw_outcome = payload.outcome_config or payload.outcome or payload.metric
    norm_outcome, metrics_snapshot = _ensure_outcome_metric_in_profile(ctx, raw_outcome)

    target_metric = str(
        payload.target_metric
        or (norm_outcome["key"] if norm_outcome else "")
        or tpl.get("target_metric")
        or ""
    )
    cadence = str(payload.cadence or tpl.get("cadence") or ("session" if payload.kind == "tactic" else "daily"))
    exp = ctx.db.create_experiment(
        uid,
        {
            "catalog_key": ckey if tpl else "",
            "title": title,
            "rule_text": str(payload.rule_text or tpl.get("rule_text") or ctx.fallback_summary or title),
            "why_it_helps": str(payload.why_it_helps or tpl.get("why_it_helps") or ""),
            "goal": str(payload.goal or tpl.get("goal") or "custom"),
            "effort": normalize_effort(payload.effort or payload.lift or tpl.get("effort") or "low"),
            "kind": "lever",
            "cadence": cadence,
            "variable_config": payload.variable_config or payload.variable,
            "outcome_config": norm_outcome,
            "target_metric": target_metric,
            "track_time": bool(payload.track_time or tpl.get("track_time")),
            "status": eff_status,
            "waiting_on_experiment_id": str(payload.waiting_on_experiment_id or "") if eff_status == "queued" else "",
            "parent_experiment_id": str(payload.parent_experiment_id or ""),
            "start_date": _clean_date(payload.start_date, ctx.today_str),
            "target_days": int(payload.target_days or tpl.get("target_days") or 7),
        },
    )

    rem_snapshot: dict[str, Any] | None = None
    rem_time = str(payload.reminder_time or "").strip()
    if rem_time:
        rem_snapshot = ctx.db.snapshot_reminders_state(uid)
        try:
            is_habit = eff_status == "playbook"
            ctx.db.create_reminder(
                uid,
                {
                    "target_type": "habit" if is_habit else "experiment",
                    "target_id": exp["id"],
                    "title": exp["title"],
                    "body": str(exp.get("rule_text") or "")[:260],
                    "time_hhmm": rem_time,
                    "days_of_week": payload.reminder_days if isinstance(payload.reminder_days, list) else [],
                    "skip_if_done": bool(payload.reminder_skip_if_done),
                    "enabled": eff_status != "queued",
                    "url": "/#tab=habits" if is_habit else f"/#tab=experiments&exp={exp['id']}",
                },
                upsert_by_target=True,
            )
            if callable(ctx.on_reminders_changed):
                ctx.on_reminders_changed()
        except ValueError:
            rem_snapshot = None

    if eff_status == "playbook":
        summary_text = f'Added habit "{exp["title"]}".'
    elif eff_status == "queued":
        summary_text = f'Queued experiment "{exp["title"]}".'
    else:
        summary_text = f'Started experiment "{exp["title"]}".'

    undo_data: dict[str, Any] = {"experiment_id": exp["id"], "title": exp["title"]}
    if metrics_snapshot is not None:
        undo_data["metrics_snapshot"] = metrics_snapshot
    if rem_snapshot is not None:
        undo_data["reminders_snapshot"] = rem_snapshot

    return ProposalApplyResult(
        summary=summary_text,
        undo_payload=undo_data,
        data={"experiment": exp},
        refresh_hints=["dashboard", "experiments", "catalog", "reminders"],
    )


def _undo_start_experiment(
    undo_payload: dict[str, Any],
    ctx: FocusProposalContext,
) -> ProposalApplyResult:
    eid = str(undo_payload.get("experiment_id") or "").strip()
    if not eid:
        raise ProposalError("Undo snapshot is missing experiment_id.", status_code=400)
    deleted = ctx.db.delete_experiment(ctx.user_id, eid)
    if isinstance(undo_payload.get("metrics_snapshot"), dict):
        ctx.db.restore_metrics_state(ctx.user_id, undo_payload["metrics_snapshot"])
    if isinstance(undo_payload.get("reminders_snapshot"), dict):
        ctx.db.restore_reminders_state(ctx.user_id, undo_payload["reminders_snapshot"])
        if callable(ctx.on_reminders_changed):
            ctx.on_reminders_changed()
    title = str(undo_payload.get("title") or "experiment")
    return ProposalApplyResult(
        summary=f'Removed experiment "{title}".' if deleted else f'"{title}" was already removed.',
        data={"deleted": deleted, "experiment_id": eid},
        refresh_hints=["dashboard", "experiments", "catalog", "reminders"],
    )


def _apply_pause_and_start_experiment(
    payload: PauseAndStartExperimentPayload,
    ctx: FocusProposalContext,
) -> ProposalApplyResult:
    uid = ctx.user_id
    pause_id = str(payload.pause_experiment_id or "").strip()
    prev_paused = ctx.db.get_experiment(uid, pause_id)
    if not prev_paused:
        raise ProposalError("Conflicting experiment to pause was not found.", status_code=404)
    paused = ctx.db.update_experiment(
        uid,
        pause_id,
        {
            "status": "shelved",
            "verdict_note": str(payload.pause_note or prev_paused.get("verdict_note") or "Paused to avoid confounding."),
        },
    )
    start_res = _apply_start_experiment(payload, ctx)
    new_exp = (start_res.data or {}).get("experiment") or {}
    undo_data = {
        **(start_res.undo_payload or {}),
        "paused_experiment_id": pause_id,
        "paused_previous": prev_paused,
    }
    return ProposalApplyResult(
        summary=f'Paused "{prev_paused["title"]}" and started "{new_exp.get("title", payload.title)}".',
        undo_payload=undo_data,
        data={"paused": paused, "experiment": new_exp},
        refresh_hints=["dashboard", "experiments", "catalog", "reminders"],
    )


def _undo_pause_and_start_experiment(
    undo_payload: dict[str, Any],
    ctx: FocusProposalContext,
) -> ProposalApplyResult:
    _undo_start_experiment(undo_payload, ctx)
    pid = str(undo_payload.get("paused_experiment_id") or "").strip()
    prev = undo_payload.get("paused_previous")
    restored = None
    if pid and isinstance(prev, dict):
        restored = ctx.db.restore_experiment_snapshot(ctx.user_id, pid, prev)
    return ProposalApplyResult(
        summary=(
            f'Restored "{restored["title"]}" and removed the new trial.'
            if restored
            else "Undid experiment swap."
        ),
        data={"restored": restored},
        refresh_hints=["dashboard", "experiments", "catalog", "reminders"],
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


def _apply_update_metrics(
    payload: UpdateMetricsPayload,
    ctx: FocusProposalContext,
) -> ProposalApplyResult:
    snapshot = ctx.db.snapshot_metrics_state(ctx.user_id)
    updated = ctx.db.update_goal_and_metrics(
        ctx.user_id,
        goal_preset=payload.goal_preset,
        goal_statement=payload.goal_statement,
        metrics=payload.metrics,
        apply_preset=bool(payload.apply_preset),
    )
    return ProposalApplyResult(
        summary="Updated goal and tracked metrics.",
        undo_payload={"snapshot": snapshot},
        data={"goal_and_metrics": updated},
        refresh_hints=["dashboard", "facets"],
    )


def _undo_update_metrics(
    undo_payload: dict[str, Any],
    ctx: FocusProposalContext,
) -> ProposalApplyResult:
    snapshot = undo_payload.get("snapshot")
    if not isinstance(snapshot, dict):
        raise ProposalError("Undo snapshot is missing metrics state.", status_code=400)
    restored = ctx.db.restore_metrics_state(ctx.user_id, snapshot)
    return ProposalApplyResult(
        summary="Restored previous goal and metrics.",
        data={"goal_and_metrics": restored},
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
            "kind": str(payload.kind or "lever"),
            "target_metric": str(payload.target_metric or ""),
            "track_time": bool(payload.track_time),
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


def _apply_manage_reminders(
    payload: ManageRemindersPayload,
    ctx: FocusProposalContext,
) -> ProposalApplyResult:
    uid = ctx.user_id
    raw = payload.model_dump()
    snapshot = ctx.db.snapshot_reminders_state(uid)

    exps = ctx.db.list_experiments(uid)
    exp_by_id = {str(e["id"]): e for e in exps}
    exp_by_title = {str(e.get("title") or "").strip().lower(): e for e in exps if e.get("title")}
    meds = ctx.db.list_medications(uid)
    med_by_id = {str(m["id"]): m for m in meds}
    med_by_name = {str(m.get("name") or "").strip().lower(): m for m in meds if m.get("name")}

    items = raw.get("upsert") or raw.get("reminders") or []
    if not isinstance(items, list):
        items = [items]

    saved: list[dict[str, Any]] = []
    removed: list[str] = []

    for item in items:
        if not isinstance(item, dict):
            continue
        rem_id = str(item.get("id") or "").strip()
        if rem_id and ctx.db.get_reminder(uid, rem_id):
            updates: dict[str, Any] = {}
            for key in ("title", "body", "time_hhmm", "time", "days_of_week", "enabled", "skip_if_done", "url"):
                if key in item and item[key] is not None:
                    updates[key] = item[key]
            try:
                upd = ctx.db.update_reminder(uid, rem_id, updates)
            except ValueError as exc:
                raise ProposalError(str(exc), status_code=400) from exc
            if upd:
                saved.append(upd)
            continue

        ttype = str(item.get("target_type") or "custom").strip().lower()
        if ttype not in VALID_REMINDER_TARGET_TYPES:
            ttype = "custom"
        tid = str(item.get("target_id") or "").strip()
        title = str(item.get("title") or "").strip()

        # Verify ownership or resolve target by title so habit/experiment auto-skip works seamlessly.
        if ttype in {"habit", "experiment"}:
            if tid and tid in exp_by_id:
                exp = exp_by_id[tid]
                if not title:
                    title = str(exp.get("title") or "")
            else:
                tid = ""
                match = exp_by_title.get(title.lower()) if title else None
                if match is not None:
                    tid = str(match["id"])
                    ttype = "habit" if match.get("status") == "playbook" else "experiment"
        elif ttype == "medication":
            if tid and tid in med_by_id:
                med = med_by_id[tid]
                if not title:
                    title = str(med.get("name") or "")
            else:
                tid = ""
                match_m = med_by_name.get(title.lower()) if title else None
                if match_m is not None:
                    tid = str(match_m["id"])
        else:
            tid = ""

        if not title:
            title = str(ctx.fallback_title or "").strip()
        raw_time = str(item.get("time_hhmm") or item.get("time") or "").strip()
        if not title or not raw_time:
            continue

        create_data: dict[str, Any] = {
            "target_type": ttype,
            "target_id": tid,
            "title": title,
            "body": str(item.get("body") or ""),
            "time_hhmm": raw_time,
            "days_of_week": item.get("days_of_week") if isinstance(item.get("days_of_week"), list) else [],
            "enabled": bool(item.get("enabled", True)),
            "skip_if_done": bool(item.get("skip_if_done", True)),
            "url": str(item.get("url") or ""),
        }
        try:
            created = ctx.db.create_reminder(uid, create_data, upsert_by_target=bool(tid))
        except ValueError as exc:
            raise ProposalError(str(exc), status_code=400) from exc
        saved.append(created)

    raw_remove = raw.get("remove") or []
    if not isinstance(raw_remove, list):
        raw_remove = [raw_remove]
    for rem_spec in raw_remove:
        if isinstance(rem_spec, str):
            rid = rem_spec.strip()
            if rid and ctx.db.delete_reminder(uid, rid):
                removed.append(rid)
        elif isinstance(rem_spec, dict):
            rid = str(rem_spec.get("id") or "").strip()
            tid = str(rem_spec.get("target_id") or "").strip()
            if rid and ctx.db.delete_reminder(uid, rid):
                removed.append(rid)
            elif tid and ctx.db.delete_reminders_for_target(uid, tid) > 0:
                removed.append(tid)

    if not saved and not removed:
        raise ProposalError("No valid reminder changes found in proposal.", status_code=400)

    if callable(ctx.on_reminders_changed):
        ctx.on_reminders_changed()

    parts: list[str] = []
    if saved:
        parts.append(f"saved {len(saved)} reminder{'s' if len(saved) != 1 else ''}")
    if removed:
        parts.append(f"removed {len(removed)}")
    return ProposalApplyResult(
        summary=f"Updated reminders ({', '.join(parts)}).",
        undo_payload={"snapshot": snapshot},
        data={
            "saved": saved,
            "removed": removed,
            "reminders": ctx.db.list_reminders(uid),
        },
        refresh_hints=["dashboard", "reminders"],
    )


def _undo_manage_reminders(
    undo_payload: dict[str, Any],
    ctx: FocusProposalContext,
) -> ProposalApplyResult:
    snapshot = undo_payload.get("snapshot")
    if not isinstance(snapshot, dict):
        raise ProposalError("Undo snapshot is missing reminders state.", status_code=400)
    restored = ctx.db.restore_reminders_state(ctx.user_id, snapshot)
    if callable(ctx.on_reminders_changed):
        ctx.on_reminders_changed()
    return ProposalApplyResult(
        summary="Restored previous reminders.",
        data={"reminders": restored},
        refresh_hints=["dashboard", "reminders"],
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
            on_reminders_changed=context.on_reminders_changed,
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
    """Create the canonical Habits ProposalRegistry with 10-second compensating Undo."""
    registry = FocusProposalRegistry(
        app_key="habits",
        fence_tag=PROPOSAL_FENCE_TAG,
        undo_window_seconds=undo_window_seconds,
    )

    registry.register(
        "start_experiment",
        schema=StartExperimentPayload,
        description="Start or queue a Variable -> Outcome experiment (or add a habit directly with status='playbook').",
        apply_fn=_apply_start_experiment,
        undo_fn=_undo_start_experiment,
        risk="low",
        refresh_hints=("dashboard", "experiments", "catalog", "reminders"),
    )
    registry.register(
        "pause_and_start_experiment",
        schema=PauseAndStartExperimentPayload,
        description="Pause a conflicting active experiment on the same outcome and start the new trial.",
        apply_fn=_apply_pause_and_start_experiment,
        undo_fn=_undo_pause_and_start_experiment,
        risk="low",
        refresh_hints=("dashboard", "experiments", "catalog", "reminders"),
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
        "update_metrics",
        schema=UpdateMetricsPayload,
        description="Update goal preset, goal statement, or tracked metrics (tap bars & continuous numbers with lag).",
        apply_fn=_apply_update_metrics,
        undo_fn=_undo_update_metrics,
        risk="low",
        refresh_hints=("dashboard", "facets"),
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
    registry.register(
        "manage_reminders",
        schema=ManageRemindersPayload,
        description="Create, update, or remove scheduled push reminders for habits, experiments, meds, or custom cues.",
        apply_fn=_apply_manage_reminders,
        undo_fn=_undo_manage_reminders,
        risk="low",
        refresh_hints=("dashboard", "reminders"),
    )

    return registry
