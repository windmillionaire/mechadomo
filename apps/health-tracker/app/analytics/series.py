"""Daily health time-series aggregation, BP classification, and habit auto-detection."""

from __future__ import annotations

import re
from datetime import date, timedelta
from statistics import mean
from typing import Any

_MED_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify_med_name(raw: str) -> str:
    return _MED_SLUG_RE.sub("_", str(raw or "").strip().lower()).strip("_")[:32]


def slugify_substance_name(raw: str) -> str:
    return _MED_SLUG_RE.sub("_", str(raw or "").strip().lower()).strip("_")[:32]


METRIC_META: dict[str, dict[str, Any]] = {
    "sleep_hours": {"label": "Sleep Duration", "unit": "hrs", "good_dir": "higher", "digits": 2},
    "sleep_quality": {"label": "Sleep Quality", "unit": "/5", "good_dir": "higher", "digits": 2},
    "awakenings": {"label": "Night Awakenings", "unit": "/night", "good_dir": "lower", "digits": 1},
    "hrv_ms": {"label": "Overnight HRV", "unit": "ms", "good_dir": "higher", "digits": 1},
    "resting_hr": {"label": "Resting HR", "unit": "bpm", "good_dir": "lower", "digits": 1},
    "bp_systolic": {"label": "Systolic BP", "unit": "mmHg", "good_dir": "lower", "digits": 1},
    "bp_diastolic": {"label": "Diastolic BP", "unit": "mmHg", "good_dir": "lower", "digits": 1},
    "weight_lb": {"label": "Weight", "unit": "lb", "good_dir": "lower", "digits": 1},
    "active_min": {"label": "Active Minutes", "unit": "min", "good_dir": "higher", "digits": 0},
    "symptom_count": {"label": "Daily Symptoms", "unit": "/day", "good_dir": "lower", "digits": 1},
}

def _avg(vals: list[float]) -> float | None:
    clean = [float(v) for v in vals if v is not None]
    return mean(clean) if clean else None

def _round_avg(vals: list[float], ndigits: int = 1) -> float | None:
    avg = _avg(vals)
    return round(avg, ndigits) if avg is not None else None

def _hour_of(ts: str) -> int:
    if not ts or "T" not in ts:
        return 12
    try:
        return int(ts.split("T", 1)[1][:2])
    except (ValueError, IndexError):
        return 12

def _minutes_of(ts: str) -> int:
    if not ts or "T" not in ts:
        return 12 * 60
    try:
        tpart = ts.split("T", 1)[1]
        return int(tpart[:2]) * 60 + int(tpart[3:5])
    except (ValueError, IndexError):
        return 12 * 60


def _clock_hhmm_to_min(hhmm: str, *, bedtime_rollover: bool = False) -> int | None:
    raw = str(hhmm or "").strip()
    if not raw:
        return None
    if "T" in raw:
        raw = raw.split("T", 1)[1]
    if ":" not in raw:
        return None
    try:
        h = int(raw[:2])
        m = int(raw[3:5])
        if not (0 <= h <= 23 and 0 <= m <= 59):
            return None
        mins = h * 60 + m
        if bedtime_rollover and mins < 6 * 60:
            mins += 24 * 60
        return mins
    except (ValueError, IndexError):
        return None

def build_daily_series(
    entries: list[dict[str, Any]],
    vitals: list[dict[str, Any]],
    med_events: list[dict[str, Any]],
    *,
    trackers: list[dict[str, Any]] | None = None,
    tracker_logs: list[dict[str, Any]] | None = None,
    days: int = 90,
    end_date: date | None = None,
) -> list[dict[str, Any]]:
    """Aggregate raw entries, vitals, med_events & custom tracker logs into a clean sorted per-day series."""
    end_dt = end_date or date.today()
    start_dt = end_dt - timedelta(days=max(1, days - 1))
    tracker_list = [t for t in (trackers or []) if isinstance(t, dict) and t.get("id") and t.get("key")]
    trackers_by_id = {str(t["id"]): t for t in tracker_list}

    by_day: dict[str, dict[str, Any]] = {}
    cur = start_dt
    while cur <= end_dt:
        ds = cur.isoformat()
        by_day[ds] = {
            "date": ds,
            "weight_vals": [],
            "body_fat_vals": [],
            "bp_sys_vals": [],
            "bp_dia_vals": [],
            "bp_sys_am": [],
            "bp_dia_am": [],
            "bp_sys_pm": [],
            "bp_dia_pm": [],
            "pulse_vals": [],
            "sleep_hours_vals": [],
            "sleep_quality_vals": [],
            "awakenings_vals": [],
            "hrv_vals": [],
            "resting_hr_vals": [],
            "bedtime_mins": [],
            "wake_time_mins": [],
            "kcal_est": 0.0,
            "protein_g": 0.0,
            "fiber_g": 0.0,
            "sodium_mg": 0.0,
            "caffeine_mg": 0.0,
            "caffeine_times": [],
            "late_caffeine_13": False,
            "late_caffeine_14": False,
            "std_drinks": 0.0,
            "had_alcohol": False,
            "substance_count": 0,
            "had_substance": False,
            "substances": {},
            "dinner_times": [],
            "meal_times": [],
            "late_dinner": False,
            "dinner_after_1930": False,
            "high_sodium_tag": False,
            "high_sodium_meal_count": 0,
            "active_min": 0.0,
            "walk_min": 0.0,
            "meal_count": 0,
            "symptom_count": 0,
            "med_taken_count": 0,
            "meds_taken": {},
            "prn_med_count": 0,
            "prn_med_names": [],
            "tracker_readings": {},
            "has_any_log": False,
        }
        cur += timedelta(days=1)

    for v in vitals:
        ds = str(v.get("local_date") or "")[:10]
        rec = by_day.get(ds)
        if not rec:
            continue
        rec["has_any_log"] = True
        vt = v.get("vital_type")
        if vt == "weight":
            if v.get("weight_lb") is not None:
                rec["weight_vals"].append(float(v["weight_lb"]))
            if v.get("body_fat_pct") is not None:
                rec["body_fat_vals"].append(float(v["body_fat_pct"]))
        elif vt == "bp" and v.get("systolic") is not None and v.get("diastolic") is not None:
            s = float(v["systolic"])
            d = float(v["diastolic"])
            rec["bp_sys_vals"].append(s)
            rec["bp_dia_vals"].append(d)
            if v.get("time_of_day") == "am" or _hour_of(str(v.get("recorded_at") or "")) < 12:
                rec["bp_sys_am"].append(s)
                rec["bp_dia_am"].append(d)
            else:
                rec["bp_sys_pm"].append(s)
                rec["bp_dia_pm"].append(d)
            if v.get("pulse") is not None:
                rec["pulse_vals"].append(float(v["pulse"]))
        elif vt == "sleep":
            if v.get("sleep_hours") is not None:
                rec["sleep_hours_vals"].append(float(v["sleep_hours"]))
            if v.get("sleep_quality") is not None:
                rec["sleep_quality_vals"].append(float(v["sleep_quality"]))
            if v.get("awakenings") is not None:
                rec["awakenings_vals"].append(float(v["awakenings"]))
            if v.get("hrv_ms") is not None:
                rec["hrv_vals"].append(float(v["hrv_ms"]))
            if v.get("resting_hr") is not None:
                rec["resting_hr_vals"].append(float(v["resting_hr"]))
            bt = _clock_hhmm_to_min(str(v.get("bedtime") or ""), bedtime_rollover=True)
            if bt is not None:
                rec["bedtime_mins"].append(float(bt))
            wt = _clock_hhmm_to_min(str(v.get("wake_time") or ""))
            if wt is not None:
                rec["wake_time_mins"].append(float(wt))

    for e in entries:
        ds = str(e.get("local_date") or "")[:10]
        rec = by_day.get(ds)
        if not rec:
            continue
        rec["has_any_log"] = True
        et = e.get("entry_type")
        m = e.get("metrics") or {}
        tags = {str(t).lower() for t in (e.get("tags") or [])}
        occ = str(e.get("occurred_at") or "")
        mins_of_day = _minutes_of(occ)

        if et == "meal":
            rec["meal_count"] += 1
            rec["kcal_est"] += float(m.get("kcal") or 0)
            rec["protein_g"] += float(m.get("protein_g") or 0)
            rec["fiber_g"] += float(m.get("fiber_g") or 0)
            rec["sodium_mg"] += float(m.get("sodium_mg") or 0)
            if "T" in occ:
                rec["meal_times"].append(mins_of_day)
            if "high_sodium" in tags:
                rec["high_sodium_tag"] = True
                rec["high_sodium_meal_count"] += 1
            if e.get("meal_slot") == "dinner" or mins_of_day >= 18 * 60:
                if "T" in occ:
                    rec["dinner_times"].append(mins_of_day)
                if mins_of_day >= 20 * 60:
                    rec["late_dinner"] = True
                if mins_of_day > 19 * 60 + 30:
                    rec["dinner_after_1930"] = True
        elif et == "activity":
            dur = float(m.get("duration_min") or 0)
            rec["active_min"] += dur
            title_low = str(e.get("title") or "").lower()
            if "walk" in title_low or "walking" in tags or "walk" in tags:
                rec["walk_min"] += dur
        elif et == "caffeine":
            rec["caffeine_mg"] += float(m.get("caffeine_mg") or 95)
            rec["kcal_est"] += float(m.get("kcal") or 0)
            if "T" in occ:
                rec["caffeine_times"].append(mins_of_day)
            if mins_of_day >= 13 * 60:
                rec["late_caffeine_13"] = True
            if mins_of_day >= 14 * 60:
                rec["late_caffeine_14"] = True
        elif et == "alcohol":
            drinks = float(m.get("std_drinks") or 1.0)
            rec["std_drinks"] += drinks
            rec["kcal_est"] += float(m.get("kcal") or 0)
            if drinks > 0:
                rec["had_alcohol"] = True
        elif et == "substance":
            rec["substance_count"] += 1
            rec["had_substance"] = True
            raw_tags = e.get("tags") or []
            raw_sname = (
                str(m.get("substance_name") or "").strip()
                or (str(raw_tags[0]) if raw_tags else "")
                or str(e.get("title") or "").strip()
            )
            sslug = slugify_substance_name(raw_sname)
            if sslug:
                sub_map = rec["substances"]
                cur_s = sub_map.get(sslug)
                t_min = mins_of_day if "T" in occ else None
                dose_mg = float(m.get("dose_mg") or 0.0)
                if cur_s is None:
                    sub_map[sslug] = {
                        "name": str(m.get("substance_name") or e.get("title") or sslug).replace("_", " ").strip().title()[:48],
                        "count": 1,
                        "dose_mg": round(dose_mg, 2) if dose_mg > 0 else None,
                        "time_min": t_min,
                    }
                else:
                    cur_s["count"] += 1
                    if dose_mg > 0:
                        cur_s["dose_mg"] = round(float(cur_s.get("dose_mg") or 0.0) + dose_mg, 2)
                    if t_min is not None and (cur_s["time_min"] is None or t_min > cur_s["time_min"]):
                        cur_s["time_min"] = t_min
        elif et == "symptom":
            rec["symptom_count"] += 1

    for me in med_events:
        ds = str(me.get("local_date") or "")[:10]
        rec = by_day.get(ds)
        if rec and me.get("status") == "taken":
            rec["med_taken_count"] += 1
            rec["has_any_log"] = True
            is_prn = (not str(me.get("regimen_id") or "").strip()) or str(me.get("schedule_slot") or "").lower() == "prn"
            mname_clean = str(me.get("med_name") or "").strip()
            if is_prn:
                rec["prn_med_count"] += 1
                if mname_clean and mname_clean not in rec["prn_med_names"]:
                    rec["prn_med_names"].append(mname_clean)
            mslug = slugify_med_name(mname_clean)
            if mslug:
                taken_min = _clock_hhmm_to_min(str(me.get("taken_at") or ""))
                med_map = rec["meds_taken"]
                cur_m = med_map.get(mslug)
                if cur_m is None:
                    med_map[mslug] = {
                        "regimen_id": str(me.get("regimen_id") or ""),
                        "name": mname_clean,
                        "dose": str(me.get("dose") or "").strip(),
                        "is_prn": is_prn,
                        "taken": True,
                        "count": 1,
                        "time_min": taken_min,
                    }
                else:
                    cur_m["count"] += 1
                    if taken_min is not None and (cur_m["time_min"] is None or taken_min > cur_m["time_min"]):
                        cur_m["time_min"] = taken_min

    for tlog in tracker_logs or []:
        ds = str(tlog.get("local_date") or "")[:10]
        rec = by_day.get(ds)
        trk = trackers_by_id.get(str(tlog.get("tracker_id") or ""))
        if not rec or not trk:
            continue
        rec["has_any_log"] = True
        tkey = str(trk["key"])
        occ = str(tlog.get("occurred_at") or "")
        t_min = _clock_hhmm_to_min(occ)
        rec["tracker_readings"].setdefault(tkey, []).append(
            {
                "id": str(tlog.get("id") or ""),
                "occurred_at": occ,
                "time_min": t_min,
                "value": float(tlog["value_num"]),
                "note": str(tlog.get("note") or ""),
            }
        )

    series: list[dict[str, Any]] = []
    weight_window: list[float] = []
    for ds in sorted(by_day.keys()):
        r = by_day[ds]
        w = _avg(r["weight_vals"])
        if w is not None:
            weight_window.append(w)
            if len(weight_window) > 7:
                weight_window.pop(0)
        w_ma7 = round(mean(weight_window), 2) if weight_window else None

        day_trackers_out: dict[str, dict[str, Any]] = {}
        flat_tracker_vals: dict[str, float | None] = {}
        for trk in tracker_list:
            tkey = str(trk["key"])
            readings = sorted(
                r["tracker_readings"].get(tkey) or [],
                key=lambda x: str(x.get("occurred_at") or ""),
            )
            if not readings:
                flat_tracker_vals[f"tracker_{tkey}"] = None
                continue
            vals = [float(x["value"]) for x in readings]
            agg = str(trk.get("aggregation") or "avg")
            if agg == "sum":
                agg_v = round(sum(vals), 2)
            elif agg == "max":
                agg_v = round(max(vals), 2)
            elif agg == "latest":
                agg_v = round(vals[-1], 2)
            elif agg == "any":
                agg_v = 1.0 if any(v > 0 for v in vals) else 0.0
            else:
                agg_v = round(mean(vals), 2)
            day_trackers_out[tkey] = {
                "value": agg_v,
                "count": len(vals),
                "min": round(min(vals), 2),
                "max": round(max(vals), 2),
                "readings": readings,
            }
            flat_tracker_vals[f"tracker_{tkey}"] = agg_v

        series.append(
            {
                "date": ds,
                "weight_lb": round(w, 1) if w is not None else None,
                "weight_ma7": w_ma7,
                "body_fat_pct": _round_avg(r["body_fat_vals"], 1),
                "bp_systolic": _round_avg(r["bp_sys_vals"], 1),
                "bp_diastolic": _round_avg(r["bp_dia_vals"], 1),
                "bp_sys_am": _round_avg(r["bp_sys_am"], 1),
                "bp_dia_am": _round_avg(r["bp_dia_am"], 1),
                "bp_sys_pm": _round_avg(r["bp_sys_pm"], 1),
                "bp_dia_pm": _round_avg(r["bp_dia_pm"], 1),
                "pulse": _round_avg(r["pulse_vals"], 1),
                "sleep_hours": _round_avg(r["sleep_hours_vals"], 2),
                "sleep_quality": _round_avg(r["sleep_quality_vals"], 2),
                "awakenings": _round_avg(r["awakenings_vals"], 1),
                "hrv_ms": _round_avg(r["hrv_vals"], 1),
                "resting_hr": _round_avg(r["resting_hr_vals"], 1),
                "bedtime_min": _round_avg(r["bedtime_mins"], 0),
                "wake_time_min": _round_avg(r["wake_time_mins"], 0),
                "kcal_est": round(r["kcal_est"]),
                "protein_g": round(r["protein_g"], 1),
                "fiber_g": round(r["fiber_g"], 1),
                "sodium_mg": round(r["sodium_mg"]),
                "has_high_sodium_meal": bool(r["high_sodium_tag"]),
                "high_sodium_meal_count": int(r["high_sodium_meal_count"]),
                "high_sodium_day": bool(r["sodium_mg"] >= 2300 or (r["sodium_mg"] == 0 and r["high_sodium_tag"])),
                "caffeine_mg": round(r["caffeine_mg"]),
                "last_caffeine_time_min": max(r["caffeine_times"]) if r["caffeine_times"] else None,
                "late_caffeine_13": r["late_caffeine_13"],
                "late_caffeine_14": r["late_caffeine_14"],
                "std_drinks": round(r["std_drinks"], 1),
                "had_alcohol": r["had_alcohol"],
                "substance_count": r["substance_count"],
                "had_substance": r["had_substance"],
                "substances": r["substances"],
                "dinner_time_min": max(r["dinner_times"]) if r["dinner_times"] else None,
                "last_meal_time_min": max(r["meal_times"]) if r["meal_times"] else None,
                "late_dinner": r["late_dinner"],
                "dinner_after_1930": r["dinner_after_1930"],
                "active_min": round(r["active_min"]),
                "walk_min": round(r["walk_min"]),
                "meal_count": r["meal_count"],
                "symptom_count": r["symptom_count"],
                "med_taken_count": r["med_taken_count"],
                "meds_taken": r["meds_taken"],
                "prn_med_count": r["prn_med_count"],
                "prn_med_names": r["prn_med_names"],
                "trackers": day_trackers_out,
                **flat_tracker_vals,
                "has_any_log": r["has_any_log"],
            }
        )
    return series

ABSENCE_AUTO_RULES = frozenset(
    {
        "no_alcohol",
        "no_caffeine_after_13",
        "no_caffeine_after_14",
        "dinner_before_1930",
        "sodium_under_2300",
    }
)

def auto_detect_intervention_status(
    rule: str, day_rec: dict[str, Any] | None, *, is_today: bool = False
) -> str | None:
    """Infer daily adherence ('done' / 'on_track' / 'missed' / None) from Omni-Log & vitals."""
    if not rule or not day_rec:
        return None
    has_log = bool(day_rec.get("has_any_log"))
    if not has_log and not (is_today and rule in ABSENCE_AUTO_RULES):
        return None
    if rule == "no_caffeine_after_13":
        if day_rec.get("late_caffeine_13"):
            return "missed"
        return "on_track" if is_today else "done"
    if rule == "no_caffeine_after_14":
        if day_rec.get("late_caffeine_14"):
            return "missed"
        return "on_track" if is_today else "done"
    if rule == "no_alcohol":
        if day_rec.get("had_alcohol"):
            return "missed"
        return "on_track" if is_today else "done"
    if rule == "walk_30m":
        if (day_rec.get("walk_min") or 0) >= 25:
            return "done"
        return None if is_today else "missed"
    if rule == "activity_30m":
        if (day_rec.get("active_min") or 0) >= 25:
            return "done"
        return None if is_today else "missed"
    if rule == "dinner_before_1930":
        if day_rec.get("dinner_after_1930"):
            return "missed"
        if is_today:
            return "on_track"
        if day_rec.get("meal_count", 0) == 0:
            return None
        return "done"
    if rule == "protein_100g":
        if (day_rec.get("protein_g") or 0) >= 100:
            return "done"
        if is_today or day_rec.get("meal_count", 0) == 0:
            return None
        return "missed"
    if rule == "sodium_under_2300":
        if day_rec.get("high_sodium_day"):
            return "missed"
        if is_today:
            return "on_track"
        if day_rec.get("meal_count", 0) == 0:
            return None
        return "done"
    if rule == "sleep_7h":
        sh = day_rec.get("sleep_hours")
        if sh is None:
            return None
        return "done" if sh >= 7.0 else "missed"
    return None

def classify_bp_aha(sys_val: float | None, dia_val: float | None) -> dict[str, str] | None:
    """Classify average adult blood pressure into AHA/ACC clinical categories."""
    if sys_val is None or dia_val is None:
        return None
    s = float(sys_val)
    d = float(dia_val)
    if s >= 180 or d >= 120:
        return {"stage": "Crisis", "tone": "danger"}
    if s >= 140 or d >= 90:
        return {"stage": "Stage 2", "tone": "danger"}
    if s >= 130 or d >= 80:
        return {"stage": "Stage 1", "tone": "warn"}
    if s >= 120 and d < 80:
        return {"stage": "Elevated", "tone": "warn"}
    return {"stage": "Normal", "tone": "ok"}

def find_urgent_bp_alert(vitals: list[dict[str, Any]], *, days: int = 7, today: date | None = None) -> dict[str, Any] | None:
    """Flag hypertensive crisis range readings (>=180 systolic OR >=120 diastolic) in recent days."""
    ref = today or date.today()
    cutoff = (ref - timedelta(days=days)).isoformat()
    for v in vitals:
        if v.get("vital_type") != "bp":
            continue
        if str(v.get("local_date") or "") < cutoff:
            continue
        sys_v = v.get("systolic")
        dia_v = v.get("diastolic")
        if (sys_v is not None and sys_v >= 180) or (dia_v is not None and dia_v >= 120):
            sys_disp = sys_v if sys_v is not None else "—"
            dia_disp = dia_v if dia_v is not None else "—"
            return {
                "date": v["local_date"],
                "recorded_at": v.get("recorded_at", ""),
                "systolic": sys_v,
                "diastolic": dia_v,
                "message": (
                    f"Urgent BP reading logged ({sys_disp}/{dia_disp} mmHg on {v['local_date']}). "
                    "Readings ≥180/120 mmHg warrant prompt medical evaluation — recheck after 5 minutes of rest "
                    "and contact a clinician urgently (or seek emergency care if experiencing chest pain, "
                    "shortness of breath, vision changes, or neurological symptoms)."
                ),
            }
    return None
