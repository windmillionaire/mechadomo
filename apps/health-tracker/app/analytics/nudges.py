"""Logging routine baseline, Omni-Log gentle nudges, and evening push rundown formatter."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.analytics.series import _hour_of

_WEEKDAY_SHORT: dict[str, str] = {
    "monday": "Mon",
    "tuesday": "Tue",
    "wednesday": "Wed",
    "thursday": "Thu",
    "friday": "Fri",
    "saturday": "Sat",
    "sunday": "Sun",
}


def format_due_med_names(st: Mapping[str, Any]) -> tuple[list[str], str, str]:
    """Derive untaken medication name(s), short display name, and Today nudge label for a due stack."""
    raw_meds = st.get("meds") or []
    untaken = [
        str(m.get("name") or "").strip()
        for m in raw_meds
        if isinstance(m, Mapping) and not m.get("taken") and str(m.get("name") or "").strip()
    ]
    if not untaken and isinstance(st.get("med_names"), list):
        untaken = [str(n).strip() for n in st["med_names"] if str(n).strip()]

    slot = str(st.get("slot") or "").strip().lower()
    sched_day = str(st.get("schedule_day") or "").strip().lower()
    short_day = _WEEKDAY_SHORT.get(sched_day, sched_day[:3].capitalize() if sched_day else "")
    overdue = bool(st.get("overdue"))

    if untaken:
        base_name = untaken[0] if len(untaken) == 1 else f"{untaken[0]} +{len(untaken) - 1}"
        if slot == "weekly" and overdue and short_day:
            return untaken, f"{base_name} ({short_day})", f"{base_name} due ({short_day})"
        return untaken, base_name, f"{base_name} due"

    fallback_raw = str(st.get("display_name") or st.get("label") or f"{slot.replace('_', ' ').title()} meds").strip()
    short_lbl = fallback_raw.replace(" Medications", " meds")
    if slot == "weekly" and overdue and short_day and short_day not in short_lbl:
        return [], f"{short_lbl} ({short_day})", f"{short_lbl} due ({short_day})"
    return [], short_lbl, f"{short_lbl} due"


def compute_routine_and_nudges(
    *,
    profile: dict[str, Any],
    full_series: list[dict[str, Any]],
    entries: list[dict[str, Any]],
    vitals: list[dict[str, Any]],
    med_stacks: list[dict[str, Any]],
    eval_interventions: list[dict[str, Any]],
    today_str: str,
    local_hour: int = 12,
    checkin_thread: dict[str, Any] | None = None,
    checkin_thread_msg_count: int = 0,
    trackers: list[dict[str, Any]] | None = None,
    tracker_logs: list[dict[str, Any]] | None = None,
    daily_checkin: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Compute:
    1. Your 14-day logging rhythm (excluding today) so catch-up & nudges only care about what YOU track.
    2. Today's exact logged snapshot & deterministic open_items (meds, custom trackers, 14d routine gaps).
    3. Up to 4 quiet, actionable gentle nudges for the Omni-Log card.
    """
    # Prior 14 days (exclude today so today's gaps don't distort baseline)
    prior14 = [r for r in full_series if r["date"] < today_str][-14:]
    today_rec = full_series[-1] if (full_series and full_series[-1]["date"] == today_str) else {}

    def _cnt(pred) -> int:
        return sum(1 for r in prior14 if pred(r))

    routine_baseline = {
        "window_days": len(prior14),
        "logged_days": _cnt(lambda r: bool(r.get("has_any_log"))),
        "bp_days": _cnt(lambda r: r.get("bp_systolic") is not None),
        "bp_am_days": _cnt(lambda r: r.get("bp_sys_am") is not None),
        "bp_pm_days": _cnt(lambda r: r.get("bp_sys_pm") is not None),
        "weight_days": _cnt(lambda r: r.get("weight_lb") is not None),
        "sleep_days": _cnt(lambda r: r.get("sleep_hours") is not None),
        "meal_days": _cnt(lambda r: (r.get("meal_count") or 0) > 0),
        "activity_days": _cnt(lambda r: (r.get("active_min") or 0) > 0),
    }

    today_entries = [e for e in entries if str(e.get("local_date") or "")[:10] == today_str]
    today_vitals = [v for v in vitals if str(v.get("local_date") or "")[:10] == today_str and v.get("vital_type") != "checkin"]

    has_bp_am = today_rec.get("bp_sys_am") is not None
    has_bp_pm = today_rec.get("bp_sys_pm") is not None
    has_bp_any = today_rec.get("bp_systolic") is not None
    has_weight = today_rec.get("weight_lb") is not None
    has_sleep = today_rec.get("sleep_hours") is not None
    has_dinner = any(
        e.get("entry_type") == "meal"
        and (e.get("meal_slot") == "dinner" or _hour_of(str(e.get("occurred_at") or "")) >= 17)
        for e in today_entries
    )

    due_med_stacks = [
        st
        for st in med_stacks
        if (st.get("due_today") or st.get("overdue"))
        and int(st.get("taken_count") or 0) < int(st.get("total_count") or 0)
    ]

    evening_checkin_completed = bool(
        (daily_checkin and str(daily_checkin.get("completed_at") or "").strip())
        or (checkin_thread and str(checkin_thread.get("checkin_completed_at") or "").strip())
    )
    skipped_keys: list[str] = [
        str(k).strip() for k in ((daily_checkin or {}).get("skipped_keys") or []) if str(k).strip()
    ]
    skipped_set = set(skipped_keys)
    is_evening = local_hour >= 18

    # Deterministic open custom trackers due today (respecting skipped_keys)
    today_tlogs_by_tid: dict[str, list[dict[str, Any]]] = {}
    for tlog in tracker_logs or []:
        if str(tlog.get("local_date") or "")[:10] == today_str:
            today_tlogs_by_tid.setdefault(str(tlog.get("tracker_id") or ""), []).append(tlog)

    open_trackers: list[dict[str, Any]] = []
    for trk in trackers or []:
        if not trk.get("active", True) or not trk.get("prompt_in_checkin", True):
            continue
        cad = str(trk.get("cadence") or "daily")
        if cad not in {"daily", "multi_daily"}:
            continue
        skip_key = f"tracker:{trk['key']}"
        if skip_key in skipped_set:
            continue
        tlogs_today = today_tlogs_by_tid.get(str(trk["id"]), [])
        reason = ""
        if not tlogs_today:
            reason = "Not logged today"
        elif cad == "multi_daily" and local_hour >= 17:
            has_late = any(_hour_of(str(lg.get("occurred_at") or "")) >= 15 for lg in tlogs_today)
            if not has_late:
                reason = "No afternoon/evening reading"
        if reason:
            open_trackers.append(
                {
                    "id": trk["id"],
                    "key": trk["key"],
                    "label": trk["label"],
                    "input_type": trk["input_type"],
                    "scale_min": trk.get("scale_min", 1),
                    "scale_max": trk.get("scale_max", 5),
                    "scale_labels": trk.get("scale_labels") or {},
                    "unit": trk.get("unit") or "",
                    "cadence": cad,
                    "aggregation": trk.get("aggregation") or "avg",
                    "today_count": len(tlogs_today),
                    "reason": reason,
                    "skip_key": skip_key,
                }
            )

    # Deterministic 14-day rhythm gaps (only ask about items the user actually logs regularly)
    routine_gaps: list[dict[str, Any]] = []

    def _add_gap(gkey: str, label: str, detail: str, prefill: str) -> None:
        skey = f"gap:{gkey}"
        if skey in skipped_set:
            return
        routine_gaps.append(
            {
                "key": gkey,
                "label": label,
                "detail": detail,
                "prefill": prefill,
                "skip_key": skey,
            }
        )

    if routine_baseline["meal_days"] >= 4 and local_hour >= 17 and not has_dinner:
        _add_gap("dinner", "Dinner", f"Logged meals {routine_baseline['meal_days']}/14d", "Dinner: ")
    if routine_baseline["bp_pm_days"] >= 3 and local_hour >= 17 and not has_bp_pm:
        _add_gap("bp_pm", "Evening BP", f"Logged PM BP {routine_baseline['bp_pm_days']}/14d", "BP ")
    elif routine_baseline["bp_days"] >= 3 and local_hour < 17 and not has_bp_any:
        _add_gap("bp_am", "Blood pressure", f"Logged BP {routine_baseline['bp_days']}/14d", "BP ")
    if routine_baseline["sleep_days"] >= 4 and not has_sleep:
        _add_gap("sleep", "Last night's sleep", f"Logged sleep {routine_baseline['sleep_days']}/14d", "Slept ")
    if routine_baseline["weight_days"] >= 4 and not has_weight:
        _add_gap("weight", "Weight", f"Logged weight {routine_baseline['weight_days']}/14d", "Weight ")
    if routine_baseline["activity_days"] >= 5 and local_hour >= 17 and int(today_rec.get("active_min") or 0) == 0:
        _add_gap("activity", "Activity / Walk", f"Active {routine_baseline['activity_days']}/14d", "Walk ")

    meds_taken_today = [
        f"{m['name']} {m.get('dose') or ''}".strip()
        for st in med_stacks
        for m in (st.get("meds") or [])
        if m.get("taken")
    ]

    due_med_summary_rows: list[dict[str, Any]] = []
    for st in due_med_stacks:
        untaken_names, display_name, nudge_label = format_due_med_names(st)
        due_med_summary_rows.append(
            {
                "slot": st["slot"],
                "schedule_day": st.get("schedule_day") or "",
                "label": st["label"],
                "med_names": untaken_names,
                "display_name": display_name,
                "nudge_label": nudge_label,
                "overdue": bool(st.get("overdue")),
                "remaining": int(st["total_count"]) - int(st["taken_count"]),
            }
        )

    today_summary = {
        "date": today_str,
        "local_hour": local_hour,
        "has_bp_am": has_bp_am,
        "has_bp_pm": has_bp_pm,
        "has_bp_any": has_bp_any,
        "bp_systolic": today_rec.get("bp_systolic"),
        "bp_diastolic": today_rec.get("bp_diastolic"),
        "has_weight": has_weight,
        "weight_lb": today_rec.get("weight_lb"),
        "has_sleep": has_sleep,
        "sleep_hours": today_rec.get("sleep_hours"),
        "meal_count": int(today_rec.get("meal_count") or 0),
        "kcal_est": int(round(today_rec.get("kcal_est") or 0)),
        "protein_g": round(float(today_rec.get("protein_g") or 0), 1),
        "fiber_g": round(float(today_rec.get("fiber_g") or 0), 1),
        "sodium_mg": int(round(today_rec.get("sodium_mg") or 0)),
        "has_dinner": has_dinner,
        "active_min": int(today_rec.get("active_min") or 0),
        "walk_min": int(today_rec.get("walk_min") or 0),
        "caffeine_mg": int(today_rec.get("caffeine_mg") or 0),
        "std_drinks": float(today_rec.get("std_drinks") or 0),
        "meds_taken": meds_taken_today,
        "checkin_complete": evening_checkin_completed,
        "checkin_any": evening_checkin_completed,
        "entries_logged": [
            {
                "id": e.get("id") or "",
                "type": e.get("entry_type"),
                "title": e.get("title"),
                "meal_slot": e.get("meal_slot") or "",
                "duration_min": (e.get("metrics") or {}).get("duration_min"),
                "time": str(e.get("occurred_at") or "")[11:16],
            }
            for e in today_entries[:20]
        ],
        "vitals_logged": [
            {
                "type": v.get("vital_type"),
                "time": str(v.get("recorded_at") or "")[11:16],
                "time_of_day": v.get("time_of_day") or "",
                "weight_lb": v.get("weight_lb"),
                "systolic": v.get("systolic"),
                "diastolic": v.get("diastolic"),
                "sleep_hours": v.get("sleep_hours"),
            }
            for v in today_vitals[:20]
        ],
        "due_med_stacks": due_med_summary_rows,
        "skipped_keys": skipped_keys,
        "open_items": {
            "med_stacks": due_med_summary_rows,
            "trackers": open_trackers,
            "routine_gaps": routine_gaps,
        },
    }

    # Build up to 4 quiet, personalized Omni-Log nudges
    nudges: list[dict[str, Any]] = []

    def _add_nudge(item: dict[str, Any]) -> None:
        if len(nudges) >= 4:
            return
        if any(n["id"] == item["id"] for n in nudges):
            return
        nudges.append(item)

    # 1. Non-expired AI-authored / custom nudges (max 2)
    raw_custom = profile.get("nudge_notes") or []
    custom_added = 0
    for note in raw_custom:
        if custom_added >= 2:
            break
        if not isinstance(note, dict):
            continue
        exp = str(note.get("expires_on") or "").strip()[:10]
        if exp and exp < today_str:
            continue
        txt = str(note.get("text") or "").strip()
        if not txt:
            continue
        prefill = str(note.get("prefill") or "").strip()
        _add_nudge(
            {
                "id": f"custom:{note.get('id') or custom_added}",
                "nudge_note_id": str(note.get("id") or ""),
                "label": txt,
                "action": "prefill_omni" if prefill else "open_checkin",
                "prefill_text": prefill,
                "tone": "accent",
                "source": "advisor",
                "dismiss_key": f"custom:{note.get('id') or txt[:24]}",
            }
        )
        custom_added += 1

    # 2. Evening Check-In nudge after 6 PM if not yet completed
    if is_evening and not evening_checkin_completed:
        _add_nudge(
            {
                "id": "evening_checkin",
                "label": "Evening Check-In",
                "action": "open_checkin",
                "tone": "accent",
                "source": "routine",
                "dismiss_key": f"{today_str}:evening_checkin",
            }
        )

    # 3. Time-matched untaken scheduled med stacks
    for st in due_med_stacks:
        slot = st["slot"]
        is_relevant_slot = (
            (slot == "morning" and local_hour < 16)
            or (slot == "with_meals" and local_hour >= 11)
            or (slot in {"evening", "bedtime"} and local_hour >= 17)
            or (slot == "weekly")
        )
        if is_relevant_slot:
            sched_day = str(st.get("schedule_day") or "").strip().lower()
            _names, _disp, nudge_label = format_due_med_names(st)
            dismiss_suffix = f":{sched_day}" if sched_day else ""
            _add_nudge(
                {
                    "id": f"med:{slot}:{sched_day}",
                    "label": nudge_label,
                    "action": "log_med_stack",
                    "med_slot": slot,
                    "med_schedule_day": sched_day,
                    "tone": "warm" if st.get("overdue") else "neutral",
                    "source": "routine",
                    "dismiss_key": f"{today_str}:med:{slot}{dismiss_suffix}",
                }
            )
            break

    # 4. Blood pressure nudge (only if user tracks BP regularly or has a BP target & logged BP before)
    tracks_bp = routine_baseline["bp_days"] >= 3
    if tracks_bp:
        if local_hour < 14 and not has_bp_am and not has_bp_any:
            _add_nudge(
                {
                    "id": "bp_am",
                    "label": "Log morning BP",
                    "action": "prefill_omni",
                    "prefill_text": "BP ",
                    "tone": "neutral",
                    "source": "routine",
                    "dismiss_key": f"{today_str}:bp_am",
                }
            )
        elif local_hour >= 17 and not has_bp_pm and (routine_baseline["bp_pm_days"] >= 3 or not has_bp_any):
            _add_nudge(
                {
                    "id": "bp_pm",
                    "label": "Log evening BP",
                    "action": "prefill_omni",
                    "prefill_text": "BP ",
                    "tone": "neutral",
                    "source": "routine",
                    "dismiss_key": f"{today_str}:bp_pm",
                }
            )

    # 5. Morning weigh-in or sleep (only if regularly tracked)
    if local_hour < 12 and routine_baseline["weight_days"] >= 4 and not has_weight:
        _add_nudge(
            {
                "id": "weight_am",
                "label": "Log weight",
                "action": "prefill_omni",
                "prefill_text": "Weight ",
                "tone": "neutral",
                "source": "routine",
                "dismiss_key": f"{today_str}:weight_am",
            }
        )
    if local_hour < 14 and routine_baseline["sleep_days"] >= 4 and not has_sleep:
        _add_nudge(
            {
                "id": "sleep_am",
                "label": "Log sleep",
                "action": "prefill_omni",
                "prefill_text": "Slept ",
                "tone": "neutral",
                "source": "routine",
                "dismiss_key": f"{today_str}:sleep_am",
            }
        )

    # 6. First unlogged daily custom tracker (if slots remain)
    if open_trackers:
        ot = open_trackers[0]
        _add_nudge(
            {
                "id": f"tracker:{ot['key']}",
                "label": f"Log {ot['label']}",
                "action": "open_checkin",
                "tone": "neutral",
                "source": "routine",
                "dismiss_key": f"{today_str}:tracker:{ot['key']}",
            }
        )

    open_count = len(due_med_summary_rows) + len(open_trackers) + len(routine_gaps)

    return {
        "routine_baseline": routine_baseline,
        "today_summary": today_summary,
        "nudges": nudges,
        "evening_checkin": {
            "date": today_str,
            "local_hour": local_hour,
            "is_evening": is_evening,
            "completed": evening_checkin_completed,
            "open_count": open_count,
            "skipped_keys": skipped_keys,
            "thread_id": checkin_thread["id"] if checkin_thread else "",
            "has_messages": checkin_thread_msg_count > 0,
        },
    }

def build_evening_push_rundown(dashboard: dict[str, Any]) -> str:
    """Build a compact (<=250 char) evening push notification body with today's rundown & wrap-up questions."""
    ts = dashboard.get("today_summary") or {}
    rb = dashboard.get("routine_baseline") or {}
    skipped_set = set(ts.get("skipped_keys") or [])
    parts: list[str] = []

    meals = int(ts.get("meal_count") or 0)
    kcal = int(ts.get("kcal_est") or 0)
    if meals > 0:
        meal_lbl = f"{meals} meal" if meals == 1 else f"{meals} meals"
        parts.append(f"{meal_lbl} (~{kcal:,} kcal)" if kcal > 0 else meal_lbl)

    active_min = int(ts.get("active_min") or 0)
    if active_min > 0:
        parts.append(f"{active_min}m active")

    if ts.get("bp_systolic") is not None and ts.get("bp_diastolic") is not None:
        parts.append(f"BP {round(float(ts['bp_systolic']))}/{round(float(ts['bp_diastolic']))}")

    if ts.get("sleep_hours") is not None:
        sh = round(float(ts["sleep_hours"]), 1)
        parts.append(f"{sh:g}h sleep")

    if ts.get("weight_lb") is not None:
        parts.append(f"{round(float(ts['weight_lb']), 1):g} lb")

    std_drinks = float(ts.get("std_drinks") or 0)
    if std_drinks > 0:
        drk = f"{std_drinks:g}"
        parts.append(f"{drk} {'drink' if std_drinks == 1 else 'drinks'}")

    rundown = f"Today: {', '.join(parts)}." if parts else "Nothing logged yet today."

    asks: list[str] = []
    due_meds = ts.get("due_med_stacks") or []
    evening_meds = [m for m in due_meds if m.get("slot") in {"evening", "bedtime", "weekly"}]
    if evening_meds:
        m0 = evening_meds[0]
        med_names, display_name, _ = format_due_med_names(m0)
        if med_names or m0.get("display_name"):
            asks.append(display_name)
        else:
            asks.append(display_name.lower())
    open_items = ts.get("open_items") or {}
    for ot in (open_items.get("trackers") or [])[:1]:
        asks.append(str(ot.get("label") or "").lower())
    if meals > 0 and not ts.get("has_dinner") and "gap:dinner" not in skipped_set:
        asks.append("dinner")
    if int(rb.get("bp_pm_days") or 0) >= 3 and not ts.get("has_bp_pm") and "gap:bp_pm" not in skipped_set:
        asks.append("evening BP")

    if asks:
        question = f"Still open: {', '.join(asks[:2])}. Tap to wrap up."
    else:
        question = "Tap for your full rundown & evening wrap-up."

    full = f"{rundown} {question}".strip()
    if len(full) <= 250:
        return full
    # Trim rundown items from the end while keeping the question intact
    while len(parts) > 1:
        parts.pop()
        candidate = f"Today: {', '.join(parts)}. {question}".strip()
        if len(candidate) <= 250:
            return candidate
    return full[:249].rstrip() + "…"
