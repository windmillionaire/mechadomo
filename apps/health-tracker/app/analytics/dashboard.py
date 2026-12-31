"""Dashboard KPI computation and clinician-ready doctor summary builder."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta
from statistics import mean
from typing import Any

from app.analytics.interventions import (
    compute_correlations,
    compute_timeline_markers,
    compute_timeline_spans,
    evaluate_interventions,
)
from app.analytics.nudges import compute_routine_and_nudges
from app.analytics.series import (
    _hour_of,
    build_daily_series,
    classify_bp_aha,
    find_urgent_bp_alert,
)


def compute_dashboard(
    *,
    profile: dict[str, Any],
    entries: list[dict[str, Any]],
    vitals: list[dict[str, Any]],
    meds: list[dict[str, Any]],
    med_events: list[dict[str, Any]],
    labs: list[dict[str, Any]],
    interventions: list[dict[str, Any]],
    checkins: list[dict[str, Any]],
    days: int = 30,
    today: date | None = None,
    local_hour: int = 12,
    checkin_thread: dict[str, Any] | None = None,
    checkin_thread_msg_count: int = 0,
) -> dict[str, Any]:
    ref = today or date.today()
    today_str = ref.isoformat()
    # Build 90-day series for robust correlations & baselines, slice requested window for charts
    full_series = build_daily_series(entries, vitals, med_events, days=max(90, days), end_date=ref)
    chart_series = full_series[-days:]
    last7 = full_series[-7:]
    prev7 = full_series[-14:-7]
    last30 = full_series[-30:]

    def _window_avg(rows: list[dict[str, Any]], key: str, digits: int = 1) -> float | None:
        vals = [float(r[key]) for r in rows if r.get(key) is not None]
        return round(mean(vals), digits) if vals else None

    latest_weight = next((r["weight_lb"] for r in reversed(full_series) if r["weight_lb"] is not None), None)
    latest_weight_ma7 = next((r["weight_ma7"] for r in reversed(full_series) if r["weight_ma7"] is not None), None)
    prev_weight_ma7 = next((r["weight_ma7"] for r in reversed(full_series[:-7]) if r["weight_ma7"] is not None), None)

    bp_sys_7d = _window_avg(last7, "bp_systolic", 0)
    bp_dia_7d = _window_avg(last7, "bp_diastolic", 0)
    bp_sys_30d = _window_avg(last30, "bp_systolic", 0)
    bp_dia_30d = _window_avg(last30, "bp_diastolic", 0)
    bp_sys_delta_7d_vs_30d = (
        int(bp_sys_7d) - int(bp_sys_30d)
        if (bp_sys_7d is not None and bp_sys_30d is not None)
        else None
    )
    bp_dia_delta_7d_vs_30d = (
        int(bp_dia_7d) - int(bp_dia_30d)
        if (bp_dia_7d is not None and bp_dia_30d is not None)
        else None
    )
    bp_aha = classify_bp_aha(bp_sys_7d, bp_dia_7d)
    sleep_7d = _window_avg(last7, "sleep_hours", 2)
    sleep_prev7 = _window_avg(prev7, "sleep_hours", 2)
    active_7d_total = int(sum(r["active_min"] for r in last7))
    energy_7d = _window_avg(last7, "energy", 1)

    # Top-8 frequent repeatable entries for 1-tap Quick-Repeat chips (H1)
    repeatable_types = {"meal", "activity", "caffeine", "alcohol", "water"}
    freq_buckets: dict[tuple[str, str], dict[str, Any]] = {}
    for e in entries:
        et = str(e.get("entry_type") or "").strip().lower()
        title = str(e.get("title") or "").strip()
        if et not in repeatable_types or not title:
            continue
        fkey = (et, title.lower())
        rec_ts = str(e.get("occurred_at") or e.get("local_date") or "")
        bucket_f = freq_buckets.get(fkey)
        if bucket_f is None:
            freq_buckets[fkey] = {"count": 1, "latest_ts": rec_ts, "latest": e}
        else:
            bucket_f["count"] += 1
            if rec_ts >= bucket_f["latest_ts"]:
                bucket_f["latest_ts"] = rec_ts
                bucket_f["latest"] = e
    freq_sorted = sorted(freq_buckets.values(), key=lambda b: (b["count"], b["latest_ts"]), reverse=True)
    frequent_entries = [
        {
            "entry_type": b["latest"]["entry_type"],
            "title": b["latest"]["title"],
            "meal_slot": b["latest"].get("meal_slot") or "",
            "tags": list(b["latest"].get("tags") or []),
            "metrics": dict(b["latest"].get("metrics") or {}),
            "count": b["count"],
            "last_date": str(b["latest"].get("local_date") or "")[:10],
        }
        for b in freq_sorted[:8]
    ]

    correlations = compute_correlations(full_series)
    eval_interventions, regression_alerts = evaluate_interventions(
        interventions,
        checkins,
        full_series,
        today=ref,
        med_events=med_events,
        labs=labs,
        meds=meds,
    )
    win_start = chart_series[0]["date"] if chart_series else today_str
    markers = compute_timeline_markers(meds, interventions, win_start)
    timeline_spans = compute_timeline_spans(meds, eval_interventions, win_start, today_str)
    urgent_bp = find_urgent_bp_alert(vitals, today=ref)

    # Today's med stack status (supports daily stacks, weekly weekday schedules & PRN quick-log)
    weekdays = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    today_wd_idx = ref.weekday()
    today_taken_by_regimen: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for me in med_events:
        if (
            me.get("local_date") == today_str
            and (me.get("status") or "taken") == "taken"
            and me.get("regimen_id")
        ):
            today_taken_by_regimen[me["regimen_id"]].append(me)
    for ev_list in today_taken_by_regimen.values():
        ev_list.sort(key=lambda x: str(x.get("taken_at") or x.get("created_at") or ""), reverse=True)

    stacks: dict[str, dict[str, Any]] = {}
    prn_meds: list[dict[str, Any]] = []
    for m in meds:
        if not m.get("active"):
            continue
        slot = m.get("schedule_slot") or "morning"
        if slot == "prn":
            evs_today = today_taken_by_regimen.get(m["id"], [])
            prn_meds.append(
                {
                    "id": m["id"],
                    "name": m["name"],
                    "dose": m["dose"],
                    "kind": m.get("kind") or "medication",
                    "notes": m.get("notes") or "",
                    "today_count": len(evs_today),
                    "latest_today_event_id": evs_today[0]["id"] if evs_today else "",
                    "latest_today_time": str(evs_today[0].get("taken_at") or "")[11:16] if evs_today else "",
                }
            )
            continue
        if slot == "weekly":
            sched_day = str(m.get("schedule_day") or "friday").strip().lower()
            if sched_day not in weekdays:
                sched_day = "friday"
            target_wd_idx = weekdays.index(sched_day)
            days_since_due = (today_wd_idx - target_wd_idx) % 7
            last_due_date = (ref - timedelta(days=days_since_due)).isoformat()
            weekly_ev = next(
                (
                    me
                    for me in med_events
                    if me.get("regimen_id") == m["id"]
                    and (me.get("status") or "taken") == "taken"
                    and str(me.get("local_date") or "") >= last_due_date
                ),
                None,
            )
            taken_this_week = weekly_ev is not None
            key = f"weekly:{sched_day}"
            bucket = stacks.setdefault(
                key,
                {
                    "slot": "weekly",
                    "schedule_day": sched_day,
                    "label": f"Weekly — {sched_day.capitalize()}",
                    "due_today": days_since_due == 0,
                    "overdue": days_since_due in {1, 2} and not taken_this_week,
                    "meds": [],
                    "taken_count": 0,
                    "total_count": 0,
                },
            )
            bucket["meds"].append(
                {
                    "id": m["id"],
                    "name": m["name"],
                    "dose": m["dose"],
                    "taken": taken_this_week,
                    "today_event_id": weekly_ev["id"] if weekly_ev else "",
                }
            )
            bucket["total_count"] += 1
            if taken_this_week:
                bucket["taken_count"] += 1
            else:
                if days_since_due in {1, 2}:
                    bucket["overdue"] = True
            continue

        bucket = stacks.setdefault(
            slot,
            {
                "slot": slot,
                "schedule_day": "",
                "label": f"{slot.replace('_', ' ').title()} Medications",
                "due_today": True,
                "overdue": False,
                "meds": [],
                "taken_count": 0,
                "total_count": 0,
            },
        )
        evs_today = today_taken_by_regimen.get(m["id"], [])
        taken = bool(evs_today)
        bucket["meds"].append(
            {
                "id": m["id"],
                "name": m["name"],
                "dose": m["dose"],
                "taken": taken,
                "today_event_id": evs_today[0]["id"] if evs_today else "",
            }
        )
        bucket["total_count"] += 1
        if taken:
            bucket["taken_count"] += 1

    today_rec = full_series[-1] if full_series else {}
    needs_review_count = sum(1 for e in entries if e.get("needs_review")) + sum(1 for v in vitals if v.get("needs_review"))
    med_stacks_list = list(stacks.values())
    checkin_ctx = compute_routine_and_nudges(
        profile=profile,
        full_series=full_series,
        entries=entries,
        vitals=vitals,
        med_stacks=med_stacks_list,
        eval_interventions=eval_interventions,
        today_str=today_str,
        local_hour=local_hour,
        checkin_thread=checkin_thread,
        checkin_thread_msg_count=checkin_thread_msg_count,
    )

    return {
        "today": today_str,
        "days": days,
        "kpis": {
            "latest_weight_lb": latest_weight,
            "weight_ma7_lb": latest_weight_ma7,
            "weight_delta_7d_lb": (
                round(latest_weight_ma7 - prev_weight_ma7, 1)
                if (latest_weight_ma7 is not None and prev_weight_ma7 is not None)
                else None
            ),
            "bp_sys_7d": int(bp_sys_7d) if bp_sys_7d is not None else None,
            "bp_dia_7d": int(bp_dia_7d) if bp_dia_7d is not None else None,
            "bp_sys_30d": int(bp_sys_30d) if bp_sys_30d is not None else None,
            "bp_dia_30d": int(bp_dia_30d) if bp_dia_30d is not None else None,
            "bp_sys_delta_7d_vs_30d": bp_sys_delta_7d_vs_30d,
            "bp_dia_delta_7d_vs_30d": bp_dia_delta_7d_vs_30d,
            "bp_aha_stage": bp_aha["stage"] if bp_aha else None,
            "bp_aha_tone": bp_aha["tone"] if bp_aha else None,
            "sleep_7d_hrs": sleep_7d,
            "sleep_delta_7d_hrs": (
                round(sleep_7d - sleep_prev7, 2) if (sleep_7d is not None and sleep_prev7 is not None) else None
            ),
            "active_7d_min": active_7d_total,
            "energy_7d": energy_7d,
            "today_kcal_est": today_rec.get("kcal_est", 0),
            "today_protein_g": today_rec.get("protein_g", 0),
            "today_fiber_g": today_rec.get("fiber_g", 0),
            "today_sodium_mg": today_rec.get("sodium_mg", 0),
            "today_high_sodium": bool(today_rec.get("high_sodium_day", False)),
            "today_has_high_sodium_meal": bool(today_rec.get("has_high_sodium_meal", False)),
            "today_high_sodium_meal_count": int(today_rec.get("high_sodium_meal_count") or 0),
            "today_active_min": today_rec.get("active_min", 0),
            "today_caffeine_mg": today_rec.get("caffeine_mg", 0),
            "today_late_caffeine_13": bool(today_rec.get("late_caffeine_13", False)),
            "today_std_drinks": today_rec.get("std_drinks", 0),
            "needs_review_count": needs_review_count,
            "playbook_count": sum(1 for i in eval_interventions if i["status"] == "playbook"),
            "testing_count": sum(1 for i in eval_interventions if i["status"] == "testing"),
            "ideas_count": sum(1 for i in eval_interventions if i["status"] == "idea"),
            "regression_count": len(regression_alerts),
        },
        "urgent_bp": urgent_bp,
        "frequent_entries": frequent_entries,
        "med_stacks": med_stacks_list,
        "prn_meds": prn_meds,
        "today_checkin": {
            "energy": today_rec.get("energy"),
            "mood": today_rec.get("mood"),
            "stress": today_rec.get("stress"),
        },
        "nudges": checkin_ctx["nudges"],
        "routine_baseline": checkin_ctx["routine_baseline"],
        "today_summary": checkin_ctx["today_summary"],
        "evening_checkin": checkin_ctx["evening_checkin"],
        "series": chart_series,
        "markers": markers,
        "timeline_spans": timeline_spans,
        "correlations": correlations,
        "interventions": eval_interventions,
        "regression_alerts": regression_alerts,
        "recent_labs_count": len(labs),
    }

def build_doctor_summary(
    *,
    profile: dict[str, Any],
    entries: list[dict[str, Any]],
    vitals: list[dict[str, Any]],
    meds: list[dict[str, Any]],
    med_events: list[dict[str, Any]],
    labs: list[dict[str, Any]],
    interventions: list[dict[str, Any]],
    checkins: list[dict[str, Any]],
    days: int = 90,
    labs_mode: str = "none",
    today: date | None = None,
) -> dict[str, Any]:
    """Build a clean, clinician-ready health summary (structured JSON + printable Markdown)."""
    ref = today or date.today()
    start_dt = ref - timedelta(days=days - 1)
    start_s = start_dt.isoformat()
    end_s = ref.isoformat()
    eff_labs_mode = labs_mode if labs_mode in {"none", "abnormal", "all"} else "none"

    series = build_daily_series(entries, vitals, med_events, days=days, end_date=ref)
    eval_ints, _ = evaluate_interventions(
        interventions,
        checkins,
        series,
        today=ref,
        med_events=med_events,
        labs=labs,
        meds=meds,
    )

    bp_rows = [
        v for v in vitals
        if v.get("vital_type") == "bp"
        and start_s <= str(v.get("local_date") or "") <= end_s
        and v.get("systolic") is not None
        and v.get("diastolic") is not None
    ]
    bp_am = [v for v in bp_rows if v.get("time_of_day") == "am" or _hour_of(str(v.get("recorded_at") or "")) < 12]
    bp_pm = [v for v in bp_rows if v not in bp_am]
    elevated_cnt = sum(1 for v in bp_rows if (v["systolic"] >= 130 or (v.get("diastolic") or 0) >= 80))
    urgent_cnt = sum(1 for v in bp_rows if (v["systolic"] >= 180 or (v.get("diastolic") or 0) >= 120))
    bp_pulses = [float(v["pulse"]) for v in bp_rows if v.get("pulse") is not None]

    def _bp_stat(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
        if not rows:
            return None
        return {
            "count": len(rows),
            "avg_sys": round(mean(float(r["systolic"]) for r in rows), 1),
            "avg_dia": round(mean(float(r["diastolic"]) for r in rows), 1),
            "max_sys": max(int(r["systolic"]) for r in rows),
            "min_sys": min(int(r["systolic"]) for r in rows),
            "max_dia": max(int(r["diastolic"]) for r in rows),
            "min_dia": min(int(r["diastolic"]) for r in rows),
        }

    bp_overall = _bp_stat(bp_rows)
    bp_aha = classify_bp_aha(bp_overall["avg_sys"], bp_overall["avg_dia"]) if bp_overall else None

    w_points = [float(r["weight_lb"]) for r in series if r["weight_lb"] is not None]
    sleep_points = [float(r["sleep_hours"]) for r in series if r["sleep_hours"] is not None]
    rhr_points = [float(r["resting_hr"]) for r in series if r.get("resting_hr") is not None]
    hrv_points = [float(r["hrv_ms"]) for r in series if r.get("hrv_ms") is not None]
    logged_series = [r for r in series if r["has_any_log"]]
    active_days = [float(r["active_min"]) for r in logged_series]

    meal_days = [r for r in series if (r.get("meal_count") or 0) > 0]
    kcal_vals = [float(r["kcal_est"]) for r in meal_days if (r.get("kcal_est") or 0) > 0]
    pro_vals = [float(r["protein_g"]) for r in meal_days if (r.get("protein_g") or 0) > 0]
    sod_vals = [float(r["sodium_mg"]) for r in meal_days if (r.get("sodium_mg") or 0) > 0]
    high_sod_days = sum(1 for r in meal_days if r.get("high_sodium_day"))
    total_drinks = sum(float(r.get("std_drinks") or 0) for r in series)
    alcohol_days = sum(1 for r in series if r.get("had_alcohol"))
    weeks_in_window = max(1.0, len(logged_series) / 7.0) if logged_series else max(1.0, days / 7.0)

    # 30-day med adherence per active scheduled med
    cutoff_30 = (ref - timedelta(days=29)).isoformat()
    active_meds = []
    for m in meds:
        if not m.get("active"):
            continue
        taken_days = len(
            {
                me["local_date"]
                for me in med_events
                if me.get("regimen_id") == m["id"] and me.get("status") == "taken" and me["local_date"] >= cutoff_30
            }
        )
        active_meds.append(
            {
                "name": m["name"],
                "kind": m["kind"],
                "dose": m["dose"],
                "schedule_slot": m["schedule_slot"],
                "schedule_day": m.get("schedule_day", ""),
                "started_on": m["started_on"],
                "adherence_30d_days": taken_days,
                "intended_effect": m.get("intended_effect", ""),
                "change_note": m.get("change_note", ""),
                "notes": m.get("notes", ""),
            }
        )

    # Recent regimen & trial changes inside the summary window (newest first)
    recent_changes: list[dict[str, str]] = []
    for m in meds:
        m_name = str(m.get("name") or "").strip()
        m_start = str(m.get("started_on") or "")[:10]
        m_end = str(m.get("ended_on") or "")[:10]
        steps = sorted(
            (m.get("dose_history") or []),
            key=lambda s: (str(s.get("effective_on") or ""), str(s.get("created_at") or "")),
        )
        if m_start and start_s <= m_start <= end_s:
            init_dose = str(steps[0].get("dose") or m.get("dose") or "").strip() if steps else str(m.get("dose") or "").strip()
            reason = str(m.get("intended_effect") or m.get("change_note") or m.get("notes") or "").strip()
            detail = f"Started {init_dose}".strip() if init_dose else "Started"
            if reason:
                detail = f"{detail} — {reason}"
            recent_changes.append({"date": m_start, "kind": "med_start", "title": m_name, "detail": detail})
        for idx in range(1, len(steps)):
            st_cur = steps[idx]
            st_prev = steps[idx - 1]
            eff = str(st_cur.get("effective_on") or "")[:10]
            if not eff or not (start_s <= eff <= end_s):
                continue
            prev_d = str(st_prev.get("dose") or "").strip()
            cur_d = str(st_cur.get("dose") or "").strip()
            step_txt = f"{prev_d} → {cur_d}" if (prev_d and cur_d and prev_d != cur_d) else f"Dose updated to {cur_d}"
            reason = str(st_cur.get("change_reason") or "").strip()
            detail = f"{step_txt} ({reason})" if reason else step_txt
            recent_changes.append({"date": eff, "kind": "med_dose", "title": m_name, "detail": detail})
        if not steps and m.get("change_note") and m_start and not (start_s <= m_start <= end_s):
            upd_dt = str(m.get("updated_at") or "")[:10]
            if upd_dt and start_s <= upd_dt <= end_s:
                recent_changes.append(
                    {"date": upd_dt, "kind": "med_dose", "title": m_name, "detail": str(m["change_note"]).strip()}
                )
        if not m.get("active") and m_end and start_s <= m_end <= end_s:
            reason = str(m.get("change_note") or m.get("notes") or "").strip()
            detail = f"Stopped {m.get('dose', '')}".strip()
            if reason:
                detail = f"{detail} — {reason}"
            recent_changes.append({"date": m_end, "kind": "med_stop", "title": m_name, "detail": detail})

    for iv in eval_ints:
        grad_dt = str(iv.get("graduated_at") or "")[:10]
        arch_dt = str(iv.get("archived_at") or "")[:10]
        if iv.get("status") == "playbook" and grad_dt and start_s <= grad_dt <= end_s:
            eff_txt = str(iv.get("proven_effect_summary") or iv.get("outcome_notes") or "Graduated to proven habits").strip()
            recent_changes.append({"date": grad_dt, "kind": "trial_graduated", "title": iv["title"], "detail": f"Kept as habit: {eff_txt}"})
        elif iv.get("status") == "archived" and arch_dt and start_s <= arch_dt <= end_s:
            note_txt = str(iv.get("outcome_notes") or iv.get("proven_effect_summary") or "Stopped after trial").strip()
            recent_changes.append({"date": arch_dt, "kind": "trial_archived", "title": iv["title"], "detail": f"Archived trial: {note_txt}"})

    recent_changes.sort(key=lambda c: c["date"], reverse=True)

    # Filter labs according to labs_mode (doctors usually already have labs they ordered)
    abnormal_labs = [lb for lb in labs if str(lb.get("flag") or "normal").lower() != "normal"]
    if eff_labs_mode == "all":
        selected_labs = labs[:50]
    elif eff_labs_mode == "abnormal":
        selected_labs = abnormal_labs[:50]
    else:
        selected_labs = []

    # Top symptoms in window
    sym_counts = Counter(
        e["title"]
        for e in entries
        if e.get("entry_type") == "symptom" and start_s <= str(e.get("local_date") or "") <= end_s
    )
    top_symptoms = [{"symptom": k, "count": v} for k, v in sym_counts.most_common(8)]

    playbook = [i for i in eval_ints if i["status"] == "playbook"]
    testing = [i for i in eval_ints if i["status"] == "testing"]

    summary_data = {
        "generated_on": end_s,
        "window_start": start_s,
        "window_end": end_s,
        "days": days,
        "labs_mode": eff_labs_mode,
        "labs_total_count": len(labs),
        "labs_abnormal_count": len(abnormal_labs),
        "profile": {
            "age": profile.get("age"),
            "sex": profile.get("sex"),
            "height_in": profile.get("height_in"),
            "units": profile.get("units") or "us",
            "goals_text": profile.get("goals_text", ""),
        },
        "blood_pressure": {
            "overall": bp_overall,
            "am": _bp_stat(bp_am),
            "pm": _bp_stat(bp_pm),
            "avg_pulse": round(mean(bp_pulses)) if bp_pulses else None,
            "aha_stage": bp_aha["stage"] if bp_aha else None,
            "aha_tone": bp_aha["tone"] if bp_aha else None,
            "pct_ge_130_80": round((elevated_cnt / len(bp_rows)) * 100, 1) if bp_rows else None,
            "urgent_ge_180_120_count": urgent_cnt,
        },
        "weight": {
            "count": len(w_points),
            "start_lb": round(w_points[0], 1) if w_points else None,
            "latest_lb": round(w_points[-1], 1) if w_points else None,
            "min_lb": round(min(w_points), 1) if w_points else None,
            "max_lb": round(max(w_points), 1) if w_points else None,
            "change_lb": round(w_points[-1] - w_points[0], 1) if len(w_points) >= 2 else None,
        },
        "sleep": {
            "count": len(sleep_points),
            "avg_hours": round(mean(sleep_points), 2) if sleep_points else None,
            "nights_under_6h": sum(1 for s in sleep_points if s < 6.0),
            "avg_rhr": round(mean(rhr_points)) if rhr_points else None,
            "avg_hrv_ms": round(mean(hrv_points)) if hrv_points else None,
        },
        "activity": {
            "avg_daily_min": round(mean(active_days), 1) if active_days else None,
            "avg_weekly_min": round(mean(active_days) * 7, 0) if active_days else None,
        },
        "nutrition": {
            "logged_days": len(meal_days),
            "avg_kcal": round(mean(kcal_vals)) if kcal_vals else None,
            "avg_protein_g": round(mean(pro_vals)) if pro_vals else None,
            "avg_sodium_mg": round(mean(sod_vals)) if sod_vals else None,
            "high_sodium_days": high_sod_days,
            "alcohol_days": alcohol_days,
            "avg_weekly_drinks": round(total_drinks / weeks_in_window, 1) if logged_series else None,
        },
        "active_medications": active_meds,
        "recent_changes": recent_changes,
        "recent_labs": selected_labs,
        "symptoms": top_symptoms,
        "playbook_interventions": [
            {
                "title": i["title"],
                "effect": i["proven_effect_summary"],
                "adherence_30d": f"{i['adherence_30d_done']}/{i['adherence_30d_total']}",
            }
            for i in playbook
        ],
        "active_experiments": [
            {
                "title": i["title"],
                "start_date": i["start_date"],
                "delta": i["delta"],
                "unit": i["metric_unit"],
                "metric_label": i["metric_label"],
            }
            for i in testing
        ],
        "doctor_questions": profile.get("doctor_questions") or [],
    }

    # Render clean printable Markdown matching the selected timeframe & labs_mode
    lines = [
        f"# Personal Health Summary ({start_s} to {end_s})",
        "",
        f"- **Generated:** {end_s} · **Window:** Last {days} days",
    ]
    if profile.get("age") or profile.get("height_in"):
        meta_bits = []
        if profile.get("age"):
            meta_bits.append(f"Age {profile['age']}")
        if profile.get("sex"):
            meta_bits.append(str(profile["sex"]))
        if profile.get("height_in"):
            h = float(profile["height_in"])
            meta_bits.append(f"{int(h // 12)}'{int(round(h % 12))}\"")
        lines.append("- **Profile:** " + " · ".join(meta_bits))
    if profile.get("goals_text"):
        lines.append(f"- **Goals:** {profile['goals_text']}")

    lines.extend(["", "## Blood Pressure"])
    if bp_overall:
        stage_suffix = f" ({bp_aha['stage']})" if bp_aha else ""
        pulse_suffix = f" · Avg pulse {summary_data['blood_pressure']['avg_pulse']} bpm" if summary_data["blood_pressure"]["avg_pulse"] else ""
        lines.append(
            f"- **Overall ({bp_overall['count']} readings):** {bp_overall['avg_sys']}/{bp_overall['avg_dia']} mmHg{stage_suffix}"
            f" (systolic range {bp_overall['min_sys']}–{bp_overall['max_sys']}; "
            f"{summary_data['blood_pressure']['pct_ge_130_80']}% ≥130/80{pulse_suffix})"
        )
        if summary_data["blood_pressure"]["am"]:
            am = summary_data["blood_pressure"]["am"]
            lines.append(f"- **Morning (AM, n={am['count']}):** {am['avg_sys']}/{am['avg_dia']} mmHg")
        if summary_data["blood_pressure"]["pm"]:
            pm = summary_data["blood_pressure"]["pm"]
            lines.append(f"- **Evening (PM, n={pm['count']}):** {pm['avg_sys']}/{pm['avg_dia']} mmHg")
        if urgent_cnt:
            lines.append(f"- **Urgent readings (≥180/120):** {urgent_cnt}")
    else:
        lines.append("- No blood pressure readings logged in this window.")

    lines.extend(["", "## Weight, Sleep & Activity"])
    if w_points:
        chg = summary_data["weight"]["change_lb"]
        chg_str = f" ({'+' if chg > 0 else ''}{chg} lb)" if chg is not None else ""
        lines.append(f"- **Weight:** Latest {summary_data['weight']['latest_lb']} lb{chg_str} across {len(w_points)} weigh-ins")
    if sleep_points:
        lines.append(
            f"- **Sleep:** Avg {summary_data['sleep']['avg_hours']} hrs/night "
            f"({len(sleep_points)} nights; {summary_data['sleep']['nights_under_6h']} nights <6h)"
        )
    if summary_data["activity"]["avg_weekly_min"] is not None:
        lines.append(f"- **Activity:** ~{int(summary_data['activity']['avg_weekly_min'])} active min/week")
    if summary_data["nutrition"]["avg_sodium_mg"] is not None or summary_data["nutrition"]["avg_weekly_drinks"] is not None:
        nut_bits = []
        if summary_data["nutrition"]["avg_sodium_mg"] is not None:
            nut_bits.append(f"~{summary_data['nutrition']['avg_sodium_mg']:,} mg/d sodium")
        if summary_data["nutrition"]["avg_weekly_drinks"] is not None:
            nut_bits.append(f"~{summary_data['nutrition']['avg_weekly_drinks']} drinks/wk")
        if nut_bits:
            lines.append(f"- **Diet & Alcohol:** {' · '.join(nut_bits)}")

    lines.extend(["", "## Active Medications & Supplements"])
    if active_meds:
        for m in active_meds:
            sched_txt = (
                f"weekly ({str(m['schedule_day']).capitalize()})"
                if m["schedule_slot"] == "weekly" and m.get("schedule_day")
                else m["schedule_slot"]
            )
            adh = (
                f" · 30d logged: {m['adherence_30d_days']} dose(s)"
                if m["schedule_slot"] == "weekly"
                else (f" · 30d logged: {m['adherence_30d_days']}d" if m["schedule_slot"] != "prn" else "")
            )
            lines.append(f"- **{m['name']}** {m['dose']} ({sched_txt}, started {m['started_on']}{adh})")
    else:
        lines.append("- None recorded.")

    if recent_changes:
        lines.extend(["", "## Recent Regimen & Trial Changes"])
        for ch in recent_changes[:12]:
            lines.append(f"- **{ch['date']}** · **{ch['title']}**: {ch['detail']}")

    if selected_labs:
        lab_heading = "## Flagged Lab Results" if eff_labs_mode == "abnormal" else "## Recent Lab Results"
        lines.extend(["", lab_heading])
        for lb in selected_labs:
            flag_txt = f" **[{lb['flag'].upper()}]**" if lb.get("flag") and lb["flag"] != "normal" else ""
            ref_low = lb.get("ref_low")
            ref_high = lb.get("ref_high")
            ref_txt = ""
            if ref_low is not None and ref_high is not None:
                ref_txt = f" (ref {ref_low:g}–{ref_high:g})"
            elif ref_high is not None:
                ref_txt = f" (ref <{ref_high:g})"
            elif ref_low is not None:
                ref_txt = f" (ref >{ref_low:g})"
            val_display = f"{lb.get('value_text') or (lb.get('value_num') if lb.get('value_num') is not None else '')}".strip()
            unit_txt = f" {lb['unit']}" if lb.get("unit") else ""
            panel_txt = f" [{lb['panel_name']}]" if lb.get("panel_name") and lb["panel_name"] not in {"General", "Lab Panel"} else ""
            note_txt = f" — _{lb['notes']}_" if lb.get("notes") else ""
            lines.append(
                f"- {lb['test_date']}{panel_txt} · **{lb['biomarker']}**: {val_display}{unit_txt}{ref_txt}{flag_txt}{note_txt}"
            )

    if top_symptoms:
        lines.extend(["", "## Logged Symptoms"])
        for s in top_symptoms:
            lines.append(f"- {s['symptom']} ({s['count']}×)")

    if playbook or testing:
        lines.extend(["", "## Lifestyle Habits & Experiments"])
        for p in playbook:
            lines.append(f"- **[Habit]** {p['title']} — {p['proven_effect_summary'] or 'Active habit'} (30d: {p['adherence_30d_done']}/{p['adherence_30d_total']})")
        for t in testing:
            lines.append(f"- **[Testing since {t['start_date']}]** {t['title']}")

    questions = profile.get("doctor_questions") or []
    if questions:
        lines.extend(["", "## Questions for My Clinician"])
        for q in questions:
            lines.append(f"- {q}")

    summary_data["markdown"] = "\n".join(lines)
    return summary_data
