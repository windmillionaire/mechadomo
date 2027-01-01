"""Objective medication titration, dose-era comparison, and post-dose timing analytics."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from statistics import mean
from typing import Any

from app.analytics.series import build_daily_series

_OBJECTIVE_METRIC_SPECS: tuple[dict[str, Any], ...] = (
    {"key": "bp_sys_am", "label": "AM Systolic BP", "unit": "mmHg", "good_dir": "lower", "digits": 1, "domain": "bp", "sleep_lag": False},
    {"key": "bp_sys_pm", "label": "PM Systolic BP", "unit": "mmHg", "good_dir": "lower", "digits": 1, "domain": "bp", "sleep_lag": False},
    {"key": "bp_dia_am", "label": "AM Diastolic BP", "unit": "mmHg", "good_dir": "lower", "digits": 1, "domain": "bp", "sleep_lag": False},
    {"key": "bp_dia_pm", "label": "PM Diastolic BP", "unit": "mmHg", "good_dir": "lower", "digits": 1, "domain": "bp", "sleep_lag": False},
    {"key": "pulse", "label": "Resting Pulse", "unit": "bpm", "good_dir": "lower", "digits": 0, "domain": "bp", "sleep_lag": False},
    {"key": "awakenings", "label": "Night Awakenings", "unit": "/nt", "good_dir": "lower", "digits": 1, "domain": "sleep", "sleep_lag": True},
    {"key": "sleep_hours", "label": "Sleep Duration", "unit": "hrs", "good_dir": "higher", "digits": 2, "domain": "sleep", "sleep_lag": True},
    {"key": "hrv_ms", "label": "Overnight HRV", "unit": "ms", "good_dir": "higher", "digits": 1, "domain": "sleep", "sleep_lag": True},
    {"key": "resting_hr", "label": "Resting HR", "unit": "bpm", "good_dir": "lower", "digits": 0, "domain": "sleep", "sleep_lag": True},
    {"key": "weight_lb", "label": "Weight", "unit": "lb", "good_dir": "lower", "digits": 1, "domain": "body", "sleep_lag": False},
)

_DAYTIME_BUCKETS: tuple[tuple[str, str, float, float], ...] = (
    ("0_2h", "0–2h", 0.0, 2.0),
    ("2_6h", "2–6h", 2.0, 6.0),
    ("6_12h", "6–12h", 6.0, 12.0),
    ("12h_plus", "12h+ Trough", 12.0, 16.0001),
)

_BEDTIME_BUCKETS: tuple[tuple[str, str], ...] = (
    ("before_2130", "Taken <9:30 PM"),
    ("2130_2300", "Taken 9:30–11 PM"),
    ("after_2300", "Taken 11 PM+"),
    ("missed", "Missed night"),
)

_ERA_COLUMN_META: dict[str, dict[str, str]] = {
    "am_bp": {"key": "am_bp", "label": "AM BP", "domain": "bp"},
    "pm_bp": {"key": "pm_bp", "label": "PM BP", "domain": "bp"},
    "pulse": {"key": "pulse", "label": "Pulse", "domain": "bp"},
    "sleep_hours": {"key": "sleep_hours", "label": "Sleep", "domain": "sleep"},
    "awakenings": {"key": "awakenings", "label": "Awakenings", "domain": "sleep"},
    "hrv_ms": {"key": "hrv_ms", "label": "HRV", "domain": "sleep"},
    "resting_hr": {"key": "resting_hr", "label": "Resting HR", "domain": "sleep"},
    "weight_lb": {"key": "weight_lb", "label": "Weight", "domain": "body"},
    "symptom_rate_wk": {"key": "symptom_rate_wk", "label": "Symptoms", "domain": "symptom"},
}


def _parse_iso_date(raw: Any) -> date | None:
    s = str(raw or "").strip()[:10]
    if len(s) != 10:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _parse_local_datetime(raw: Any) -> datetime | None:
    """Parse YYYY-MM-DDTHH:MM(:SS) or YYYY-MM-DD HH:MM(:SS) into naive local datetime.

    Returns None when no explicit clock time is present so undated rows do not fabricate 0h deltas.
    """
    s = str(raw or "").strip()
    if len(s) < 16:
        return None
    sep = "T" if "T" in s else (" " if " " in s else "")
    if not sep:
        return None
    d_part, t_part = s.split(sep, 1)
    d = _parse_iso_date(d_part)
    if d is None:
        return None
    t_clean = t_part.strip()
    if len(t_clean) < 5 or t_clean[2] != ":":
        return None
    try:
        hh = int(t_clean[:2])
        mm = int(t_clean[3:5])
        ss = int(t_clean[6:8]) if len(t_clean) >= 8 and t_clean[5] == ":" else 0
    except ValueError:
        return None
    if not (0 <= hh <= 23 and 0 <= mm <= 59 and 0 <= ss <= 59):
        return None
    return datetime(d.year, d.month, d.day, hh, mm, ss)


def _round_val(val: float, digits: int) -> float | int:
    if digits <= 0:
        return int(round(val))
    return round(val, digits)


def _is_sleep_focused(med: dict[str, Any]) -> bool:
    slot = str(med.get("schedule_slot") or "").strip().lower()
    if slot in {"bedtime", "evening"}:
        return True
    blob = f"{med.get('intended_effect') or ''} {med.get('notes') or ''}".lower()
    return any(tok in blob for tok in ("sleep", "awaken", "insomnia", "hrv", "bedtime", "night"))


def _normalize_steps(med: dict[str, Any]) -> list[dict[str, str]]:
    raw_steps = sorted(
        (med.get("dose_history") or []),
        key=lambda s: (str(s.get("effective_on") or ""), str(s.get("created_at") or "")),
    )
    dedup: list[dict[str, str]] = []
    for st in raw_steps:
        eff = str(st.get("effective_on") or "").strip()[:10]
        if not _parse_iso_date(eff):
            continue
        item = {
            "id": str(st.get("id") or ""),
            "dose": str(st.get("dose") or "").strip(),
            "effective_on": eff,
            "change_reason": str(st.get("change_reason") or "").strip(),
        }
        if dedup and dedup[-1]["effective_on"] == eff:
            dedup[-1] = item
        else:
            dedup.append(item)

    started = str(med.get("started_on") or "").strip()[:10]
    if not dedup and _parse_iso_date(started):
        dedup.append(
            {
                "id": "",
                "dose": str(med.get("dose") or "").strip(),
                "effective_on": started,
                "change_reason": str(med.get("change_note") or "").strip(),
            }
        )
    return dedup


def _labs_spanning_step(
    labs: list[dict[str, Any]],
    eff_dt: date,
    *,
    max_span_days: int = 180,
) -> list[dict[str, Any]]:
    """Find numeric lab biomarkers with draws both on/before and after eff_dt."""
    pre_min = (eff_dt - timedelta(days=max_span_days)).isoformat()
    eff_s = eff_dt.isoformat()
    post_max = (eff_dt + timedelta(days=max_span_days)).isoformat()

    by_bio: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for lb in labs:
        bio = str(lb.get("biomarker") or "").strip()
        td = str(lb.get("test_date") or "")[:10]
        if not bio or not _parse_iso_date(td) or lb.get("value_num") is None:
            continue
        by_bio[bio.lower()].append(lb)

    spanning: list[dict[str, Any]] = []
    for rows in by_bio.values():
        rows.sort(key=lambda x: str(x.get("test_date") or ""))
        pre_rows = [r for r in rows if pre_min <= str(r.get("test_date") or "")[:10] <= eff_s]
        post_rows = [r for r in rows if eff_s < str(r.get("test_date") or "")[:10] <= post_max]
        if not pre_rows or not post_rows:
            continue
        pre = pre_rows[-1]
        post = post_rows[-1]
        pre_v = float(pre["value_num"])
        post_v = float(post["value_num"])
        diff = post_v - pre_v
        delta = round(diff, 2) if abs(diff) < 10 else round(diff, 1)
        spanning.append(
            {
                "biomarker": str(post.get("biomarker") or pre.get("biomarker") or ""),
                "unit": str(post.get("unit") or pre.get("unit") or ""),
                "pre_date": str(pre.get("test_date") or "")[:10],
                "pre_value": pre_v,
                "pre_text": str(pre.get("value_text") or pre_v),
                "pre_flag": str(pre.get("flag") or "normal"),
                "post_date": str(post.get("test_date") or "")[:10],
                "post_value": post_v,
                "post_text": str(post.get("value_text") or post_v),
                "post_flag": str(post.get("flag") or "normal"),
                "delta": delta,
            }
        )

    spanning.sort(key=lambda x: (x["post_flag"] == "normal" and x["pre_flag"] == "normal", x["biomarker"].lower()))
    return spanning[:6]


def _compute_titration_steps(
    *,
    med: dict[str, Any],
    steps: list[dict[str, str]],
    series_by_date: dict[str, dict[str, Any]],
    labs: list[dict[str, Any]],
    ref: date,
    sleep_focused: bool,
    sleep_lag: int,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []

    def _get_val(ds: str, metric_key: str, lag: int) -> float | None:
        if lag > 0:
            dt = _parse_iso_date(ds)
            if dt is None:
                return None
            target_ds = (dt + timedelta(days=lag)).isoformat()
        else:
            target_ds = ds
        rec = series_by_date.get(target_ds)
        if not rec:
            return None
        val = rec.get(metric_key)
        return float(val) if val is not None else None

    for idx, st in enumerate(steps):
        eff_dt = _parse_iso_date(st["effective_on"])
        if eff_dt is None:
            continue
        prev_dose = steps[idx - 1]["dose"] if idx > 0 else "Pre-start"
        new_dose = st["dose"] or str(med.get("dose") or "").strip() or "Active"
        is_start = idx == 0

        windows: dict[str, dict[str, Any]] = {}
        for span in (7, 14):
            pre_start_dt = eff_dt - timedelta(days=span)
            pre_end_dt = eff_dt - timedelta(days=1)
            post_start_dt = eff_dt
            post_end_dt = min(ref, eff_dt + timedelta(days=span - 1))

            pre_dates = [(pre_start_dt + timedelta(days=k)).isoformat() for k in range(span)]
            post_len = max(0, (post_end_dt - post_start_dt).days + 1)
            post_dates = [(post_start_dt + timedelta(days=k)).isoformat() for k in range(post_len)]

            pre_logged = sum(1 for d in pre_dates if series_by_date.get(d, {}).get("has_any_log"))
            post_logged = sum(1 for d in post_dates if series_by_date.get(d, {}).get("has_any_log"))

            metrics: list[dict[str, Any]] = []
            for spec in _OBJECTIVE_METRIC_SPECS:
                lag = sleep_lag if spec["sleep_lag"] else 0
                pre_vals = [v for d in pre_dates if (v := _get_val(d, spec["key"], lag)) is not None]
                post_vals = [v for d in post_dates if (v := _get_val(d, spec["key"], lag)) is not None]
                if not pre_vals and not post_vals:
                    continue
                digits = int(spec["digits"])
                pre_avg = _round_val(mean(pre_vals), digits) if pre_vals else None
                post_avg = _round_val(mean(post_vals), digits) if post_vals else None
                delta = (
                    _round_val(float(post_avg) - float(pre_avg), digits)
                    if (pre_avg is not None and post_avg is not None)
                    else None
                )
                n_pre = len(pre_vals)
                n_post = len(post_vals)
                small_sample = n_pre < 4 or n_post < 4
                if delta is None or delta == 0 or small_sample:
                    tone = "flat"
                else:
                    favorable = (delta > 0) if spec["good_dir"] == "higher" else (delta < 0)
                    tone = "pos" if favorable else "neg"

                metrics.append(
                    {
                        "key": spec["key"],
                        "label": spec["label"],
                        "unit": spec["unit"],
                        "domain": spec["domain"],
                        "good_dir": spec["good_dir"],
                        "pre_avg": pre_avg,
                        "post_avg": post_avg,
                        "delta": delta,
                        "n_pre": n_pre,
                        "n_post": n_post,
                        "small_sample": small_sample,
                        "tone": tone,
                        "lag_days": lag,
                    }
                )

            # Symptom rate (/wk) across logged days in pre vs post windows
            pre_sym_cnt = sum(int(series_by_date.get(d, {}).get("symptom_count") or 0) for d in pre_dates)
            post_sym_cnt = sum(int(series_by_date.get(d, {}).get("symptom_count") or 0) for d in post_dates)
            if pre_sym_cnt > 0 or post_sym_cnt > 0:
                pre_rate = round(pre_sym_cnt / max(1.0 / 7.0, pre_logged / 7.0), 1) if pre_logged > 0 else None
                post_rate = round(post_sym_cnt / max(1.0 / 7.0, post_logged / 7.0), 1) if post_logged > 0 else None
                delta_sym = (
                    round(post_rate - pre_rate, 1) if (pre_rate is not None and post_rate is not None) else None
                )
                small_sym = pre_logged < 4 or post_logged < 4
                if delta_sym is None or delta_sym == 0 or small_sym:
                    sym_tone = "flat"
                else:
                    sym_tone = "pos" if delta_sym < 0 else "neg"
                metrics.append(
                    {
                        "key": "symptom_rate_wk",
                        "label": "Symptoms / wk",
                        "unit": "/wk",
                        "domain": "symptom",
                        "good_dir": "lower",
                        "pre_avg": pre_rate,
                        "post_avg": post_rate,
                        "delta": delta_sym,
                        "n_pre": pre_logged,
                        "n_post": post_logged,
                        "pre_count": pre_sym_cnt,
                        "post_count": post_sym_cnt,
                        "small_sample": small_sym,
                        "tone": sym_tone,
                        "lag_days": 0,
                    }
                )

            domain_rank = (
                {"sleep": 0, "bp": 1, "symptom": 2, "body": 3}
                if sleep_focused
                else {"bp": 0, "symptom": 1, "sleep": 2, "body": 3}
            )
            key_order = {spec["key"]: i for i, spec in enumerate(_OBJECTIVE_METRIC_SPECS)}
            key_order["symptom_rate_wk"] = 99
            metrics.sort(
                key=lambda m: (
                    0 if (m["pre_avg"] is not None and m["post_avg"] is not None) else 1,
                    domain_rank.get(str(m["domain"]), 9),
                    key_order.get(str(m["key"]), 99),
                )
            )

            windows[str(span)] = {
                "span_days": span,
                "pre_start": pre_start_dt.isoformat(),
                "pre_end": pre_end_dt.isoformat(),
                "post_start": post_start_dt.isoformat(),
                "post_end": post_end_dt.isoformat(),
                "pre_logged_days": pre_logged,
                "post_logged_days": post_logged,
                "metrics": metrics,
            }

        results.append(
            {
                "step_id": st["id"],
                "effective_on": st["effective_on"],
                "prev_dose": prev_dose,
                "new_dose": new_dose,
                "change_reason": st["change_reason"],
                "is_start": is_start,
                "sleep_lag_days": sleep_lag,
                "windows": windows,
                "labs_spanning": _labs_spanning_step(labs, eff_dt),
            }
        )

    results.reverse()
    return results


def _compute_dose_eras(
    *,
    med: dict[str, Any],
    steps: list[dict[str, str]],
    med_events_for_med: list[dict[str, Any]],
    series: list[dict[str, Any]],
    series_by_date: dict[str, dict[str, Any]],
    sleep_focused: bool,
    sleep_lag: int,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    taken_dose_by_date: dict[str, str] = {}
    taken_dates: set[str] = set()
    missed_dates: set[str] = set()

    # Chronological ascending so latest taken event on a date wins
    for ev in sorted(med_events_for_med, key=lambda x: (str(x.get("local_date") or ""), str(x.get("taken_at") or ""))):
        ds = str(ev.get("local_date") or "")[:10]
        if not ds:
            continue
        st = str(ev.get("status") or "taken").strip().lower()
        if st == "taken":
            taken_dates.add(ds)
            d_txt = str(ev.get("dose") or "").strip()
            if d_txt:
                taken_dose_by_date[ds] = d_txt
        elif st in {"missed", "skipped"}:
            missed_dates.add(ds)

    started_s = str(med.get("started_on") or "").strip()[:10]
    if not started_s and steps:
        started_s = steps[0]["effective_on"]
    if not started_s and taken_dates:
        started_s = min(taken_dates)

    ended_s = str(med.get("ended_on") or "").strip()[:10] if not med.get("active") else ""
    start_dt = _parse_iso_date(started_s)
    pre_cutoff_s = (start_dt - timedelta(days=60)).isoformat() if start_dt else ""

    def _history_dose_for(ds: str) -> str:
        chosen = ""
        for st in steps:
            if st["effective_on"] <= ds:
                if st["dose"]:
                    chosen = st["dose"]
            else:
                break
        return chosen or str(med.get("dose") or "").strip() or "Active"

    buckets: dict[str, dict[str, Any]] = {}
    for row in series:
        ds = row["date"]
        if started_s and ds < started_s:
            if pre_cutoff_s and ds >= pre_cutoff_s and row.get("has_any_log"):
                b = buckets.setdefault(
                    "__pre__",
                    {"key": "__pre__", "dose": "", "dates": [], "taken_days": 0, "first_date": ds},
                )
                b["dates"].append(ds)
            continue

        if ended_s and ds > ended_s:
            continue
        if ds in missed_dates and ds not in taken_dates:
            continue
        if not row.get("has_any_log") and ds not in taken_dates:
            continue

        raw_dose = taken_dose_by_date.get(ds) or _history_dose_for(ds)
        norm_key = raw_dose.strip().lower() or "active"
        b = buckets.setdefault(
            norm_key,
            {"key": norm_key, "dose": raw_dose.strip() or "Active", "dates": [], "taken_days": 0, "first_date": ds},
        )
        b["dates"].append(ds)
        if ds in taken_dates:
            b["taken_days"] += 1

    def _lagged_rec(ds: str, lag: int) -> dict[str, Any] | None:
        if lag <= 0:
            return series_by_date.get(ds)
        dt = _parse_iso_date(ds)
        if dt is None:
            return None
        return series_by_date.get((dt + timedelta(days=lag)).isoformat())

    cur_dose_norm = str(med.get("dose") or "").strip().lower()
    ordered_keys = sorted(
        buckets.keys(),
        key=lambda k: (0 if k == "__pre__" else 1, buckets[k]["first_date"]),
    )
    non_pre_count = sum(1 for k in ordered_keys if k != "__pre__")

    eras: list[dict[str, Any]] = []
    populated_cols: set[str] = set()

    for key in ordered_keys:
        b = buckets[key]
        ds_list: list[str] = b["dates"]
        if not ds_list:
            continue

        am_sys = [float(r["bp_sys_am"]) for d in ds_list if (r := series_by_date.get(d)) and r.get("bp_sys_am") is not None]
        am_dia = [float(r["bp_dia_am"]) for d in ds_list if (r := series_by_date.get(d)) and r.get("bp_dia_am") is not None]
        pm_sys = [float(r["bp_sys_pm"]) for d in ds_list if (r := series_by_date.get(d)) and r.get("bp_sys_pm") is not None]
        pm_dia = [float(r["bp_dia_pm"]) for d in ds_list if (r := series_by_date.get(d)) and r.get("bp_dia_pm") is not None]
        pulses = [float(r["pulse"]) for d in ds_list if (r := series_by_date.get(d)) and r.get("pulse") is not None]
        weights = [float(r["weight_lb"]) for d in ds_list if (r := series_by_date.get(d)) and r.get("weight_lb") is not None]

        sleeps = [
            float(r["sleep_hours"])
            for d in ds_list
            if (r := _lagged_rec(d, sleep_lag)) and r.get("sleep_hours") is not None
        ]
        awks = [
            float(r["awakenings"])
            for d in ds_list
            if (r := _lagged_rec(d, sleep_lag)) and r.get("awakenings") is not None
        ]
        hrvs = [
            float(r["hrv_ms"])
            for d in ds_list
            if (r := _lagged_rec(d, sleep_lag)) and r.get("hrv_ms") is not None
        ]
        rhrs = [
            float(r["resting_hr"])
            for d in ds_list
            if (r := _lagged_rec(d, sleep_lag)) and r.get("resting_hr") is not None
        ]

        sym_count = sum(int(series_by_date.get(d, {}).get("symptom_count") or 0) for d in ds_list)
        logged_days = sum(1 for d in ds_list if series_by_date.get(d, {}).get("has_any_log"))
        sym_rate = round(sym_count / max(1.0 / 7.0, logged_days / 7.0), 1) if logged_days > 0 else None

        has_any_metric = any((am_sys, pm_sys, pulses, weights, sleeps, awks, hrvs, rhrs)) or sym_count > 0
        if not has_any_metric and key == "__pre__":
            continue

        if am_sys and am_dia:
            populated_cols.add("am_bp")
        if pm_sys and pm_dia:
            populated_cols.add("pm_bp")
        if pulses:
            populated_cols.add("pulse")
        if sleeps:
            populated_cols.add("sleep_hours")
        if awks:
            populated_cols.add("awakenings")
        if hrvs:
            populated_cols.add("hrv_ms")
        if rhrs:
            populated_cols.add("resting_hr")
        if weights:
            populated_cols.add("weight_lb")
        if sym_count > 0:
            populated_cols.add("symptom_rate_wk")

        is_current = bool(med.get("active") and key != "__pre__" and key == cur_dose_norm)
        if key == "__pre__":
            label = "Pre-start / Off"
        elif is_current:
            label = f"{b['dose']} (Current)"
        elif non_pre_count > 1:
            label = f"{b['dose']} (Prior)"
        else:
            label = b["dose"]

        eras.append(
            {
                "key": key,
                "label": label,
                "dose": b["dose"],
                "is_current": is_current,
                "start_date": ds_list[0],
                "end_date": ds_list[-1],
                "days_count": len(ds_list),
                "taken_days": b["taken_days"],
                "am_bp": {
                    "avg_sys": int(round(mean(am_sys))),
                    "avg_dia": int(round(mean(am_dia))),
                    "n": len(am_sys),
                }
                if (am_sys and am_dia)
                else None,
                "pm_bp": {
                    "avg_sys": int(round(mean(pm_sys))),
                    "avg_dia": int(round(mean(pm_dia))),
                    "n": len(pm_sys),
                }
                if (pm_sys and pm_dia)
                else None,
                "pulse": {"avg": int(round(mean(pulses))), "n": len(pulses)} if pulses else None,
                "sleep_hours": {"avg": round(mean(sleeps), 2), "n": len(sleeps)} if sleeps else None,
                "awakenings": {"avg": round(mean(awks), 1), "n": len(awks)} if awks else None,
                "hrv_ms": {"avg": round(mean(hrvs), 1), "n": len(hrvs)} if hrvs else None,
                "resting_hr": {"avg": int(round(mean(rhrs))), "n": len(rhrs)} if rhrs else None,
                "weight_lb": {"avg": round(mean(weights), 1), "n": len(weights)} if weights else None,
                "symptom_rate_wk": {"rate": sym_rate, "count": sym_count, "days": logged_days}
                if sym_rate is not None
                else None,
            }
        )

    col_priority = (
        ("sleep_hours", "awakenings", "hrv_ms", "resting_hr", "symptom_rate_wk", "am_bp", "pm_bp", "weight_lb", "pulse")
        if sleep_focused
        else ("am_bp", "pm_bp", "pulse", "symptom_rate_wk", "sleep_hours", "awakenings", "hrv_ms", "resting_hr", "weight_lb")
    )
    era_columns = [_ERA_COLUMN_META[c] for c in col_priority if c in populated_cols][:5]
    return eras, era_columns


def _compute_post_dose_timing(
    *,
    med: dict[str, Any],
    med_events_for_med: list[dict[str, Any]],
    vitals: list[dict[str, Any]],
    entries: list[dict[str, Any]],
    series: list[dict[str, Any]],
    series_by_date: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    slot = str(med.get("schedule_slot") or "morning").strip().lower()
    is_bedtime = slot in {"bedtime", "evening"}

    if is_bedtime:
        # Pair bedtime dosing clock buckets against next-morning (+1d lag) sleep continuity & recovery.
        taken_min_by_night: dict[str, int] = {}
        for ev in sorted(
            med_events_for_med,
            key=lambda x: (str(x.get("local_date") or ""), str(x.get("taken_at") or "")),
        ):
            if str(ev.get("status") or "taken").strip().lower() != "taken":
                continue
            dt = _parse_local_datetime(ev.get("taken_at"))
            if dt is None:
                continue
            mins = dt.hour * 60 + dt.minute
            # Cross-midnight safe: doses logged 00:00–03:59 belong to the night that started the previous date
            night_dt = dt.date() - timedelta(days=1) if dt.hour < 4 else dt.date()
            taken_min_by_night[night_dt.isoformat()] = mins

        sym_titles_by_date: dict[str, list[str]] = defaultdict(list)
        for e in entries:
            if e.get("entry_type") == "symptom":
                ds = str(e.get("local_date") or "")[:10]
                t = str(e.get("title") or "").strip()
                if ds and t:
                    sym_titles_by_date[ds].append(t)

        started_s = str(med.get("started_on") or "").strip()[:10]
        ended_s = str(med.get("ended_on") or "").strip()[:10] if not med.get("active") else ""

        raw_buckets: dict[str, dict[str, Any]] = {
            k: {
                "key": k,
                "label": lbl,
                "sleep_vals": [],
                "awk_vals": [],
                "hrv_vals": [],
                "rhr_vals": [],
                "symptoms": [],
                "n": 0,
            }
            for k, lbl in _BEDTIME_BUCKETS
        }

        for row in series:
            night_s = row["date"]
            if started_s and night_s < started_s:
                continue
            if ended_s and night_s > ended_s:
                continue
            night_dt = _parse_iso_date(night_s)
            if night_dt is None:
                continue
            next_s = (night_dt + timedelta(days=1)).isoformat()
            next_rec = series_by_date.get(next_s)
            if not next_rec:
                continue
            has_sleep_obj = any(
                next_rec.get(k) is not None for k in ("sleep_hours", "awakenings", "hrv_ms", "resting_hr")
            )
            if not has_sleep_obj:
                continue

            if night_s in taken_min_by_night:
                m = taken_min_by_night[night_s]
                if m < 4 * 60 or m >= 23 * 60:
                    bkey = "after_2300"
                elif m >= 21 * 60 + 30:
                    bkey = "2130_2300"
                else:
                    bkey = "before_2130"
            elif row.get("has_any_log"):
                bkey = "missed"
            else:
                continue

            b = raw_buckets[bkey]
            b["n"] += 1
            if next_rec.get("sleep_hours") is not None:
                b["sleep_vals"].append(float(next_rec["sleep_hours"]))
            if next_rec.get("awakenings") is not None:
                b["awk_vals"].append(float(next_rec["awakenings"]))
            if next_rec.get("hrv_ms") is not None:
                b["hrv_vals"].append(float(next_rec["hrv_ms"]))
            if next_rec.get("resting_hr") is not None:
                b["rhr_vals"].append(float(next_rec["resting_hr"]))
            b["symptoms"].extend(sym_titles_by_date.get(next_s, []))

        buckets_out: list[dict[str, Any]] = []
        total_pairs = 0
        for bkey, _lbl in _BEDTIME_BUCKETS:
            b = raw_buckets[bkey]
            total_pairs += b["n"]
            top_syms = [s for s, _cnt in Counter(b["symptoms"]).most_common(3)]
            buckets_out.append(
                {
                    "key": b["key"],
                    "label": b["label"],
                    "n": b["n"],
                    "sleep_hours": round(mean(b["sleep_vals"]), 2) if b["sleep_vals"] else None,
                    "awakenings": round(mean(b["awk_vals"]), 1) if b["awk_vals"] else None,
                    "hrv_ms": round(mean(b["hrv_vals"]), 1) if b["hrv_vals"] else None,
                    "resting_hr": int(round(mean(b["rhr_vals"]))) if b["rhr_vals"] else None,
                    "symptom_count": len(b["symptoms"]),
                    "top_symptoms": top_syms,
                }
            )

        return {
            "mode": "bedtime_sleep",
            "visible": total_pairs >= 4,
            "total_pairs": total_pairs,
            "avg_taken_time": "",
            "buckets": buckets_out,
        }

    # Daytime / morning / with_meals / PRN / weekly: pair med_events.taken_at with subsequent
    # timestamped BP/Pulse vitals and timestamped symptom entries within 0–16h (cross-midnight safe).
    taken_instants: list[datetime] = []
    taken_clock_mins: list[int] = []
    for ev in med_events_for_med:
        if str(ev.get("status") or "taken").strip().lower() != "taken":
            continue
        dt = _parse_local_datetime(ev.get("taken_at"))
        if dt is None:
            continue
        taken_instants.append(dt)
        taken_clock_mins.append(dt.hour * 60 + dt.minute)
    taken_instants.sort()

    avg_taken_time = ""
    if taken_clock_mins:
        avg_m = int(round(mean(taken_clock_mins)))
        avg_taken_time = f"{avg_m // 60:02d}:{avg_m % 60:02d}"

    def _hours_since_prior_dose(event_dt: datetime) -> float | None:
        prior: datetime | None = None
        for t_dt in taken_instants:
            if t_dt <= event_dt:
                prior = t_dt
            else:
                break
        if prior is None:
            return None
        diff_h = (event_dt - prior).total_seconds() / 3600.0
        if 0.0 <= diff_h <= 16.0:
            return diff_h
        return None

    def _bucket_for_hours(diff_h: float) -> str | None:
        for bkey, _lbl, lo, hi in _DAYTIME_BUCKETS:
            if lo <= diff_h < hi:
                return bkey
        return None

    day_raw: dict[str, dict[str, Any]] = {
        k: {
            "key": k,
            "label": lbl,
            "sys_vals": [],
            "dia_vals": [],
            "pulse_vals": [],
            "symptoms": [],
        }
        for k, lbl, _lo, _hi in _DAYTIME_BUCKETS
    }

    if taken_instants:
        for v in vitals:
            if v.get("vital_type") != "bp":
                continue
            if v.get("systolic") is None or v.get("diastolic") is None:
                continue
            v_dt = _parse_local_datetime(v.get("recorded_at"))
            if v_dt is None:
                continue
            diff_h = _hours_since_prior_dose(v_dt)
            if diff_h is None:
                continue
            bkey = _bucket_for_hours(diff_h)
            if not bkey:
                continue
            b = day_raw[bkey]
            b["sys_vals"].append(float(v["systolic"]))
            b["dia_vals"].append(float(v["diastolic"]))
            if v.get("pulse") is not None:
                b["pulse_vals"].append(float(v["pulse"]))

        for e in entries:
            if e.get("entry_type") != "symptom":
                continue
            e_dt = _parse_local_datetime(e.get("occurred_at"))
            if e_dt is None:
                continue
            diff_h = _hours_since_prior_dose(e_dt)
            if diff_h is None:
                continue
            bkey = _bucket_for_hours(diff_h)
            if not bkey:
                continue
            title = str(e.get("title") or "Symptom").strip()
            day_raw[bkey]["symptoms"].append(title)

    day_buckets_out: list[dict[str, Any]] = []
    total_pairs = 0
    bp_pairs = 0
    for bkey, _lbl, _lo, _hi in _DAYTIME_BUCKETS:
        b = day_raw[bkey]
        bp_n = len(b["sys_vals"])
        sym_n = len(b["symptoms"])
        n = bp_n + sym_n
        total_pairs += n
        bp_pairs += bp_n
        top_syms = [f"{cnt}× {name}" if cnt > 1 else name for name, cnt in Counter(b["symptoms"]).most_common(3)]
        day_buckets_out.append(
            {
                "key": b["key"],
                "label": b["label"],
                "n": n,
                "bp_n": bp_n,
                "avg_sys": int(round(mean(b["sys_vals"]))) if b["sys_vals"] else None,
                "avg_dia": int(round(mean(b["dia_vals"]))) if b["dia_vals"] else None,
                "avg_pulse": int(round(mean(b["pulse_vals"]))) if b["pulse_vals"] else None,
                "symptom_count": sym_n,
                "top_symptoms": top_syms,
            }
        )

    return {
        "mode": "daytime_bp_symptom",
        "visible": total_pairs >= 4,
        "total_pairs": total_pairs,
        "bp_pairs": bp_pairs,
        "avg_taken_time": avg_taken_time,
        "buckets": day_buckets_out,
    }


def compute_med_response(
    *,
    med: dict[str, Any],
    med_events: list[dict[str, Any]],
    vitals: list[dict[str, Any]],
    entries: list[dict[str, Any]],
    labs: list[dict[str, Any]],
    today: date | None = None,
) -> dict[str, Any]:
    """Compute objective before/after titration windows, dose-era matrix, and post-dose timing profile."""
    ref = today or date.today()
    med_id = str(med.get("id") or "")
    med_events_for_med = [ev for ev in med_events if str(ev.get("regimen_id") or "") == med_id]
    steps = _normalize_steps(med)

    # Compute enough daily history to cover pre-start baselines and all titration steps (90d–365d)
    candidate_dates: list[date] = []
    start_dt = _parse_iso_date(med.get("started_on"))
    if start_dt:
        candidate_dates.append(start_dt)
    for st in steps:
        st_dt = _parse_iso_date(st["effective_on"])
        if st_dt:
            candidate_dates.append(st_dt)
    for ev in med_events_for_med:
        ev_dt = _parse_iso_date(ev.get("local_date"))
        if ev_dt:
            candidate_dates.append(ev_dt)

    if candidate_dates:
        earliest = min(candidate_dates) - timedelta(days=35)
        span_days = max(90, min(365, (ref - earliest).days + 1))
    else:
        span_days = 90

    series = build_daily_series(entries, vitals, med_events, days=span_days, end_date=ref)
    series_by_date = {r["date"]: r for r in series}

    slot = str(med.get("schedule_slot") or "morning").strip().lower()
    sleep_focused = _is_sleep_focused(med)
    sleep_lag = 1 if slot in {"bedtime", "evening"} else 0

    titration_steps = _compute_titration_steps(
        med=med,
        steps=steps,
        series_by_date=series_by_date,
        labs=labs,
        ref=ref,
        sleep_focused=sleep_focused,
        sleep_lag=sleep_lag,
    )
    dose_eras, era_columns = _compute_dose_eras(
        med=med,
        steps=steps,
        med_events_for_med=med_events_for_med,
        series=series,
        series_by_date=series_by_date,
        sleep_focused=sleep_focused,
        sleep_lag=sleep_lag,
    )
    post_dose_timing = _compute_post_dose_timing(
        med=med,
        med_events_for_med=med_events_for_med,
        vitals=vitals,
        entries=entries,
        series=series,
        series_by_date=series_by_date,
    )

    default_step_date = titration_steps[0]["effective_on"] if titration_steps else ""

    return {
        "med": {
            "id": med_id,
            "name": str(med.get("name") or ""),
            "kind": str(med.get("kind") or "medication"),
            "dose": str(med.get("dose") or ""),
            "schedule_slot": slot,
            "active": bool(med.get("active")),
            "started_on": str(med.get("started_on") or ""),
            "ended_on": str(med.get("ended_on") or ""),
            "intended_effect": str(med.get("intended_effect") or ""),
        },
        "today": ref.isoformat(),
        "sleep_lag_days": sleep_lag,
        "default_step_date": default_step_date,
        "titration_steps": titration_steps,
        "dose_eras": dose_eras,
        "era_columns": era_columns,
        "post_dose_timing": post_dose_timing,
    }
