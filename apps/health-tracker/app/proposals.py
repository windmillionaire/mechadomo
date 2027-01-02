"""Canonical Proposal Envelope v1 registry and 10s compensating Undo handlers for Health Tracker."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Any

from app.db import Database, new_id
from app.parsers import now_in_tz, sanitize_parsed_payload
from toolbox_core.proposals import ProposalApplyResult, ProposalEnvelope, ProposalError, ProposalRegistry

PROPOSAL_FENCE_TAG = "health-proposal"

ALLOWED_HEALTH_PROPOSAL_ACTIONS: frozenset[str] = frozenset(
    {
        "start_experiment",
        "graduate_intervention",
        "update_intervention",
        "add_doctor_question",
        "update_health_notes",
        "add_med_regimen",
        "update_med_regimen",
        "log_checkin_items",
        "set_nudge",
        "create_tracker",
        "update_tracker",
    }
)

UPDATE_TRACKER_ALLOWED_FIELDS: frozenset[str] = frozenset(
    {
        "tracker_id",
        "key",
        "label",
        "description",
        "input_type",
        "scale_max",
        "scale_labels",
        "unit",
        "cadence",
        "aggregation",
        "good_dir",
        "prompt_in_checkin",
        "active",
        "sort_order",
    }
)

_UPDATE_TRACKER_UNDO_KEYS: tuple[str, ...] = (
    "label",
    "description",
    "input_type",
    "scale_max",
    "scale_labels",
    "unit",
    "cadence",
    "aggregation",
    "good_dir",
    "prompt_in_checkin",
    "active",
    "sort_order",
)

UPDATE_MED_REGIMEN_ALLOWED_FIELDS: frozenset[str] = frozenset(
    {
        "med_id",
        "name",
        "kind",
        "dose",
        "effective_on",
        "schedule_slot",
        "schedule_day",
        "active",
        "started_on",
        "ended_on",
        "intended_effect",
        "change_note",
        "notes",
    }
)

_UPDATE_MED_REGIMEN_UNDO_KEYS: tuple[str, ...] = (
    "name",
    "kind",
    "dose",
    "schedule_slot",
    "schedule_day",
    "active",
    "started_on",
    "ended_on",
    "intended_effect",
    "change_note",
    "notes",
)

_VALID_MED_KINDS = frozenset({"medication", "supplement"})
_VALID_MED_SLOTS = frozenset({"morning", "evening", "bedtime", "with_meals", "weekly", "prn"})
_VALID_MED_DAYS = frozenset({"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"})

UPDATE_INTERVENTION_ALLOWED_FIELDS: frozenset[str] = frozenset(
    {
        "intervention_id",
        "title",
        "rule_text",
        "hypothesis",
        "status",
        "target_metric",
        "target_direction",
        "outcome_lag_days",
        "start_date",
        "planned_end_date",
        "duration_days",
        "baseline_days",
        "proven_effect_summary",
        "outcome_notes",
        "regimen_id",
        "target_biomarker",
    }
)

_UPDATE_INTERVENTION_UNDO_KEYS: tuple[str, ...] = (
    "title",
    "rule_text",
    "hypothesis",
    "status",
    "target_metric",
    "target_direction",
    "outcome_lag_days",
    "start_date",
    "planned_end_date",
    "baseline_days",
    "proven_effect_summary",
    "outcome_notes",
    "regimen_id",
    "target_biomarker",
)

_VALID_LINKED_TRIAL_STATUSES = frozenset({"testing", "playbook", "paused", "archived"})


@dataclass
class HealthProposalContext:
    user_id: str
    db: Database
    tz: str
    today_dt: date
    proposal_title: str = ""
    proposal_summary: str = ""
    thread_id: str = ""
    commit_parsed_items_fn: Callable[..., dict[str, list[dict[str, Any]]]] | None = None
    on_checkin_logged: Callable[[str, str, str], None] | None = None


def _default_commit_parsed_items(
    db: Database,
    user_id: str,
    parsed: dict[str, Any],
    *,
    batch_id: str = "",
    attachment_name: str = "",
) -> dict[str, list[dict[str, Any]]]:
    created_entries = [db.create_entry(user_id, {**e, "batch_id": batch_id}) for e in parsed.get("entries") or []]
    created_vitals = [db.create_vital(user_id, v) for v in parsed.get("vitals") or []]

    active_meds = {m["name"].lower(): m for m in db.list_meds(user_id) if m.get("active")}
    created_med_events = []
    for me in parsed.get("med_events") or []:
        match = active_meds.get(str(me.get("med_name") or "").lower())
        if match:
            me = {**me, "regimen_id": match["id"], "dose": me.get("dose") or match["dose"]}
        created_med_events.append(db.log_med_event(user_id, me))

    created_labs = [
        db.upsert_parsed_lab(user_id, {**lb, "attachment_name": attachment_name}) for lb in parsed.get("labs") or []
    ]

    trackers_by_id = {t["id"]: t for t in db.list_trackers(user_id)}
    trackers_by_key = {str(t["key"]).lower(): t for t in trackers_by_id.values()}
    created_tracker_logs = []
    for tl in parsed.get("tracker_logs") or []:
        tid = str(tl.get("tracker_id") or "").strip()
        tkey = str(tl.get("tracker_key") or "").strip().lower()
        trk = trackers_by_id.get(tid) or trackers_by_key.get(tkey)
        if not trk:
            continue
        created_tracker_logs.append(db.create_tracker_log(user_id, trk["id"], tl))

    return {
        "entries": created_entries,
        "vitals": created_vitals,
        "med_events": created_med_events,
        "labs": created_labs,
        "tracker_logs": created_tracker_logs,
    }


def _apply_create_intervention(
    payload: dict[str, Any],
    ctx: HealthProposalContext,
) -> ProposalApplyResult:
    regimen_id = str(payload.get("regimen_id") or "").strip()
    if not regimen_id:
        raise ProposalError(
            "Linked trials in Health Tracker require a regimen_id matching an active medication or supplement. Track standalone lifestyle habits in the Habits app.",
            status_code=400,
        )
    linked_med = ctx.db.get_med(ctx.user_id, regimen_id)
    if not linked_med:
        raise ProposalError("Linked medication or supplement regimen not found.", status_code=404)

    start_s = str(payload.get("start_date") or ctx.today_dt.isoformat())[:10]
    try:
        dur = max(3, min(180, int(payload.get("duration_days") or 14)))
    except (TypeError, ValueError):
        dur = 14
    try:
        planned_end = (date.fromisoformat(start_s) + timedelta(days=dur)).isoformat()
    except ValueError:
        start_s = ctx.today_dt.isoformat()
        planned_end = (ctx.today_dt + timedelta(days=dur)).isoformat()

    default_title = f"{linked_med['name']} {linked_med.get('dose', '')}".strip() or "Linked Trial"
    iv_data: dict[str, Any] = {
        "title": str(payload.get("title") or ctx.proposal_title or default_title),
        "rule_text": str(payload.get("rule_text") or f"Take {default_title}"),
        "hypothesis": str(payload.get("hypothesis") or ctx.proposal_summary or ""),
        "status": "testing",
        "target_metric": str(payload.get("target_metric") or "sleep_hours"),
        "target_direction": str(payload.get("target_direction") or "higher"),
        "auto_detect_rule": "",
        "start_date": start_s,
        "planned_end_date": planned_end,
        "duration_days": dur,
        "regimen_id": regimen_id,
        "target_biomarker": str(payload.get("target_biomarker") or ""),
    }
    if payload.get("baseline_days") is not None and payload.get("baseline_days") != "":
        try:
            iv_data["baseline_days"] = max(5, min(60, int(payload["baseline_days"])))
        except (TypeError, ValueError):
            pass
    if payload.get("outcome_lag_days") is not None and payload.get("outcome_lag_days") != "":
        try:
            iv_data["outcome_lag_days"] = max(0, min(3, int(payload["outcome_lag_days"])))
        except (TypeError, ValueError):
            pass

    created = ctx.db.create_intervention(ctx.user_id, iv_data)
    return ProposalApplyResult(
        summary=f'Started linked trial: "{created["title"]}".',
        undo_payload={"intervention_id": created["id"], "title": created["title"]},
        data={"intervention": created},
        refresh_hints=["dashboard", "meds"],
    )


def _undo_create_intervention(undo_payload: dict[str, Any], ctx: HealthProposalContext) -> ProposalApplyResult:
    iid = str(undo_payload.get("intervention_id") or "").strip()
    if not iid:
        raise ProposalError("Undo snapshot is missing intervention_id.", status_code=400)
    deleted = ctx.db.delete_intervention(ctx.user_id, iid)
    title = str(undo_payload.get("title") or "trial")
    return ProposalApplyResult(
        summary=f'Removed "{title}".' if deleted else f'"{title}" was already removed.',
        data={"deleted": deleted, "intervention_id": iid},
        refresh_hints=["dashboard", "meds"],
    )


def _apply_graduate_intervention(payload: dict[str, Any], ctx: HealthProposalContext) -> ProposalApplyResult:
    iid = str(payload.get("intervention_id") or "").strip()
    prev = ctx.db.get_intervention(ctx.user_id, iid) if iid else None
    if not prev:
        raise ProposalError("Target linked trial not found.", status_code=404)

    updated = ctx.db.update_intervention(
        ctx.user_id,
        iid,
        {
            "status": "playbook",
            "proven_effect_summary": str(payload.get("proven_effect_summary") or ctx.proposal_summary or ""),
            "outcome_notes": str(payload.get("outcome_notes") or ""),
        },
    )
    if not updated:
        raise ProposalError("Target linked trial not found.", status_code=404)
    return ProposalApplyResult(
        summary=f'Marked "{updated["title"]}" as Proven.',
        undo_payload={
            "intervention_id": iid,
            "previous": {
                "status": prev.get("status"),
                "proven_effect_summary": prev.get("proven_effect_summary", ""),
                "outcome_notes": prev.get("outcome_notes", ""),
            },
        },
        data={"intervention": updated},
        refresh_hints=["dashboard", "meds"],
    )


def _apply_update_intervention(
    payload: dict[str, Any],
    ctx: HealthProposalContext,
    *,
    registry: ProposalRegistry | None = None,
) -> ProposalApplyResult:
    iid = str(payload.get("intervention_id") or "").strip()
    prev = ctx.db.get_intervention(ctx.user_id, iid) if iid else None
    if not prev:
        raise ProposalError("Target intervention not found.", status_code=404)

    if registry is not None:
        raw_upd = registry.filter_allowed_fields("update_intervention", payload, exclude=("intervention_id",))
    else:
        raw_upd = {
            k: v
            for k, v in payload.items()
            if k in UPDATE_INTERVENTION_ALLOWED_FIELDS and k != "intervention_id"
        }

    upd: dict[str, Any] = {}
    for k, v in raw_upd.items():
        if v is None and k not in {"regimen_id"}:
            continue
        if k == "duration_days":
            continue
        if k == "outcome_lag_days":
            try:
                upd[k] = max(0, min(3, int(v)))
            except (TypeError, ValueError):
                continue
        elif k == "baseline_days":
            try:
                upd[k] = max(5, min(60, int(v)))
            except (TypeError, ValueError):
                continue
        elif k == "status":
            norm_st = str(v).strip().lower()
            if norm_st in _VALID_LINKED_TRIAL_STATUSES:
                upd[k] = norm_st
        elif k == "target_direction":
            norm_dir = str(v).strip().lower()
            if norm_dir in {"higher", "lower"}:
                upd[k] = norm_dir
        elif k in {"start_date", "planned_end_date"}:
            s_val = str(v).strip()[:10]
            if s_val:
                upd[k] = s_val
        elif k == "regimen_id":
            upd[k] = str(v or "").strip() or None
        else:
            upd[k] = v

    if upd.get("status") == "testing" and prev.get("status") == "idea":
        upd.setdefault("start_date", ctx.today_dt.isoformat())

    raw_duration = raw_upd.get("duration_days")
    if raw_duration is not None and raw_duration != "" and "planned_end_date" not in upd:
        try:
            dur = max(3, min(180, int(raw_duration)))
        except (TypeError, ValueError):
            dur = 14
        base_start = str(upd.get("start_date") or prev.get("start_date") or ctx.today_dt.isoformat())[:10]
        try:
            upd["planned_end_date"] = (date.fromisoformat(base_start) + timedelta(days=dur)).isoformat()
        except ValueError:
            upd["planned_end_date"] = (ctx.today_dt + timedelta(days=dur)).isoformat()
    elif upd.get("status") == "testing" and prev.get("status") == "idea" and "planned_end_date" not in upd:
        base_start = str(upd.get("start_date") or ctx.today_dt.isoformat())[:10]
        try:
            upd["planned_end_date"] = (date.fromisoformat(base_start) + timedelta(days=14)).isoformat()
        except ValueError:
            upd["planned_end_date"] = (ctx.today_dt + timedelta(days=14)).isoformat()

    updated = ctx.db.update_intervention(ctx.user_id, iid, upd, today_date=ctx.today_dt)
    if not updated:
        raise ProposalError("Target intervention not found.", status_code=404)
    previous_snapshot = {key: prev.get(key) for key in _UPDATE_INTERVENTION_UNDO_KEYS}
    return ProposalApplyResult(
        summary=f'Updated "{updated["title"]}".',
        undo_payload={
            "intervention_id": iid,
            "previous": previous_snapshot,
        },
        data={"intervention": updated},
        refresh_hints=["dashboard", "interventions"],
    )


def _undo_update_intervention(undo_payload: dict[str, Any], ctx: HealthProposalContext) -> ProposalApplyResult:
    iid = str(undo_payload.get("intervention_id") or "").strip()
    previous = undo_payload.get("previous")
    if not iid or not isinstance(previous, dict):
        raise ProposalError("Undo snapshot is incomplete.", status_code=400)
    restored = ctx.db.update_intervention(ctx.user_id, iid, previous, today_date=ctx.today_dt)
    if not restored:
        raise ProposalError("Target intervention no longer exists.", status_code=404)
    return ProposalApplyResult(
        summary=f'Restored "{restored["title"]}" to previous state.',
        data={"intervention": restored},
        refresh_hints=["dashboard", "interventions"],
    )


def _apply_add_doctor_question(payload: dict[str, Any], ctx: HealthProposalContext) -> ProposalApplyResult:
    q = str(payload.get("question") or ctx.proposal_summary or ctx.proposal_title).strip()
    prof = ctx.db.get_profile(ctx.user_id)
    prev_qs = list(prof.get("doctor_questions") or [])
    new_qs = list(prev_qs)
    updated_prof = prof
    added = False
    if q and q not in new_qs:
        new_qs.append(q)
        updated_prof = ctx.db.update_profile(ctx.user_id, {"doctor_questions": new_qs})
        added = True
    return ProposalApplyResult(
        summary="Added doctor question." if added else "Doctor question already saved.",
        undo_payload={"previous_questions": prev_qs},
        data={"profile": updated_prof},
        refresh_hints=["profile", "doctor"],
    )


def _undo_add_doctor_question(undo_payload: dict[str, Any], ctx: HealthProposalContext) -> ProposalApplyResult:
    prev_qs = undo_payload.get("previous_questions")
    if not isinstance(prev_qs, list):
        raise ProposalError("Undo snapshot missing previous_questions.", status_code=400)
    prof = ctx.db.update_profile(ctx.user_id, {"doctor_questions": [str(x) for x in prev_qs]})
    return ProposalApplyResult(
        summary="Restored doctor questions list.",
        data={"profile": prof},
        refresh_hints=["profile", "doctor"],
    )


def _apply_update_health_notes(payload: dict[str, Any], ctx: HealthProposalContext) -> ProposalApplyResult:
    prof = ctx.db.get_profile(ctx.user_id)
    prev_notes = str(prof.get("health_notes") or "")
    if payload.get("health_notes") is not None:
        new_notes = str(payload["health_notes"]).strip()
    else:
        add_txt = str(payload.get("append_note") or ctx.proposal_summary or ctx.proposal_title).strip()
        existing = prev_notes.strip()
        new_notes = f"{existing}\n- {add_txt}".strip() if existing else add_txt
    updated_prof = ctx.db.update_profile(ctx.user_id, {"health_notes": new_notes})
    return ProposalApplyResult(
        summary="Updated Health Notes.",
        undo_payload={"previous_health_notes": prev_notes},
        data={"profile": updated_prof},
        refresh_hints=["profile"],
    )


def _undo_update_health_notes(undo_payload: dict[str, Any], ctx: HealthProposalContext) -> ProposalApplyResult:
    prev_notes = str(undo_payload.get("previous_health_notes") or "")
    prof = ctx.db.update_profile(ctx.user_id, {"health_notes": prev_notes})
    return ProposalApplyResult(
        summary="Restored previous Health Notes.",
        data={"profile": prof},
        refresh_hints=["profile"],
    )


def _apply_add_med_regimen(payload: dict[str, Any], ctx: HealthProposalContext) -> ProposalApplyResult:
    created = ctx.db.create_med(
        ctx.user_id,
        {
            "name": str(payload.get("name") or ctx.proposal_title or "Supplement"),
            "kind": str(payload.get("kind") or "supplement"),
            "dose": str(payload.get("dose") or ""),
            "schedule_slot": str(payload.get("schedule_slot") or "morning"),
            "schedule_day": str(payload.get("schedule_day") or ""),
            "intended_effect": str(payload.get("intended_effect") or ""),
            "notes": str(payload.get("notes") or ctx.proposal_summary or ""),
        },
    )
    return ProposalApplyResult(
        summary=f'Added "{created["name"]}" to regimen.',
        undo_payload={"med_id": created["id"], "name": created["name"]},
        data={"med": created},
        refresh_hints=["dashboard", "meds"],
    )


def _undo_add_med_regimen(undo_payload: dict[str, Any], ctx: HealthProposalContext) -> ProposalApplyResult:
    mid = str(undo_payload.get("med_id") or "").strip()
    if not mid:
        raise ProposalError("Undo snapshot missing med_id.", status_code=400)
    deleted = ctx.db.delete_med(ctx.user_id, mid)
    name = str(undo_payload.get("name") or "medication")
    return ProposalApplyResult(
        summary=f'Removed "{name}" from regimen.' if deleted else f'"{name}" was already removed.',
        data={"deleted": deleted, "med_id": mid},
        refresh_hints=["dashboard", "meds"],
    )


def _coerce_optional_bool(raw: Any) -> bool | None:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int) and raw in (0, 1):
        return bool(raw)
    if isinstance(raw, str):
        low = raw.strip().lower()
        if low in {"true", "1", "yes", "active"}:
            return True
        if low in {"false", "0", "no", "stopped", "inactive"}:
            return False
    return None


def _apply_update_med_regimen(
    payload: dict[str, Any],
    ctx: HealthProposalContext,
    *,
    registry: ProposalRegistry | None = None,
) -> ProposalApplyResult:
    med_id = str(payload.get("med_id") or payload.get("regimen_id") or "").strip()
    prev = ctx.db.get_med(ctx.user_id, med_id) if med_id else None
    if not prev:
        raise ProposalError("Target medication/supplement not found.", status_code=404)

    if registry is not None:
        raw_upd = registry.filter_allowed_fields("update_med_regimen", payload, exclude=("med_id",))
    else:
        raw_upd = {
            k: v
            for k, v in payload.items()
            if k in UPDATE_MED_REGIMEN_ALLOWED_FIELDS and k != "med_id"
        }

    eff_on = str(raw_upd.pop("effective_on", "") or "").strip()[:10]
    upd: dict[str, Any] = {}
    for k, v in raw_upd.items():
        if v is None:
            continue
        if k == "name":
            clean_name = str(v).strip()[:120]
            if clean_name:
                upd["name"] = clean_name
        elif k == "kind":
            clean_kind = str(v).strip().lower()
            if clean_kind in _VALID_MED_KINDS:
                upd["kind"] = clean_kind
        elif k == "dose":
            upd["dose"] = str(v).strip()[:80]
        elif k == "schedule_slot":
            clean_slot = str(v).strip().lower()
            if clean_slot in _VALID_MED_SLOTS:
                upd["schedule_slot"] = clean_slot
        elif k == "schedule_day":
            clean_day = str(v).strip().lower()
            if clean_day == "" or clean_day in _VALID_MED_DAYS:
                upd["schedule_day"] = clean_day
        elif k == "active":
            parsed_active = _coerce_optional_bool(v)
            if parsed_active is not None:
                upd["active"] = parsed_active
        elif k == "started_on":
            clean_start = str(v).strip()[:10]
            if clean_start:
                upd["started_on"] = clean_start
        elif k == "ended_on":
            upd["ended_on"] = str(v).strip()[:10]
        elif k == "intended_effect":
            upd["intended_effect"] = str(v).strip()[:300]
        elif k == "change_note":
            upd["change_note"] = str(v).strip()[:300]
        elif k == "notes":
            upd["notes"] = str(v).strip()[:1000]

    effective_slot = str(upd.get("schedule_slot") or prev.get("schedule_slot") or "morning").strip().lower()
    if effective_slot != "weekly":
        if "schedule_slot" in upd or "schedule_day" in upd:
            upd["schedule_day"] = ""

    prev_active = bool(prev.get("active", True))
    if "active" in upd:
        if prev_active and not upd["active"] and not str(upd.get("ended_on") or "").strip():
            upd["ended_on"] = eff_on or ctx.today_dt.isoformat()
        elif not prev_active and upd["active"] and "ended_on" not in upd:
            upd["ended_on"] = ""

    prev_step_ids = {str(s["id"]) for s in (prev.get("dose_history") or []) if s.get("id")}
    prev_dose = str(prev.get("dose") or "").strip()
    next_dose = str(upd.get("dose") or "").strip() if "dose" in upd else ""
    recorded_step = False
    if "dose" in upd and next_dose and next_dose != prev_dose:
        step_date = eff_on or ctx.today_dt.isoformat()
        step_reason = str(upd.get("change_note") or ctx.proposal_summary or "").strip()
        step_res = ctx.db.record_med_dose_change(
            ctx.user_id,
            med_id,
            dose=next_dose,
            effective_on=step_date,
            change_reason=step_reason,
        )
        if not step_res:
            raise ProposalError("Target medication/supplement not found.", status_code=404)
        recorded_step = True
        upd.pop("dose", None)
        if not str(upd.get("change_note") or "").strip():
            upd.pop("change_note", None)

    updated = ctx.db.update_med(ctx.user_id, med_id, upd) if upd else ctx.db.get_med(ctx.user_id, med_id)
    if not updated:
        raise ProposalError("Target medication/supplement not found.", status_code=404)

    added_step_ids = [
        str(s["id"])
        for s in (updated.get("dose_history") or [])
        if s.get("id") and str(s["id"]) not in prev_step_ids
    ]
    previous_snapshot = {key: prev.get(key) for key in _UPDATE_MED_REGIMEN_UNDO_KEYS}

    if prev_active and not updated.get("active"):
        summary = f'Stopped "{updated["name"]}".'
    elif not prev_active and updated.get("active"):
        summary = f'Reactivated "{updated["name"]}".'
    elif recorded_step:
        summary = f'Updated "{updated["name"]}" dose to {updated["dose"]}.'
    else:
        summary = f'Updated "{updated["name"]}".'

    return ProposalApplyResult(
        summary=summary,
        undo_payload={
            "med_id": med_id,
            "previous": previous_snapshot,
            "added_step_ids": added_step_ids,
        },
        data={"med": updated},
        refresh_hints=["dashboard", "meds"],
    )


def _undo_update_med_regimen(undo_payload: dict[str, Any], ctx: HealthProposalContext) -> ProposalApplyResult:
    med_id = str(undo_payload.get("med_id") or "").strip()
    previous = undo_payload.get("previous")
    if not med_id or not isinstance(previous, dict):
        raise ProposalError("Undo snapshot is incomplete.", status_code=400)
    added_step_ids = undo_payload.get("added_step_ids")
    if isinstance(added_step_ids, list) and added_step_ids:
        ctx.db.delete_med_dose_history_steps(ctx.user_id, [str(s) for s in added_step_ids])
    restored = ctx.db.update_med(ctx.user_id, med_id, previous)
    if not restored:
        raise ProposalError("Target medication/supplement no longer exists.", status_code=404)
    return ProposalApplyResult(
        summary=f'Restored "{restored["name"]}" to previous state.',
        data={"med": restored},
        refresh_hints=["dashboard", "meds"],
    )


def _apply_log_checkin_items(payload: dict[str, Any], ctx: HealthProposalContext) -> ProposalApplyResult:
    uid = ctx.user_id
    now_local = now_in_tz(ctx.tz)
    eff_date = str(payload.get("local_date") or ctx.today_dt.isoformat())[:10]
    eff_occ = f"{eff_date}T{now_local.strftime('%H:%M')}"

    raw_vitals = list(payload.get("vitals") or []) if isinstance(payload.get("vitals"), list) else []

    active_trackers = ctx.db.list_trackers(uid, active_only=True)
    sanitized = sanitize_parsed_payload(
        {
            "entries": payload.get("entries") if isinstance(payload.get("entries"), list) else [],
            "vitals": raw_vitals,
            "med_events": payload.get("med_events") if isinstance(payload.get("med_events"), list) else [],
            "labs": payload.get("labs") if isinstance(payload.get("labs"), list) else [],
            "tracker_logs": payload.get("tracker_logs") if isinstance(payload.get("tracker_logs"), list) else [],
            "summary": ctx.proposal_summary,
        },
        default_date=eff_date,
        default_occurred_at=eff_occ,
        default_source="advisor_checkin",
        raw_input=ctx.proposal_title,
        active_trackers=active_trackers,
    )
    commit_fn = ctx.commit_parsed_items_fn or _default_commit_parsed_items
    committed = commit_fn(ctx.db, uid, sanitized, batch_id=new_id("chk"))

    updated_entries: list[dict[str, Any]] = []
    undo_entry_updates: list[dict[str, Any]] = []
    raw_entry_updates = (
        payload.get("entry_updates") if isinstance(payload.get("entry_updates"), list) else []
    )
    if raw_entry_updates:
        day_entries = ctx.db.list_entries(uid, start_date=eff_date, end_date=eff_date, limit=100)
        by_eid = {e["id"]: e for e in day_entries}
        by_etitle = {str(e.get("title") or "").strip().lower(): e for e in day_entries}
        for upd in raw_entry_updates:
            if not isinstance(upd, dict):
                continue
            target_e = by_eid.get(str(upd.get("entry_id") or upd.get("id") or "").strip())
            if not target_e and upd.get("title"):
                key_t = str(upd["title"]).strip().lower()
                target_e = by_etitle.get(key_t) or next(
                    (e for e in day_entries if key_t in str(e.get("title") or "").strip().lower()),
                    None,
                )
            if not target_e:
                continue
            patch_data: dict[str, Any] = {}
            if isinstance(upd.get("metrics"), dict) and upd["metrics"]:
                merged_m = dict(target_e.get("metrics") or {})
                for mk, mv in upd["metrics"].items():
                    if mv is not None and mv != "":
                        merged_m[str(mk)] = mv
                patch_data["metrics"] = merged_m
            if isinstance(upd.get("tags"), list):
                patch_data["tags"] = [str(t).strip().lower().replace(" ", "_") for t in upd["tags"] if str(t).strip()]
            if upd.get("notes") is not None:
                patch_data["notes"] = str(upd["notes"])[:500]
            if upd.get("occurred_at"):
                patch_data["occurred_at"] = str(upd["occurred_at"])[:16]
            if upd.get("new_title"):
                patch_data["title"] = str(upd["new_title"]).strip()[:200]
            if not patch_data:
                continue
            undo_entry_updates.append(
                {
                    "entry_id": target_e["id"],
                    "previous": {
                        "title": target_e.get("title") or "",
                        "metrics": dict(target_e.get("metrics") or {}),
                        "tags": list(target_e.get("tags") or []),
                        "notes": target_e.get("notes") or "",
                        "occurred_at": target_e.get("occurred_at") or "",
                    },
                }
            )
            patched = ctx.db.update_entry(uid, target_e["id"], patch_data)
            if patched:
                updated_entries.append(patched)

    logged_stack_events: list[dict[str, Any]] = []
    raw_stacks_val = payload.get("med_stacks")
    raw_stacks: list[Any] = raw_stacks_val if isinstance(raw_stacks_val, list) else []
    for slot_item in raw_stacks:
        if isinstance(slot_item, dict):
            slot_name = str(slot_item.get("schedule_slot") or slot_item.get("slot") or "").strip().lower()
            sched_day = str(slot_item.get("schedule_day") or "").strip().lower()
        else:
            slot_name = str(slot_item or "").strip().lower()
            sched_day = ""
        if slot_name in {"morning", "evening", "bedtime", "with_meals", "weekly"}:
            logged_stack_events.extend(
                ctx.db.log_med_stack(
                    uid,
                    schedule_slot=slot_name,
                    schedule_day=sched_day,
                    local_date=eff_date,
                    taken_at=eff_occ,
                )
            )

    if ctx.thread_id:
        ctx.db.mark_checkin_thread_completed(uid, ctx.thread_id)
    today_chk_thr = ctx.db.get_checkin_thread(uid, eff_date)
    if today_chk_thr:
        ctx.db.mark_checkin_thread_completed(uid, today_chk_thr["id"])
    if callable(ctx.on_checkin_logged):
        ctx.on_checkin_logged(uid, eff_date, ctx.tz)

    undo_payload = {
        "entry_ids": [e["id"] for e in committed.get("entries") or []],
        "entry_updates": undo_entry_updates,
        "vital_ids": [v["id"] for v in committed.get("vitals") or []],
        "med_event_ids": [m["id"] for m in committed.get("med_events") or []]
        + [m["id"] for m in logged_stack_events],
        "lab_ids": [lb["id"] for lb in committed.get("labs") or []],
        "tracker_log_ids": [tl["id"] for tl in committed.get("tracker_logs") or []],
    }
    return ProposalApplyResult(
        summary=ctx.proposal_summary or "Logged check-in items.",
        undo_payload=undo_payload,
        data={
            "logged": {
                **committed,
                "updated_entries": updated_entries,
                "med_stack_events": logged_stack_events,
            }
        },
        refresh_hints=["dashboard", "entries", "vitals", "meds", "trackers"],
    )


def _undo_log_checkin_items(undo_payload: dict[str, Any], ctx: HealthProposalContext) -> ProposalApplyResult:
    uid = ctx.user_id
    removed = 0
    for eid in undo_payload.get("entry_ids") or []:
        if ctx.db.delete_entry(uid, str(eid)):
            removed += 1
    for esnap in undo_payload.get("entry_updates") or []:
        if not isinstance(esnap, dict):
            continue
        eid = str(esnap.get("entry_id") or "")
        prev_e = esnap.get("previous")
        if eid and isinstance(prev_e, dict) and ctx.db.update_entry(uid, eid, prev_e):
            removed += 1
    for vid in undo_payload.get("vital_ids") or []:
        if ctx.db.delete_vital(uid, str(vid)):
            removed += 1
    for mid in undo_payload.get("med_event_ids") or []:
        if ctx.db.delete_med_event(uid, str(mid)):
            removed += 1
    for lid in undo_payload.get("lab_ids") or []:
        if ctx.db.delete_lab(uid, str(lid)):
            removed += 1
    for tlid in undo_payload.get("tracker_log_ids") or []:
        if ctx.db.delete_tracker_log(uid, str(tlid)):
            removed += 1

    return ProposalApplyResult(
        summary=f"Undid {removed} logged check-in item(s).",
        data={"reverted_count": removed},
        refresh_hints=["dashboard", "entries", "vitals", "meds", "trackers"],
    )


def _apply_set_nudge(payload: dict[str, Any], ctx: HealthProposalContext) -> ProposalApplyResult:
    nudge_text = str(payload.get("text") or ctx.proposal_summary or ctx.proposal_title).strip()[:140]
    prefill = str(payload.get("prefill") or "").strip()[:60]
    exp = str(payload.get("expires_on") or "").strip()[:10]
    if not exp:
        try:
            days_n = max(1, min(60, int(payload.get("days") or 7)))
        except (TypeError, ValueError):
            days_n = 7
        exp = (ctx.today_dt + timedelta(days=days_n)).isoformat()
    if not nudge_text:
        raise ProposalError("Nudge text is required.", status_code=400)
    nudge = ctx.db.add_nudge_note(
        ctx.user_id,
        text=nudge_text,
        prefill=prefill,
        expires_on=exp,
        source="advisor",
    )
    return ProposalApplyResult(
        summary=f'Added reminder "{nudge["text"]}".',
        undo_payload={"nudge_id": nudge["id"]},
        data={"nudge": nudge},
        refresh_hints=["dashboard"],
    )


def _undo_set_nudge(undo_payload: dict[str, Any], ctx: HealthProposalContext) -> ProposalApplyResult:
    nid = str(undo_payload.get("nudge_id") or "").strip()
    if not nid:
        raise ProposalError("Undo snapshot missing nudge_id.", status_code=400)
    deleted = ctx.db.delete_nudge_note(ctx.user_id, nid)
    return ProposalApplyResult(
        summary="Removed reminder chip." if deleted else "Reminder chip was already removed.",
        data={"deleted": deleted, "nudge_id": nid},
        refresh_hints=["dashboard"],
    )


def _apply_create_tracker(payload: dict[str, Any], ctx: HealthProposalContext) -> ProposalApplyResult:
    label = str(payload.get("label") or payload.get("name") or ctx.proposal_title or "").strip()[:64]
    if not label:
        raise ProposalError("Tracker label is required.", status_code=400)
    try:
        created = ctx.db.create_tracker(
            ctx.user_id,
            {
                "label": label,
                "key": str(payload.get("key") or ""),
                "description": str(payload.get("description") or ctx.proposal_summary or ""),
                "input_type": str(payload.get("input_type") or "scale"),
                "scale_max": payload.get("scale_max") or 5,
                "scale_labels": payload.get("scale_labels"),
                "unit": str(payload.get("unit") or ""),
                "cadence": str(payload.get("cadence") or "daily"),
                "aggregation": str(payload.get("aggregation") or ""),
                "good_dir": str(payload.get("good_dir") or "higher"),
                "prompt_in_checkin": (
                    _coerce_optional_bool(payload.get("prompt_in_checkin"))
                    if "prompt_in_checkin" in payload
                    else str(payload.get("cadence") or "daily").lower() != "as_needed"
                ),
            },
        )
    except ValueError as exc:
        raise ProposalError(str(exc), status_code=400) from exc
    return ProposalApplyResult(
        summary=f'Added tracker "{created["label"]}".',
        undo_payload={"tracker_id": created["id"], "label": created["label"]},
        data={"tracker": created},
        refresh_hints=["dashboard", "trackers"],
    )


def _undo_create_tracker(undo_payload: dict[str, Any], ctx: HealthProposalContext) -> ProposalApplyResult:
    tid = str(undo_payload.get("tracker_id") or "").strip()
    if not tid:
        raise ProposalError("Undo snapshot missing tracker_id.", status_code=400)
    deleted = ctx.db.delete_tracker(ctx.user_id, tid)
    label = str(undo_payload.get("label") or "tracker")
    return ProposalApplyResult(
        summary=f'Removed tracker "{label}".' if deleted else f'"{label}" was already removed.',
        data={"deleted": deleted, "tracker_id": tid},
        refresh_hints=["dashboard", "trackers"],
    )


def _apply_update_tracker(
    payload: dict[str, Any],
    ctx: HealthProposalContext,
    *,
    registry: ProposalRegistry | None = None,
) -> ProposalApplyResult:
    tid = str(payload.get("tracker_id") or "").strip()
    prev = ctx.db.get_tracker(ctx.user_id, tid) if tid else None
    if not prev and payload.get("key"):
        prev = ctx.db.get_tracker_by_key(ctx.user_id, str(payload["key"]))
    if not prev:
        raise ProposalError("Target custom tracker not found.", status_code=404)

    if registry is not None:
        raw_upd = registry.filter_allowed_fields("update_tracker", payload, exclude=("tracker_id", "key"))
    else:
        raw_upd = {
            k: v
            for k, v in payload.items()
            if k in UPDATE_TRACKER_ALLOWED_FIELDS and k not in {"tracker_id", "key"}
        }

    upd: dict[str, Any] = {}
    for k, v in raw_upd.items():
        if v is None:
            continue
        if k in {"active", "prompt_in_checkin"}:
            parsed_b = _coerce_optional_bool(v)
            if parsed_b is not None:
                upd[k] = parsed_b
        else:
            upd[k] = v

    updated = ctx.db.update_tracker(ctx.user_id, prev["id"], upd)
    if not updated:
        raise ProposalError("Target custom tracker not found.", status_code=404)
    previous_snapshot = {k: prev.get(k) for k in _UPDATE_TRACKER_UNDO_KEYS}
    return ProposalApplyResult(
        summary=f'Updated tracker "{updated["label"]}".',
        undo_payload={"tracker_id": prev["id"], "previous": previous_snapshot},
        data={"tracker": updated},
        refresh_hints=["dashboard", "trackers"],
    )


def _undo_update_tracker(undo_payload: dict[str, Any], ctx: HealthProposalContext) -> ProposalApplyResult:
    tid = str(undo_payload.get("tracker_id") or "").strip()
    previous = undo_payload.get("previous")
    if not tid or not isinstance(previous, dict):
        raise ProposalError("Undo snapshot is incomplete.", status_code=400)
    restored = ctx.db.update_tracker(ctx.user_id, tid, previous)
    if not restored:
        raise ProposalError("Target tracker no longer exists.", status_code=404)
    return ProposalApplyResult(
        summary=f'Restored "{restored["label"]}" to previous settings.',
        data={"tracker": restored},
        refresh_hints=["dashboard", "trackers"],
    )


class HealthProposalRegistry(ProposalRegistry):
    """ProposalRegistry subclass binding per-proposal metadata into HealthProposalContext."""

    @staticmethod
    def _bind_context(proposal: Mapping[str, Any] | ProposalEnvelope, context: Any) -> Any:
        if not isinstance(context, HealthProposalContext):
            return context
        if isinstance(proposal, ProposalEnvelope):
            raw_title = proposal.title
            raw_summary = proposal.summary
            raw_thread = str((proposal.meta or {}).get("thread_id") or "")
        elif isinstance(proposal, Mapping):
            raw_meta = proposal.get("meta")
            meta: Mapping[str, Any] = raw_meta if isinstance(raw_meta, Mapping) else {}
            raw_title = str(proposal.get("title") or "")
            raw_summary = str(proposal.get("summary") or "")
            raw_thread = str(proposal.get("thread_id") or meta.get("thread_id") or "")
        else:
            return context
        return replace(
            context,
            proposal_title=raw_title or context.proposal_title,
            proposal_summary=raw_summary or context.proposal_summary,
            thread_id=raw_thread or context.thread_id,
        )

    def apply_one(
        self,
        proposal: Mapping[str, Any] | ProposalEnvelope,
        *,
        context: Any = None,
        now: datetime | None = None,
        raise_on_error: bool = True,
    ) -> dict[str, Any]:
        res = super().apply_one(
            proposal,
            context=self._bind_context(proposal, context),
            now=now,
            raise_on_error=raise_on_error,
        )
        if res.get("ok") and isinstance(res.get("data"), dict) and "result" not in res["data"]:
            res["data"]["result"] = dict(res["data"])
        return res

    def undo_applied(
        self,
        proposal: Mapping[str, Any] | ProposalEnvelope,
        *,
        context: Any = None,
        now: datetime | None = None,
        window_seconds: float | None = None,
    ) -> dict[str, Any]:
        return super().undo_applied(
            proposal,
            context=self._bind_context(proposal, context),
            now=now,
            window_seconds=window_seconds,
        )


def build_proposal_registry(*, undo_window_seconds: float = 10.0) -> HealthProposalRegistry:
    """Create the canonical Health Tracker ProposalRegistry with 10-second compensating Undo."""
    registry = HealthProposalRegistry(
        app_key="health",
        fence_tag=PROPOSAL_FENCE_TAG,
        undo_window_seconds=undo_window_seconds,
    )

    registry.register(
        "start_experiment",
        description="Start a new regimen-linked medication or supplement trial in Meds → Linked Trials (requires regimen_id).",
        apply_fn=_apply_create_intervention,
        undo_fn=_undo_create_intervention,
        risk="low",
        refresh_hints=("dashboard", "meds"),
    )
    registry.register(
        "graduate_intervention",
        description="Mark a winning regimen-linked trial as Proven in Meds → Linked Trials.",
        apply_fn=_apply_graduate_intervention,
        undo_fn=_undo_update_intervention,
        risk="low",
        refresh_hints=("dashboard", "meds"),
    )
    registry.register(
        "update_intervention",
        description="Update a regimen-linked trial's title, rule, hypothesis, stage, target metric/biomarker, timing, duration, baseline window, or notes.",
        apply_fn=lambda payload, ctx: _apply_update_intervention(payload, ctx, registry=registry),
        undo_fn=_undo_update_intervention,
        risk="low",
        refresh_hints=("dashboard", "meds"),
        allowed_fields=UPDATE_INTERVENTION_ALLOWED_FIELDS,
    )
    registry.register(
        "add_doctor_question",
        description="Append a question to the user's clinician visit question list.",
        apply_fn=_apply_add_doctor_question,
        undo_fn=_undo_add_doctor_question,
        risk="low",
        refresh_hints=("profile", "doctor"),
    )
    registry.register(
        "update_health_notes",
        description="Append or update persistent Health Notes shared with the AI Advisor.",
        apply_fn=_apply_update_health_notes,
        undo_fn=_undo_update_health_notes,
        risk="low",
        refresh_hints=("profile",),
    )
    registry.register(
        "add_med_regimen",
        description="Add a medication or supplement to the user's regimen.",
        apply_fn=_apply_add_med_regimen,
        undo_fn=_undo_add_med_regimen,
        risk="low",
        refresh_hints=("dashboard", "meds"),
    )
    registry.register(
        "update_med_regimen",
        description="Update a medication or supplement regimen item (dated dose titration, schedule, intended effect, notes, or stop/reactivate).",
        apply_fn=lambda payload, ctx: _apply_update_med_regimen(payload, ctx, registry=registry),
        undo_fn=_undo_update_med_regimen,
        risk="low",
        refresh_hints=("dashboard", "meds"),
        allowed_fields=UPDATE_MED_REGIMEN_ALLOWED_FIELDS,
    )
    registry.register(
        "log_checkin_items",
        description="Batch-log meals, vitals, and medication stacks.",
        apply_fn=_apply_log_checkin_items,
        undo_fn=_undo_log_checkin_items,
        risk="low",
        refresh_hints=("dashboard", "entries", "vitals", "meds"),
    )
    registry.register(
        "set_nudge",
        description="Add a gentle temporary reminder chip to Today & Log.",
        apply_fn=_apply_set_nudge,
        undo_fn=_undo_set_nudge,
        risk="low",
        refresh_hints=("dashboard",),
    )
    registry.register(
        "create_tracker",
        description="Create an ongoing custom body/telemetry tracker (scale, number, or boolean; daily, multi-daily, or as-needed) that auto-exports to Habits.",
        apply_fn=_apply_create_tracker,
        undo_fn=_undo_create_tracker,
        risk="low",
        refresh_hints=("dashboard", "trackers"),
    )
    registry.register(
        "update_tracker",
        description="Update or pause an existing custom tracker's label, scale anchors, unit, cadence, aggregation, check-in prompt, or active state.",
        apply_fn=lambda payload, ctx: _apply_update_tracker(payload, ctx, registry=registry),
        undo_fn=_undo_update_tracker,
        risk="low",
        refresh_hints=("dashboard", "trackers"),
        allowed_fields=UPDATE_TRACKER_ALLOWED_FIELDS,
    )

    return registry
