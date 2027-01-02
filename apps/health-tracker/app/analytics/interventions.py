"""Behavioral correlation discovery, intervention evaluation, and chart timeline markers."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable
from datetime import date, timedelta
from statistics import mean
from typing import Any, TypedDict

from app.analytics.series import METRIC_META, auto_detect_intervention_status


class _CorrelationSpec(TypedDict, total=False):
    id: str
    factor: str
    outcome_key: str
    outcome_label: str
    unit: str
    lag: int
    good_dir: str
    predicate: Callable[[dict[str, Any]], bool]
    eligible: Callable[[dict[str, Any]], bool]
    yes_label: str
    no_label: str
    min_effect: float

def compute_correlations(
    series: list[dict[str, Any]],
    *,
    trackers: list[dict[str, Any]] | None = None,
    min_group_n: int = 4,
) -> list[dict[str, Any]]:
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
            "id": "substance_sleep",
            "factor": "Substance use",
            "outcome_key": "sleep_hours",
            "outcome_label": "Sleep Duration",
            "unit": "hrs",
            "lag": 1,
            "good_dir": "higher",
            "predicate": lambda d: bool(d.get("had_substance")),
            "yes_label": "Nights w/ substance",
            "no_label": "Substance-free nights",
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
    ]

    # Dynamic correlations for frequent ad-hoc substances & PRN meds vs next-morning sleep
    sub_day_counts: dict[str, tuple[str, int]] = {}
    prn_day_counts: dict[str, tuple[str, int]] = {}
    for row in series:
        for sslug, sinfo in (row.get("substances") or {}).items():
            prev_n = sub_day_counts.get(sslug, (str(sinfo.get("name") or sslug), 0))[1]
            sub_day_counts[sslug] = (str(sinfo.get("name") or sslug), prev_n + 1)
        for mslug, minfo in (row.get("meds_taken") or {}).items():
            if minfo.get("is_prn"):
                prev_n = prn_day_counts.get(mslug, (str(minfo.get("name") or mslug), 0))[1]
                prn_day_counts[mslug] = (str(minfo.get("name") or mslug), prev_n + 1)

    for sslug, (sname, cnt) in sub_day_counts.items():
        if cnt < min_group_n:
            continue
        pairs.append(
            {
                "id": f"sub_{sslug}_sleep",
                "factor": sname,
                "outcome_key": "sleep_hours",
                "outcome_label": "Sleep Duration",
                "unit": "hrs",
                "lag": 1,
                "good_dir": "higher",
                "predicate": lambda d, slug=sslug: slug in (d.get("substances") or {}),
                "yes_label": f"Nights w/ {sname}",
                "no_label": f"Nights w/o {sname}",
                "min_effect": 0.2,
            }
        )

    for mslug, (mname, cnt) in prn_day_counts.items():
        if cnt < min_group_n:
            continue
        pairs.append(
            {
                "id": f"prn_{mslug}_sleep",
                "factor": mname,
                "outcome_key": "sleep_hours",
                "outcome_label": "Sleep Duration",
                "unit": "hrs",
                "lag": 1,
                "good_dir": "higher",
                "predicate": lambda d, slug=mslug: slug in (d.get("meds_taken") or {}),
                "yes_label": f"Nights w/ {mname}",
                "no_label": f"Nights w/o {mname}",
                "min_effect": 0.2,
            }
        )

    # Dynamic correlations for active custom trackers (scale / numeric outcomes)
    for trk in trackers or []:
        if not trk.get("active", True) or trk.get("input_type") == "boolean":
            continue
        tkey = str(trk["key"])
        tlbl = str(trk["label"])
        outcome_key = f"tracker_{tkey}"
        tunit = str(trk.get("unit") or (f"/{trk.get('scale_max', 5)}" if trk.get("input_type") == "scale" else ""))
        tdir = "lower" if trk.get("good_dir") == "lower" else "higher"
        min_eff = 0.25 if trk.get("input_type") == "scale" else 0.5
        pairs.extend(
            [
                {
                    "id": f"sleep_short_trk_{tkey}",
                    "factor": "Sleep < 6.5 hrs",
                    "outcome_key": outcome_key,
                    "outcome_label": tlbl,
                    "unit": tunit,
                    "lag": 0,
                    "good_dir": tdir,
                    "eligible": lambda d: d.get("sleep_hours") is not None,
                    "predicate": lambda d: d.get("sleep_hours") is not None and float(d["sleep_hours"]) < 6.5,
                    "yes_label": "After <6.5h sleep",
                    "no_label": "After 6.5h+ sleep",
                    "min_effect": min_eff,
                },
                {
                    "id": f"walk_trk_{tkey}",
                    "factor": "25+ min Activity / Walk",
                    "outcome_key": outcome_key,
                    "outcome_label": tlbl,
                    "unit": tunit,
                    "lag": 0,
                    "good_dir": tdir,
                    "predicate": lambda d: (d.get("active_min") or 0) >= 25,
                    "yes_label": "Active days",
                    "no_label": "Sedentary days",
                    "min_effect": min_eff,
                },
                {
                    "id": f"alcohol_next_trk_{tkey}",
                    "factor": "Alcohol (prior night)",
                    "outcome_key": outcome_key,
                    "outcome_label": f"Next-Day {tlbl}",
                    "unit": tunit,
                    "lag": 1,
                    "good_dir": tdir,
                    "predicate": lambda d: bool(d.get("had_alcohol")),
                    "yes_label": "After alcohol nights",
                    "no_label": "After alcohol-free nights",
                    "min_effect": min_eff,
                },
                {
                    "id": f"late_caf_next_trk_{tkey}",
                    "factor": "Caffeine after 1:00 PM",
                    "outcome_key": outcome_key,
                    "outcome_label": f"Next-Day {tlbl}",
                    "unit": tunit,
                    "lag": 1,
                    "good_dir": tdir,
                    "predicate": lambda d: bool(d.get("late_caffeine_13")),
                    "yes_label": "After late caffeine",
                    "no_label": "No late caffeine",
                    "min_effect": min_eff,
                },
            ]
        )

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
            elig_fn = spec.get("eligible")
            if elig_fn is not None and not elig_fn(src):
                continue
            val = tgt.get(spec["outcome_key"])
            if val is None:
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

def _welch_t_and_confidence(
    group_a: list[float],
    group_b: list[float],
    *,
    min_group_n: int = 5,
) -> tuple[float | None, str]:
    """Compute Welch's two-sample |t|-statistic and calm confidence tier."""
    n1, n2 = len(group_a), len(group_b)
    if n1 < 2 or n2 < 2:
        return None, "insufficient"
    avg1 = mean(group_a)
    avg2 = mean(group_b)
    delta = avg1 - avg2
    var1 = sum((x - avg1) ** 2 for x in group_a) / (n1 - 1)
    var2 = sum((x - avg2) ** 2 for x in group_b) / (n2 - 1)
    se = math.sqrt((var1 / n1) + (var2 / n2))
    if se == 0.0:
        t_stat = float("inf") if delta != 0.0 else 0.0
    else:
        t_stat = abs(delta) / se
    rounded_t = None if math.isinf(t_stat) else round(t_stat, 2)
    if n1 < min_group_n or n2 < min_group_n:
        return rounded_t, "insufficient"
    total_n = n1 + n2
    if n1 >= 8 and n2 >= 8 and t_stat >= 1.96:
        return rounded_t, "strong"
    if total_n >= 12 and t_stat >= 1.2:
        return rounded_t, "moderate"
    return rounded_t, "emerging"


def _evaluate_lab_biomarker_outcome(
    target_biomarker: str,
    start_s: str,
    target_dir: str,
    labs: list[dict[str, Any]],
) -> dict[str, Any]:
    """Pair the latest lab draw on/before start_s against the latest draw after start_s."""
    needle = target_biomarker.strip().lower()
    matching = [
        lb
        for lb in labs
        if str(lb.get("biomarker") or "").strip().lower() == needle and str(lb.get("test_date") or "").strip()
    ]
    matching.sort(key=lambda x: str(x.get("test_date") or ""))
    pre_draws = [lb for lb in matching if str(lb.get("test_date") or "")[:10] <= start_s]
    post_draws = [lb for lb in matching if str(lb.get("test_date") or "")[:10] > start_s]
    pre_draw = pre_draws[-1] if pre_draws else None
    post_draw = post_draws[-1] if post_draws else None
    ref_src = post_draw or pre_draw or {}

    def _pack(draw: dict[str, Any] | None) -> dict[str, Any] | None:
        if not draw:
            return None
        return {
            "id": draw.get("id", ""),
            "test_date": str(draw.get("test_date") or "")[:10],
            "value_num": draw.get("value_num"),
            "value_text": str(draw.get("value_text") or (draw.get("value_num") if draw.get("value_num") is not None else "")),
            "flag": str(draw.get("flag") or "normal"),
            "panel_name": str(draw.get("panel_name") or ""),
        }

    delta: float | None = None
    improving: bool | None = None
    if (
        pre_draw
        and post_draw
        and pre_draw.get("value_num") is not None
        and post_draw.get("value_num") is not None
    ):
        diff = float(post_draw["value_num"]) - float(pre_draw["value_num"])
        delta = round(diff, 2) if abs(diff) < 10 else round(diff, 1)
        if delta != 0:
            improving = (delta > 0) if target_dir == "higher" else (delta < 0)

    ref_low = ref_src.get("ref_low")
    ref_high = ref_src.get("ref_high")
    status = "pending_baseline"
    if pre_draw and not post_draw:
        status = "pending_followup"
    elif post_draw and not pre_draw:
        status = "pending_baseline"
    elif pre_draw and post_draw:
        post_flag = str(post_draw.get("flag") or "normal").lower()
        pre_flag = str(pre_draw.get("flag") or "normal").lower()
        if post_flag == "normal" and (pre_flag != "normal" or improving is True):
            status = "target_reached"
        elif improving is True:
            status = "improving"
        else:
            status = "no_clear_change"

    return {
        "biomarker": str(ref_src.get("biomarker") or target_biomarker),
        "unit": str(ref_src.get("unit") or ""),
        "ref_low": ref_low,
        "ref_high": ref_high,
        "pre_draw": _pack(pre_draw),
        "post_draw": _pack(post_draw),
        "delta": delta,
        "improving": improving,
        "status": status,
    }


def evaluate_interventions(
    interventions: list[dict[str, Any]],
    checkins: list[dict[str, Any]],
    series: list[dict[str, Any]],
    *,
    today: date | None = None,
    med_events: list[dict[str, Any]] | None = None,
    labs: list[dict[str, Any]] | None = None,
    meds: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Evaluate all interventions (Playbook, Testing, Paused, Archived) with:
    - Manual + auto-detected daily status (including linked med_events via regimen_id)
    - Baseline vs. Experiment delta, compliant-day split, & Welch signal strength
    - Pre/post lab biomarker pairing when target_biomarker is set
    - Rolling 7d/30d adherence, streak, & Regression / Drift Watch (for 'playbook')
    Returns (evaluated_interventions, regression_alerts).
    """
    ref = today or date.today()
    today_str = ref.isoformat()
    series_by_date = {d["date"]: d for d in series}

    manual_by_int: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for c in checkins:
        manual_by_int[c["intervention_id"]][c["local_date"]] = c

    med_taken_by_regimen: dict[str, set[str]] = defaultdict(set)
    med_missed_by_regimen: dict[str, set[str]] = defaultdict(set)
    med_any_event_dates: set[str] = set()
    for me in med_events or []:
        rid = str(me.get("regimen_id") or "").strip()
        ds = str(me.get("local_date") or "")[:10]
        if not ds:
            continue
        med_any_event_dates.add(ds)
        if not rid:
            continue
        st = str(me.get("status") or "taken").strip().lower()
        if st == "taken":
            med_taken_by_regimen[rid].add(ds)
        elif st in {"missed", "skipped"}:
            med_missed_by_regimen[rid].add(ds)

    meds_by_id = {str(m.get("id") or ""): m for m in (meds or []) if m.get("id")}

    evaluated: list[dict[str, Any]] = []
    regression_alerts: list[dict[str, Any]] = []

    for item in interventions:
        iid = item["id"]
        status = item["status"]
        regimen_id = str(item.get("regimen_id") or "").strip() or None
        linked_med = meds_by_id.get(regimen_id) if regimen_id else None
        target_biomarker = str(item.get("target_biomarker") or "").strip()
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
        baseline_days = max(5, min(60, int(item.get("baseline_days") or 14)))
        planned_days = 14
        if item.get("planned_end_date"):
            try:
                planned_days = max(1, (date.fromisoformat(item["planned_end_date"]) - start_dt).days)
            except ValueError:
                planned_days = 14

        lab_outcome = (
            _evaluate_lab_biomarker_outcome(target_biomarker, start_s, target_dir, labs or [])
            if target_biomarker
            else None
        )
        eff_metric_label = lab_outcome["biomarker"] if lab_outcome else meta["label"]
        eff_metric_unit = lab_outcome["unit"] if lab_outcome else meta["unit"]

        if status == "idea":
            rec = dict(item)
            rec.update(
                {
                    "regimen_id": regimen_id,
                    "target_biomarker": target_biomarker,
                    "linked_med_name": linked_med["name"] if linked_med else "",
                    "linked_med_slot": linked_med.get("schedule_slot", "") if linked_med else "",
                    "metric_label": eff_metric_label,
                    "metric_unit": eff_metric_unit,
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
                    "adherent_avg": None,
                    "adherent_n": 0,
                    "adherent_delta": None,
                    "untaken_avg": None,
                    "untaken_n": 0,
                    "welch_t": None,
                    "signal_confidence": "insufficient",
                    "trial_verdict": "too_early",
                    "lab_outcome": lab_outcome,
                    "regression_alert": None,
                }
            )
            evaluated.append(rec)
            continue

        def _day_status(
            ds: str,
            _iid: str = iid,
            _rule: str = auto_rule,
            _start: str = start_s,
            _rid: str | None = regimen_id,
        ) -> tuple[str | None, str]:
            if ds < _start:
                return "pre_start", ""
            man = manual_by_int.get(_iid, {}).get(ds)
            if man:
                return str(man["status"]), str(man.get("source") or "manual")
            if _rid:
                if ds in med_taken_by_regimen.get(_rid, set()):
                    return "done", "med_log"
                if ds in med_missed_by_regimen.get(_rid, set()):
                    return "missed", "med_log"
                if ds == today_str:
                    return None, ""
                day_rec = series_by_date.get(ds)
                if (day_rec and day_rec.get("has_any_log")) or ds in med_any_event_dates:
                    return "missed", "med_log"
                return None, ""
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
        untaken_metric_vals: list[float] = []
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

        if not lab_outcome:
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
                    elif st in {"missed", "partial"}:
                        untaken_metric_vals.append(fval)
                if ds in recent7_set:
                    recent7_metric_vals.append(fval)

        digits = meta["digits"]
        base_avg = round(mean(base_vals), digits) if base_vals else None
        during_avg = round(mean(during_vals), digits) if during_vals else None
        delta = (
            round(during_avg - base_avg, digits)
            if (base_avg is not None and during_avg is not None)
            else None
        )
        improving = None
        if delta is not None:
            improving = (delta > 0) if target_dir == "higher" else (delta < 0)

        adherent_avg = round(mean(adherent_metric_vals), digits) if adherent_metric_vals else None
        adherent_delta = (
            round(adherent_avg - base_avg, digits)
            if (adherent_avg is not None and base_avg is not None)
            else None
        )
        untaken_avg = round(mean(untaken_metric_vals), digits) if untaken_metric_vals else None

        # Welch signal strength (comparing compliant days vs baseline when >=3 compliant, else all trial days)
        signal_group = adherent_metric_vals if len(adherent_metric_vals) >= 3 else during_vals
        welch_t, signal_confidence = _welch_t_and_confidence(signal_group, base_vals, min_group_n=5)

        if lab_outcome:
            delta = lab_outcome["delta"]
            improving = lab_outcome["improving"]
            trial_verdict = (
                "helping"
                if lab_outcome["status"] in {"target_reached", "improving"}
                else ("too_early" if lab_outcome["status"].startswith("pending") else "no_clear_change")
            )
        else:
            eff_n = len(signal_group)
            eff_delta = adherent_delta if adherent_delta is not None else delta
            eff_improving = (
                ((eff_delta > 0) if target_dir == "higher" else (eff_delta < 0))
                if eff_delta is not None and eff_delta != 0
                else False
            )
            if eff_n < 5 or len(base_vals) < 3 or eff_delta is None:
                trial_verdict = "too_early"
            elif eff_improving and (signal_confidence in {"strong", "moderate"} or abs(eff_delta) > 0):
                trial_verdict = "helping"
            else:
                trial_verdict = "no_clear_change"

        # Regression / Drift Watch for Graduated Playbook Habits!
        regression_alert: dict[str, Any] | None = None
        if status == "playbook" and not lab_outcome:
            adh_7_pct = (last7_done / max(1, last7_tracked)) if last7_tracked >= 3 else None
            adherent_avg_raw = mean(adherent_metric_vals) if len(adherent_metric_vals) >= 4 else None
            recent7_avg = mean(recent7_metric_vals) if len(recent7_metric_vals) >= 3 else None
            metric_slip = None
            if adherent_avg_raw is not None and recent7_avg is not None:
                diff = recent7_avg - adherent_avg_raw
                slipped = (
                    (diff < -0.25)
                    if target_dir == "higher"
                    else (diff > 2.0 if meta["unit"] == "mmHg" else diff > 0.3)
                )
                if slipped:
                    metric_slip = round(diff, digits)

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
                "regimen_id": regimen_id,
                "target_biomarker": target_biomarker,
                "linked_med_name": linked_med["name"] if linked_med else "",
                "linked_med_slot": linked_med.get("schedule_slot", "") if linked_med else "",
                "metric_label": eff_metric_label,
                "metric_unit": eff_metric_unit,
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
                "adherent_avg": adherent_avg,
                "adherent_n": len(adherent_metric_vals),
                "adherent_delta": adherent_delta,
                "untaken_avg": untaken_avg,
                "untaken_n": len(untaken_metric_vals),
                "welch_t": welch_t,
                "signal_confidence": signal_confidence,
                "trial_verdict": trial_verdict,
                "lab_outcome": lab_outcome,
                "regression_alert": regression_alert,
            }
        )
        evaluated.append(rec)

    return evaluated, regression_alerts


def compute_timeline_markers(
    meds: list[dict[str, Any]], interventions: list[dict[str, Any]], start_date: str
) -> list[dict[str, str]]:
    """Vertical markers for charts: med starts/stops, dose steps & intervention start/graduation."""
    markers: list[dict[str, str]] = []
    for m in meds:
        started_on = str(m.get("started_on") or "")[:10]
        if started_on and started_on >= start_date:
            markers.append(
                {
                    "date": started_on,
                    "kind": "med",
                    "label": f"Started {m['name']} {m.get('dose', '')}".strip(),
                }
            )
        steps = sorted(
            (m.get("dose_history") or []),
            key=lambda s: (str(s.get("effective_on") or ""), str(s.get("created_at") or "")),
        )
        for idx, step in enumerate(steps):
            eff = str(step.get("effective_on") or "")[:10]
            if not eff or eff < start_date:
                continue
            if idx == 0 and eff == started_on:
                continue
            dose_txt = str(step.get("dose") or "").strip()
            markers.append(
                {
                    "date": eff,
                    "kind": "med",
                    "label": f"{m['name']} → {dose_txt}" if dose_txt else f"Updated {m['name']}",
                }
            )
        ended_on = str(m.get("ended_on") or "")[:10]
        if ended_on and ended_on >= start_date:
            markers.append(
                {
                    "date": ended_on,
                    "kind": "med",
                    "label": f"Stopped {m['name']}",
                }
            )
    for iv in interventions:
        if not str(iv.get("regimen_id") or "").strip():
            continue
        if iv.get("start_date") and iv["start_date"] >= start_date and iv["status"] in {"testing", "playbook"}:
            markers.append(
                {
                    "date": iv["start_date"],
                    "kind": "intervention",
                    "label": f"Trial started: {iv['title']}",
                }
            )
        grad = str(iv.get("graduated_at") or "")[:10]
        if grad and grad >= start_date and iv["status"] == "playbook":
            markers.append(
                {
                    "date": grad,
                    "kind": "playbook",
                    "label": f"Trial proven: {iv['title']}",
                }
            )
    markers.sort(key=lambda x: x["date"])
    return markers


def compute_timeline_spans(
    meds: list[dict[str, Any]],
    interventions: list[dict[str, Any]],
    start_date: str,
    end_date: str,
) -> list[dict[str, Any]]:
    """Powsner–Tufte aligned horizontal regimen duration bands overlapping [start_date, end_date].

    Includes pre-window active regimens (`started_before_window=True`) and splits
    medication/supplement bands into dose-step sub-segments whenever `med_dose_history` exists.
    """
    if not start_date or not end_date or start_date > end_date:
        return []

    linked_by_regimen: dict[str, dict[str, Any]] = {}
    for iv in interventions:
        rid = str(iv.get("regimen_id") or "").strip()
        if rid and iv.get("status") in {"testing", "playbook"}:
            linked_by_regimen[rid] = iv

    spans: list[dict[str, Any]] = []

    for m in meds:
        m_start = str(m.get("started_on") or "")[:10]
        if not m_start:
            continue
        m_end_raw = str(m.get("ended_on") or "")[:10]
        m_end = m_end_raw if (not m.get("active") and m_end_raw) else end_date
        if m_start > end_date or m_end < start_date:
            continue

        clipped_start = max(m_start, start_date)
        clipped_end = min(m_end, end_date)
        started_before = m_start < start_date

        raw_steps = sorted(
            (m.get("dose_history") or []),
            key=lambda s: (str(s.get("effective_on") or ""), str(s.get("created_at") or "")),
        )
        # Collapse duplicate effective dates to latest step on that date
        dedup_steps: list[dict[str, Any]] = []
        for s in raw_steps:
            eff = str(s.get("effective_on") or "")[:10]
            if not eff:
                continue
            if dedup_steps and dedup_steps[-1]["effective_on"] == eff:
                dedup_steps[-1] = {**s, "effective_on": eff}
            else:
                dedup_steps.append({**s, "effective_on": eff})

        segments: list[dict[str, Any]] = []
        if dedup_steps:
            before_or_at = [s for s in dedup_steps if s["effective_on"] <= clipped_start]
            in_win_steps = [s for s in dedup_steps if clipped_start < s["effective_on"] <= clipped_end]
            initial_dose = (
                str(before_or_at[-1].get("dose") or m.get("dose") or "").strip()
                if before_or_at
                else str(dedup_steps[0].get("dose") or m.get("dose") or "").strip()
            )
            initial_reason = (
                str(before_or_at[-1].get("change_reason") or "").strip()
                if before_or_at
                else str(m.get("change_note") or "").strip()
            )

            cursor_start = clipped_start
            cur_dose = initial_dose
            cur_reason = initial_reason
            is_step = False
            for step in in_win_steps:
                step_date = step["effective_on"]
                try:
                    prev_end = (date.fromisoformat(step_date) - timedelta(days=1)).isoformat()
                except ValueError:
                    prev_end = step_date
                if prev_end >= cursor_start:
                    segments.append(
                        {
                            "start_date": cursor_start,
                            "end_date": prev_end,
                            "dose": cur_dose,
                            "label": cur_dose or m["name"],
                            "is_step_change": is_step,
                            "started_before_window": started_before and cursor_start == clipped_start,
                            "change_reason": cur_reason,
                        }
                    )
                cursor_start = step_date
                cur_dose = str(step.get("dose") or cur_dose).strip()
                cur_reason = str(step.get("change_reason") or "").strip()
                is_step = True

            segments.append(
                {
                    "start_date": cursor_start,
                    "end_date": clipped_end,
                    "dose": cur_dose,
                    "label": cur_dose or m["name"],
                    "is_step_change": is_step,
                    "started_before_window": started_before and cursor_start == clipped_start,
                    "change_reason": cur_reason,
                }
            )
        else:
            dose_txt = str(m.get("dose") or "").strip()
            segments.append(
                {
                    "start_date": clipped_start,
                    "end_date": clipped_end,
                    "dose": dose_txt,
                    "label": dose_txt or m["name"],
                    "is_step_change": False,
                    "started_before_window": started_before,
                    "change_reason": str(m.get("change_note") or "").strip(),
                }
            )

        linked_iv = linked_by_regimen.get(str(m.get("id") or ""))
        last_step_seg = next((seg for seg in reversed(segments) if seg["is_step_change"]), None)
        hl_start = last_step_seg["start_date"] if last_step_seg else clipped_start
        hl_end = clipped_end

        spans.append(
            {
                "id": f"med:{m['id']}",
                "source_id": m["id"],
                "name": m["name"],
                "kind": "med",
                "sub_kind": str(m.get("kind") or "medication"),
                "dose": str(m.get("dose") or ""),
                "active": bool(m.get("active")),
                "started_on": m_start,
                "ended_on": m_end_raw,
                "started_before_window": started_before,
                "is_trial": bool(linked_iv),
                "linked_intervention_id": linked_iv["id"] if linked_iv else "",
                "segments": segments,
                "highlight_start": hl_start,
                "highlight_end": hl_end,
            }
        )

    # Order: meds with dose steps first, then active linked trials, then alphabetical
    def _sort_key(sp: dict[str, Any]) -> tuple[int, int, str]:
        has_step = 0 if any(seg.get("is_step_change") for seg in sp.get("segments") or []) else 1
        trial_rank = 0 if sp.get("is_trial") else 1
        return (has_step, trial_rank, str(sp["name"]).lower())

    spans.sort(key=_sort_key)
    return spans
