"""Behavioral correlation discovery, intervention evaluation, and chart timeline markers."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable
from datetime import date, timedelta
from statistics import mean
from typing import Any, TypedDict

from app.analytics.series import METRIC_META, auto_detect_intervention_status


class _CorrelationSpec(TypedDict):
    id: str
    factor: str
    outcome_key: str
    outcome_label: str
    unit: str
    lag: int
    good_dir: str
    predicate: Callable[[dict[str, Any]], bool]
    yes_label: str
    no_label: str
    min_effect: float

def compute_correlations(series: list[dict[str, Any]], *, min_group_n: int = 4) -> list[dict[str, Any]]:
    """Compute sample-size-guarded, lag-aware behavioral -> outcome correlations."""
    # Map date -> index for next-day lag lookups
    pairs: list[_CorrelationSpec] = [
        {
            "id": "late_caffeine_sleep",
            "factor": "Caffeine after 1:00 PM",
            "outcome_key": "sleep_hours",
            "outcome_label": "Sleep Duration",
            "unit": "hrs",
            "lag": 1,
            "good_dir": "higher",
            "predicate": lambda d: bool(d["late_caffeine_13"]),
            "yes_label": "Days w/ afternoon caffeine",
            "no_label": "No caffeine after 1 PM",
            "min_effect": 0.2,
        },
        {
            "id": "alcohol_sleep",
            "factor": "Alcohol",
            "outcome_key": "sleep_hours",
            "outcome_label": "Sleep Duration",
            "unit": "hrs",
            "lag": 1,
            "good_dir": "higher",
            "predicate": lambda d: bool(d["had_alcohol"]),
            "yes_label": "Nights w/ alcohol",
            "no_label": "Alcohol-free nights",
            "min_effect": 0.2,
        },
        {
            "id": "walk_next_bp",
            "factor": "25+ min Activity / Walk",
            "outcome_key": "bp_systolic",
            "outcome_label": "Next-Morning Systolic BP",
            "unit": "mmHg",
            "lag": 1,
            "good_dir": "lower",
            "predicate": lambda d: (d["active_min"] or 0) >= 25,
            "yes_label": "After active days",
            "no_label": "After sedentary days",
            "min_effect": 2.0,
        },
        {
            "id": "sodium_next_bp",
            "factor": "High-Sodium Day",
            "outcome_key": "bp_systolic",
            "outcome_label": "Next-Morning Systolic BP",
            "unit": "mmHg",
            "lag": 1,
            "good_dir": "lower",
            "predicate": lambda d: bool(d["high_sodium_day"]),
            "yes_label": "After high-sodium days",
            "no_label": "After normal-sodium days",
            "min_effect": 2.0,
        },
        {
            "id": "walk_sleep",
            "factor": "25+ min Activity / Walk",
            "outcome_key": "sleep_hours",
            "outcome_label": "Sleep Duration",
            "unit": "hrs",
            "lag": 1,
            "good_dir": "higher",
            "predicate": lambda d: (d["active_min"] or 0) >= 25,
            "yes_label": "Active days",
            "no_label": "Sedentary days",
            "min_effect": 0.15,
        },
        {
            "id": "late_dinner_sleep",
            "factor": "Late Dinner (8 PM+)",
            "outcome_key": "sleep_hours",
            "outcome_label": "Sleep Duration",
            "unit": "hrs",
            "lag": 1,
            "good_dir": "higher",
            "predicate": lambda d: bool(d["late_dinner"]),
            "yes_label": "Late dinner nights",
            "no_label": "Earlier dinner nights",
            "min_effect": 0.2,
        },
        {
            "id": "sleep_energy",
            "factor": "7+ Hours Sleep",
            "outcome_key": "energy",
            "outcome_label": "Daily Energy",
            "unit": "/5",
            "lag": 0,
            "good_dir": "higher",
            "predicate": lambda d: d["sleep_hours"] is not None and d["sleep_hours"] >= 7.0,
            "yes_label": "Days w/ 7+ hr sleep",
            "no_label": "Days w/ <7 hr sleep",
            "min_effect": 0.35,
        },
    ]

    results: list[dict[str, Any]] = []
    n = len(series)
    for spec in pairs:
        yes_vals: list[float] = []
        no_vals: list[float] = []
        lag = spec["lag"]
        for i in range(n - lag):
            src = series[i]
            tgt = series[i + lag]
            if not src["has_any_log"]:
                continue
            val = tgt.get(spec["outcome_key"])
            if val is None:
                continue
            # Special guard for sleep_energy so days without sleep data aren't placed in "<7 hr"
            if spec["id"] == "sleep_energy" and src.get("sleep_hours") is None:
                continue
            if spec["predicate"](src):
                yes_vals.append(float(val))
            else:
                no_vals.append(float(val))

        if len(yes_vals) < min_group_n or len(no_vals) < min_group_n:
            continue

        avg_yes = mean(yes_vals)
        avg_no = mean(no_vals)
        delta = avg_yes - avg_no
        if abs(delta) < spec["min_effect"]:
            continue

        favorable = (delta > 0) if spec["good_dir"] == "higher" else (delta < 0)
        n1, n2 = len(yes_vals), len(no_vals)
        total_n = n1 + n2
        var1 = sum((x - avg_yes) ** 2 for x in yes_vals) / (n1 - 1) if n1 > 1 else 0.0
        var2 = sum((x - avg_no) ** 2 for x in no_vals) / (n2 - 1) if n2 > 1 else 0.0
        se = math.sqrt((var1 / n1) + (var2 / n2))
        t_stat = float("inf") if se == 0.0 else abs(delta) / se
        if n1 >= 8 and n2 >= 8 and t_stat >= 1.96:
            conf = "strong"
        elif total_n >= 14 and t_stat >= 1.0:
            conf = "moderate"
        else:
            conf = "emerging"
        sign = "+" if delta > 0 else ""
        digits = 1 if spec["unit"] == "mmHg" else 2

        unit_sep = "" if str(spec["unit"]).startswith("/") else " "
        results.append(
            {
                "id": spec["id"],
                "factor": spec["factor"],
                "outcome_key": spec["outcome_key"],
                "outcome_label": spec["outcome_label"],
                "unit": spec["unit"],
                "lag_days": lag,
                "avg_yes": round(avg_yes, digits),
                "avg_no": round(avg_no, digits),
                "n_yes": len(yes_vals),
                "n_no": len(no_vals),
                "delta": round(delta, digits),
                "favorable": favorable,
                "confidence": conf,
                "summary": (
                    f"{spec['yes_label']}: {round(avg_yes, digits)}{unit_sep}{spec['unit']} vs "
                    f"{spec['no_label']}: {round(avg_no, digits)}{unit_sep}{spec['unit']} "
                    f"({sign}{round(delta, digits)}{unit_sep}{spec['unit']}, n={len(yes_vals)} vs {len(no_vals)})"
                ),
            }
        )

    # Sort strongest / largest relative impact first
    order = {"strong": 0, "moderate": 1, "emerging": 2}
    results.sort(key=lambda r: (order.get(r["confidence"], 9), -abs(r["delta"])))
    return results

def evaluate_interventions(
    interventions: list[dict[str, Any]],
    checkins: list[dict[str, Any]],
    series: list[dict[str, Any]],
    *,
    today: date | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Evaluate all interventions (Playbook, Testing, Paused, Archived) with:
    - Manual + auto-detected daily status
    - Baseline vs. Experiment delta (for 'testing')
    - Rolling 7d/30d adherence, streak, & Regression / Drift Watch (for 'playbook')
    Returns (evaluated_interventions, regression_alerts).
    """
    ref = today or date.today()
    today_str = ref.isoformat()
    series_by_date = {d["date"]: d for d in series}

    manual_by_int: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for c in checkins:
        manual_by_int[c["intervention_id"]][c["local_date"]] = c

    evaluated: list[dict[str, Any]] = []
    regression_alerts: list[dict[str, Any]] = []

    for item in interventions:
        iid = item["id"]
        status = item["status"]
        metric_key = item.get("target_metric") or "sleep_hours"
        meta = METRIC_META.get(metric_key, {"label": metric_key, "unit": "", "good_dir": "higher", "digits": 2})
        target_dir = item.get("target_direction") or meta["good_dir"]
        auto_rule = item.get("auto_detect_rule") or ""
        lag = max(0, min(3, int(item.get("outcome_lag_days") or 0)))
        start_s = str(item.get("start_date") or today_str)[:10]
        try:
            start_dt = date.fromisoformat(start_s)
        except ValueError:
            start_dt = ref
        baseline_days = max(5, int(item.get("baseline_days") or 14))
        planned_days = 14
        if item.get("planned_end_date"):
            try:
                planned_days = max(1, (date.fromisoformat(item["planned_end_date"]) - start_dt).days)
            except ValueError:
                planned_days = 14

        if status == "idea":
            rec = dict(item)
            rec.update(
                {
                    "metric_label": meta["label"],
                    "metric_unit": meta["unit"],
                    "outcome_lag_days": lag,
                    "today_status": "idea",
                    "today_source": "",
                    "recent_dots": [],
                    "adherence_7d_done": 0,
                    "adherence_7d_total": 0,
                    "adherence_30d_done": 0,
                    "adherence_30d_total": 0,
                    "streak_days": 0,
                    "days_active": 0,
                    "planned_days": planned_days,
                    "baseline_avg": None,
                    "baseline_n": 0,
                    "during_avg": None,
                    "during_n": 0,
                    "delta": None,
                    "improving": None,
                    "regression_alert": None,
                }
            )
            evaluated.append(rec)
            continue

        def _day_status(
            ds: str, _iid: str = iid, _rule: str = auto_rule, _start: str = start_s
        ) -> tuple[str | None, str]:
            if ds < _start:
                return "pre_start", ""
            man = manual_by_int.get(_iid, {}).get(ds)
            if man:
                return str(man["status"]), str(man.get("source") or "manual")
            auto = auto_detect_intervention_status(_rule, series_by_date.get(ds), is_today=(ds == today_str))
            if auto:
                return auto, "auto"
            return None, ""

        today_status, today_source = _day_status(today_str)

        # Rolling 7-day & 30-day adherence + streak
        last7_days = [(ref - timedelta(days=k)).isoformat() for k in range(7)]
        last7_done = 0
        last7_tracked = 0
        recent_dots: list[dict[str, str]] = []
        for ds in reversed(last7_days):
            st, src = _day_status(ds)
            recent_dots.append({"date": ds, "status": st or "none", "source": src})
            if st in {"done", "missed", "partial"}:
                last7_tracked += 1
                if st == "done":
                    last7_done += 1

        last30_done = 0
        last30_tracked = 0
        for k in range(30):
            ds = (ref - timedelta(days=k)).isoformat()
            if ds < start_s:
                break
            st, _ = _day_status(ds)
            if st in {"done", "missed", "partial"}:
                last30_tracked += 1
                if st == "done":
                    last30_done += 1

        streak = 0
        for k in range(60):
            ds = (ref - timedelta(days=k)).isoformat()
            if ds < start_s:
                break
            st, _ = _day_status(ds)
            if st == "done":
                streak += 1
            elif k == 0 and st in (None, "on_track"):
                continue
            else:
                break

        # Baseline vs. During experiment comparison (lag-aware: day D pairs with day D + lag)
        base_start = (start_dt - timedelta(days=baseline_days)).isoformat()
        base_end = (start_dt - timedelta(days=1)).isoformat()
        base_vals: list[float] = []
        during_vals: list[float] = []
        adherent_metric_vals: list[float] = []
        recent7_metric_vals: list[float] = []
        recent7_set = set(last7_days)

        def _lagged_metric(ds: str, _lag: int = lag, _mkey: str = metric_key) -> float | None:
            if _lag == 0:
                target_ds = ds
            else:
                try:
                    target_ds = (date.fromisoformat(ds) + timedelta(days=_lag)).isoformat()
                except ValueError:
                    return None
            rec_t = series_by_date.get(target_ds)
            if not rec_t:
                return None
            val = rec_t.get(_mkey)
            return float(val) if val is not None else None

        for d in series:
            ds = d["date"]
            fval = _lagged_metric(ds)
            if fval is None:
                continue
            if base_start <= ds <= base_end:
                base_vals.append(fval)
            if ds >= start_s:
                during_vals.append(fval)
                st, _ = _day_status(ds)
                if st == "done":
                    adherent_metric_vals.append(fval)
            if ds in recent7_set:
                recent7_metric_vals.append(fval)

        base_avg = round(mean(base_vals), meta["digits"]) if base_vals else None
        during_avg = round(mean(during_vals), meta["digits"]) if during_vals else None
        delta = round(during_avg - base_avg, meta["digits"]) if (base_avg is not None and during_avg is not None) else None
        improving = None
        if delta is not None:
            improving = (delta > 0) if target_dir == "higher" else (delta < 0)

        # Regression / Drift Watch for Graduated Playbook Habits!
        regression_alert: dict[str, Any] | None = None
        if status == "playbook":
            adh_7_pct = (last7_done / max(1, last7_tracked)) if last7_tracked >= 3 else None
            adherent_avg = mean(adherent_metric_vals) if len(adherent_metric_vals) >= 4 else None
            recent7_avg = mean(recent7_metric_vals) if len(recent7_metric_vals) >= 3 else None
            metric_slip = None
            if adherent_avg is not None and recent7_avg is not None:
                diff = recent7_avg - adherent_avg
                # Slip = moving opposite of target_dir
                slipped = (diff < -0.25) if target_dir == "higher" else (diff > 2.0 if meta["unit"] == "mmHg" else diff > 0.3)
                if slipped:
                    metric_slip = round(diff, meta["digits"])

            if adh_7_pct is not None and adh_7_pct < 0.65:
                msg = f"Adherence slipped to {last7_done}/{last7_tracked} days this week"
                if metric_slip is not None:
                    sign = "+" if metric_slip > 0 else ""
                    msg += f" and {meta['label']} drifted {sign}{metric_slip} {meta['unit']} vs. adherent days"
                regression_alert = {
                    "intervention_id": iid,
                    "title": item["title"],
                    "severity": "warning" if metric_slip is not None else "info",
                    "adherence_7d": f"{last7_done}/{last7_tracked}",
                    "metric_slip": metric_slip,
                    "unit": meta["unit"],
                    "message": msg,
                }
                regression_alerts.append(regression_alert)

        days_active = max(0, (ref - start_dt).days + 1)

        rec = dict(item)
        rec.update(
            {
                "metric_label": meta["label"],
                "metric_unit": meta["unit"],
                "outcome_lag_days": lag,
                "today_status": today_status or "pending",
                "today_source": today_source,
                "recent_dots": recent_dots,
                "adherence_7d_done": last7_done,
                "adherence_7d_total": last7_tracked,
                "adherence_30d_done": last30_done,
                "adherence_30d_total": last30_tracked,
                "streak_days": streak,
                "days_active": days_active,
                "planned_days": planned_days,
                "baseline_avg": base_avg,
                "baseline_n": len(base_vals),
                "during_avg": during_avg,
                "during_n": len(during_vals),
                "delta": delta,
                "improving": improving,
                "regression_alert": regression_alert,
            }
        )
        evaluated.append(rec)

    return evaluated, regression_alerts

def compute_timeline_markers(
    meds: list[dict[str, Any]], interventions: list[dict[str, Any]], start_date: str
) -> list[dict[str, str]]:
    """Vertical markers for charts: med starts/stops & intervention start/graduation."""
    markers: list[dict[str, str]] = []
    for m in meds:
        if m.get("started_on") and m["started_on"] >= start_date:
            markers.append(
                {
                    "date": m["started_on"],
                    "kind": "med",
                    "label": f"Started {m['name']} {m.get('dose', '')}".strip(),
                }
            )
        if m.get("ended_on") and m["ended_on"] >= start_date:
            markers.append(
                {
                    "date": m["ended_on"],
                    "kind": "med",
                    "label": f"Stopped {m['name']}",
                }
            )
    for iv in interventions:
        if iv.get("start_date") and iv["start_date"] >= start_date and iv["status"] in {"testing", "playbook"}:
            markers.append(
                {
                    "date": iv["start_date"],
                    "kind": "intervention",
                    "label": f"Started: {iv['title']}",
                }
            )
        grad = str(iv.get("graduated_at") or "")[:10]
        if grad and grad >= start_date and iv["status"] == "playbook":
            markers.append(
                {
                    "date": grad,
                    "kind": "playbook",
                    "label": f"Graduated: {iv['title']}",
                }
            )
    markers.sort(key=lambda x: x["date"])
    return markers
