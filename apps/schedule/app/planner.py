"""Deterministic capacity math, horizon checks, and multi-day bin-packing for Schedule."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
TIER_PRIORITY = {"must": 0, "should": 1, "want": 2}
EFFORT_RANK = {"deep": 0, "medium": 1, "light": 2}
SLOT_ORDER = {"morning": 0, "afternoon": 1, "evening": 2, "anytime": 3}


def parse_iso_date(raw: str) -> date:
    return date.fromisoformat(raw)


def date_range_iso(start_iso: str, days: int) -> list[str]:
    start = parse_iso_date(start_iso)
    count = max(1, min(14, int(days)))
    return [(start + timedelta(days=i)).isoformat() for i in range(count)]


def format_minutes_short(minutes: int) -> str:
    mins = max(0, int(round(minutes)))
    if mins == 0:
        return "0m"
    hours, rem = divmod(mins, 60)
    if hours and rem:
        return f"{hours}h {rem}m"
    if hours:
        return f"{hours}h"
    return f"{rem}m"


def compute_day_capacity(
    date_iso: str,
    *,
    profile: dict[str, Any],
    preset: dict[str, Any] | None,
    day_setting: dict[str, Any] | None,
) -> dict[str, Any]:
    dt = parse_iso_date(date_iso)
    weekday = dt.weekday()  # 0=Mon..6=Sun
    setting = day_setting or {}
    energy = str(setting.get("energy") or "normal")
    raw_buffer = (
        preset.get("buffer_pct")
        if preset and preset.get("buffer_pct") is not None
        else profile.get("buffer_pct", 20)
    )
    buffer_pct = int(raw_buffer if raw_buffer is not None else 20)
    buffer_pct = max(0, min(50, buffer_pct))

    override_mins = setting.get("available_mins")
    if override_mins is not None:
        raw_mins = max(0, int(override_mins))
        is_override = True
    elif preset and isinstance(preset.get("weekday_mins"), dict):
        raw_mins = max(0, int(preset["weekday_mins"].get(str(weekday), profile.get("default_daily_mins", 240))))
        is_override = False
    else:
        raw_mins = max(0, int(profile.get("default_daily_mins", 240)))
        is_override = False

    # Base usable time reserves the realism buffer; a light-energy day nudges capacity down unless explicitly overridden
    if raw_mins == 0:
        usable_mins = 0
    else:
        effective_raw = raw_mins
        if not is_override and energy == "light":
            effective_raw = max(30, int(round(raw_mins * 0.75)))
        elif not is_override and energy == "high":
            effective_raw = min(600, int(round(raw_mins * 1.15)))
        usable_mins = max(15, int(round(effective_raw * (100 - buffer_pct) / 100.0)))

    # Merge recurring preset anchors for this weekday + one-off day anchors
    anchors: list[str] = []
    if preset and isinstance(preset.get("anchors"), list):
        for anc in preset["anchors"]:
            if not isinstance(anc, dict):
                continue
            days = anc.get("days") or []
            if weekday in days:
                title = str(anc.get("title") or "").strip()
                time_span = ""
                if anc.get("start_time") and anc.get("end_time"):
                    time_span = f" ({anc['start_time']}–{anc['end_time']})"
                elif anc.get("start_time"):
                    time_span = f" ({anc['start_time']})"
                if title:
                    anchors.append(f"{title}{time_span}")
    for one_off in setting.get("anchors") or []:
        txt = str(one_off or "").strip()
        if txt and txt not in anchors:
            anchors.append(txt)

    return {
        "date": date_iso,
        "weekday": weekday,
        "weekday_name": WEEKDAY_NAMES[weekday],
        "raw_mins": raw_mins,
        "buffer_pct": buffer_pct,
        "usable_mins": usable_mins,
        "energy": energy,
        "is_override": is_override,
        "is_off": raw_mins == 0,
        "anchors": anchors,
        "note": str(setting.get("note") or ""),
    }


def summarize_day(tasks: list[dict[str, Any]], capacity: dict[str, Any]) -> dict[str, Any]:
    planned_mins = 0
    done_mins = 0
    must_mins = 0
    should_mins = 0
    want_mins = 0
    open_count = 0
    done_count = 0
    deep_count = 0

    for t in tasks:
        status = t.get("status", "todo")
        mins = max(0, int(t.get("est_minutes") or 0))
        if status == "done":
            done_mins += mins
            done_count += 1
        elif status == "todo":
            planned_mins += mins
            open_count += 1
            tier = t.get("tier", "should")
            if tier == "must":
                must_mins += mins
            elif tier == "want":
                want_mins += mins
            else:
                should_mins += mins
            if t.get("effort") == "deep":
                deep_count += 1

    usable = int(capacity.get("usable_mins") or 0)
    raw = int(capacity.get("raw_mins") or 0)
    total_active = planned_mins + done_mins
    remaining = max(0, usable - total_active) if usable > 0 else 0
    over_by = max(0, total_active - usable)

    if raw == 0:
        status_label = "over" if total_active > 0 else "off"
        load_pct = 100 if total_active > 0 else 0
    elif total_active == 0:
        status_label = "empty"
        load_pct = 0
    else:
        load_pct = int(round((total_active / max(1, usable)) * 100))
        if total_active > usable:
            status_label = "over"
        elif load_pct >= 85:
            status_label = "full"
        else:
            status_label = "comfortable"

    return {
        "planned_mins": planned_mins,
        "done_mins": done_mins,
        "total_mins": total_active,
        "usable_mins": usable,
        "raw_mins": raw,
        "remaining_mins": remaining,
        "over_by_mins": over_by,
        "load_pct": min(load_pct, 200),
        "status": status_label,
        "open_count": open_count,
        "done_count": done_count,
        "deep_count": deep_count,
        "must_mins": must_mins,
        "should_mins": should_mins,
        "want_mins": want_mins,
    }


def analyze_horizon(
    day_capacities: list[dict[str, Any]],
    candidate_tasks: list[dict[str, Any]],
    *,
    existing_day_load: dict[str, int] | None = None,
) -> dict[str, Any]:
    existing_load = existing_day_load or {}
    total_usable = 0
    total_existing = 0
    open_day_capacities: list[dict[str, Any]] = []

    for cap in day_capacities:
        d = cap["date"]
        usable = int(cap.get("usable_mins") or 0)
        already = int(existing_load.get(d, 0))
        free = max(0, usable - already)
        total_usable += usable
        total_existing += already
        open_day_capacities.append({**cap, "already_planned_mins": already, "free_mins": free})

    active_candidates = [t for t in candidate_tasks if t.get("included", True)]
    total_candidate = sum(max(5, int(t.get("est_minutes") or 30)) for t in active_candidates)
    total_free = max(0, total_usable - total_existing)
    gap_mins = total_candidate - total_free

    must_mins = sum(int(t.get("est_minutes") or 30) for t in active_candidates if t.get("tier") == "must")
    should_mins = sum(int(t.get("est_minutes") or 30) for t in active_candidates if t.get("tier") == "should")
    want_mins = sum(int(t.get("est_minutes") or 30) for t in active_candidates if t.get("tier") == "want")

    big_tasks = [
        {"title": t["title"], "est_minutes": int(t.get("est_minutes") or 30)}
        for t in active_candidates
        if int(t.get("est_minutes") or 30) >= 75
    ]

    horizon_end = day_capacities[-1]["date"] if day_capacities else ""
    tight_deadlines = [
        {"title": t["title"], "due_date": t["due_date"], "est_minutes": int(t.get("est_minutes") or 30)}
        for t in active_candidates
        if t.get("due_date") and horizon_end and t["due_date"] <= horizon_end
    ]

    if gap_mins > 15:
        verdict = "over"
    elif total_free > 0 and total_candidate >= int(total_free * 0.85):
        verdict = "tight"
    else:
        verdict = "fits"

    return {
        "total_usable_mins": total_usable,
        "total_existing_mins": total_existing,
        "total_free_mins": total_free,
        "total_candidate_mins": total_candidate,
        "gap_mins": gap_mins,
        "verdict": verdict,
        "must_mins": must_mins,
        "should_mins": should_mins,
        "want_mins": want_mins,
        "has_want_time": want_mins > 0,
        "big_tasks": big_tasks,
        "tight_deadlines": tight_deadlines,
        "days": open_day_capacities,
    }


def _default_slot_for_task(task: dict[str, Any], existing_slots_used: dict[str, int]) -> str:
    explicit = str(task.get("time_slot") or task.get("preferred_slot") or "").strip().lower()
    if explicit in {"morning", "afternoon", "evening"}:
        return explicit
    tier = str(task.get("tier") or "should").lower()
    effort = str(task.get("effort") or "medium").lower()
    if effort == "deep":
        return "morning" if existing_slots_used.get("morning", 0) <= existing_slots_used.get("afternoon", 0) else "afternoon"
    if tier == "want":
        return "evening" if existing_slots_used.get("evening", 0) <= existing_slots_used.get("afternoon", 0) else "afternoon"
    return "anytime"


def pack_tasks_into_days(
    candidate_tasks: list[dict[str, Any]],
    day_capacities: list[dict[str, Any]],
    *,
    existing_day_load: dict[str, int] | None = None,
    existing_deep_count: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Deterministically spread candidate tasks across horizon days without overstuffing."""
    existing_load = existing_day_load or {}
    existing_deep = existing_deep_count or {}
    dates = [c["date"] for c in day_capacities]
    cap_by_date = {c["date"]: c for c in day_capacities}

    rem_mins: dict[str, int] = {}
    deep_counts: dict[str, int] = {}
    want_counts: dict[str, int] = {}
    slot_loads: dict[str, dict[str, int]] = {}
    assigned_by_day: dict[str, list[dict[str, Any]]] = {}

    for c in day_capacities:
        d = c["date"]
        usable = int(c.get("usable_mins") or 0)
        rem_mins[d] = max(0, usable - int(existing_load.get(d, 0)))
        deep_counts[d] = int(existing_deep.get(d, 0))
        want_counts[d] = 0
        slot_loads[d] = {"morning": 0, "afternoon": 0, "evening": 0, "anytime": 0}
        assigned_by_day[d] = []

    active = [dict(t) for t in candidate_tasks if t.get("included", True)]

    def _sort_key(item: dict[str, Any]) -> tuple[int, int, str, int, int]:
        pref = str(item.get("preferred_date") or item.get("scheduled_date") or "")
        has_pref = 0 if pref in cap_by_date else 1
        due = str(item.get("due_date") or "")
        has_due = 0 if due else 1
        tier_rank = TIER_PRIORITY.get(str(item.get("tier") or "should"), 1)
        effort_rank = EFFORT_RANK.get(str(item.get("effort") or "medium"), 1)
        mins = -int(item.get("est_minutes") or 30)
        return (has_pref, has_due, due or "9999-12-31", tier_rank, effort_rank * 1000 + mins)

    active.sort(key=_sort_key)

    overflow: list[dict[str, Any]] = []
    placed: list[dict[str, Any]] = []

    for idx, task in enumerate(active):
        mins = max(5, int(task.get("est_minutes") or 30))
        tier = str(task.get("tier") or "should")
        effort = str(task.get("effort") or "medium")
        due = str(task.get("due_date") or "")
        pref = str(task.get("preferred_date") or task.get("scheduled_date") or "")

        chosen_date = ""
        overflow_reason = ""

        # 1. Honor explicit preferred_date when it's in the horizon and not an Off day
        if pref in cap_by_date and not cap_by_date[pref].get("is_off"):
            if rem_mins[pref] >= mins or tier == "must":
                chosen_date = pref

        # 2. Otherwise score candidate days in the horizon
        if not chosen_date:
            eligible = [d for d in dates if not cap_by_date[d].get("is_off")]
            if due:
                before_due = [d for d in eligible if d <= due]
                if before_due:
                    eligible = before_due

            # Prefer days where the task fits inside remaining usable capacity (small 15m flex for Must-Do)
            flex = 15 if tier == "must" else 0
            fitting = [d for d in eligible if rem_mins[d] + flex >= mins]

            pool = fitting
            if not pool and tier == "must" and eligible:
                # Must-Do with an imminent deadline still gets placed on the least-overloaded eligible day
                pool = eligible

            if pool:
                def _day_score(
                    d: str,
                    *,
                    _effort: str = effort,
                    _tier: str = tier,
                    _due: str = due,
                ) -> tuple[float, int]:
                    cap = cap_by_date[d]
                    score = float(rem_mins[d])
                    # Avoid stacking multiple deep tasks on light days
                    if _effort == "deep":
                        if cap.get("energy") == "light":
                            score -= 90.0
                        score -= deep_counts[d] * 55.0
                    # Spread want-to items across days so every day feels balanced
                    if _tier == "want":
                        score -= want_counts[d] * 35.0
                    # Slightly favor earlier days for due items so they aren't left to the last minute
                    day_idx = dates.index(d)
                    if _due:
                        score -= day_idx * 10.0
                    else:
                        score -= day_idx * 4.0
                    return (score, -day_idx)

                chosen_date = max(pool, key=_day_score)
            else:
                overflow_reason = (
                    "All days in this range are at realistic capacity."
                    if eligible
                    else "No open days available in this range."
                )

        if chosen_date:
            slot = _default_slot_for_task(task, slot_loads[chosen_date])
            rem_mins[chosen_date] -= mins
            if effort == "deep":
                deep_counts[chosen_date] += 1
            if tier == "want":
                want_counts[chosen_date] += 1
            slot_loads[chosen_date][slot] = slot_loads[chosen_date].get(slot, 0) + mins

            placed_item = {
                **task,
                "draft_id": str(task.get("draft_id") or f"d_{idx + 1}"),
                "scheduled_date": chosen_date,
                "time_slot": slot,
                "overflow_reason": "",
            }
            assigned_by_day[chosen_date].append(placed_item)
            placed.append(placed_item)
        else:
            overflow_item = {
                **task,
                "draft_id": str(task.get("draft_id") or f"d_{idx + 1}"),
                "scheduled_date": "",
                "time_slot": "anytime",
                "overflow_reason": overflow_reason,
            }
            overflow.append(overflow_item)

    # Sort each day's draft tasks cleanly by slot then tier
    for d in dates:
        assigned_by_day[d].sort(
            key=lambda t: (
                SLOT_ORDER.get(str(t.get("time_slot") or "anytime"), 3),
                TIER_PRIORITY.get(str(t.get("tier") or "should"), 1),
                -int(t.get("est_minutes") or 30),
            )
        )

    return {
        "days": [
            {
                "date": c["date"],
                "weekday_name": c["weekday_name"],
                "capacity": c,
                "already_planned_mins": int(existing_load.get(c["date"], 0)),
                "draft_mins": sum(int(t.get("est_minutes") or 30) for t in assigned_by_day[c["date"]]),
                "tasks": assigned_by_day[c["date"]],
            }
            for c in day_capacities
        ],
        "placed": placed,
        "overflow": overflow,
    }
