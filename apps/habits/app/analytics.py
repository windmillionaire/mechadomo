"""Unified Variable -> Outcome, lag-aware, per-session & Health-bridge analytics engine for Habits."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.catalog import EFFORTS, GOALS, normalize_effort
from app.db import FACET_SLOTS, default_facet_config, slugify_tag
from app.presets import (
    HEALTH_BRIDGE_FIELDS,
    HEALTH_BRIDGE_METRICS,
    format_minutes_12h,
    is_health_outcome_key,
    lookup_health_field,
    normalize_metric,
    normalize_metrics_config,
    normalize_variable_config,
    variable_summary_text,
)
from toolbox_core.tz import validate_tz

FOCUS_LABELS: dict[int, str] = {1: "Low", 2: "Okay", 3: "High"}
MOOD_LABELS: dict[int, str] = {1: "Low", 2: "Flat", 3: "Good"}
ENERGY_LABELS: dict[int, str] = {1: "Low", 2: "Steady", 3: "Wired"}

MED_FEEL_LABELS: dict[str, str] = {
    "calm": "Calm",
    "stressed": "Stressed",
    "tired": "Tired",
    "headache": "Headache",
    # Legacy feel tags preserved for historical entries
    "smooth": "Smooth",
    "flat": "Flat",
    "wired": "Wired",
    "anxious": "Anxious",
    "no_appetite": "No appetite",
}

CONTEXT_TAG_LABELS: dict[str, str] = {
    "bad_sleep": "Rough sleep",
    "good_sleep": "Good sleep",
    "ate_protein": "Protein",
    "skipped_meal": "Skipped meal",
    "caffeine": "Caffeine",
    "late_caffeine": "Late caffeine",
    "alcohol": "Alcohol",
    "late_meal": "Late meal",
    "screens_in_bed": "Screens in bed",
    "cool_room": "Cool room",
    "got_outside": "Outside",
    "moved": "Moved",
    "exercised": "Exercised",
    "morning_daylight": "Morning daylight",
    "stressed": "Stressed",
    "distracted": "Distracted",
    "late_night": "Late night",
    "phone_spiral": "Screen spiral",
    "in_flow": "In flow",
    "stuck": "Stuck",
    "social": "Social",
}

_STOP_WORDS = frozenset(
    {
        "about", "after", "again", "almost", "already", "also", "always", "around",
        "because", "before", "being", "better", "could", "doing", "during", "every",
        "feeling", "feels", "felt", "finally", "first", "found", "going", "gonna",
        "great", "having", "helps", "hours", "just", "kinda", "later", "little",
        "maybe", "might", "minutes", "morning", "afternoon", "evening", "night",
        "nothing", "pretty", "quite", "really", "right", "since", "still", "stuff",
        "super", "taking", "their", "there", "these", "thing", "things", "think",
        "today", "tried", "trying", "until", "using", "usually", "while", "worked",
        "working", "would", "focus", "focused", "mood", "energy", "weird", "rough",
        "okay", "good", "high", "steady", "wired", "flat",
    }
)
_BIGRAM_STOP = frozenset(
    {
        "about", "after", "again", "almost", "already", "also", "always", "around",
        "because", "before", "being", "could", "doing", "during", "every",
        "going", "gonna", "having", "just", "kinda", "maybe", "might",
        "nothing", "pretty", "quite", "really", "right", "since", "still", "stuff",
        "super", "taking", "their", "there", "these", "thing", "things", "think",
        "today", "tried", "trying", "until", "using", "usually", "while", "would",
    }
)
_WORD_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9'-]{2,}")


def _avg(values: list[float]) -> float | None:
    if not values:
        return None
    return round(sum(values) / len(values), 2)


def _quantile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    pos = (len(s) - 1) * q
    base = int(math.floor(pos))
    rest = pos - base
    if base + 1 < len(s):
        return round(s[base] + rest * (s[base + 1] - s[base]), 2)
    return round(s[base], 2)


def _compute_nap(
    phase_a: list[float],
    phase_b: list[float],
    *,
    direction: str = "higher",
    tol: float = 0.01,
) -> dict[str, Any] | None:
    """Parker & Vannest Non-overlap of All Pairs (NAP, 0-100%) + counts vs Phase A median."""
    if not phase_a or not phase_b:
        return None
    wins = 0
    ties = 0
    total_pairs = len(phase_a) * len(phase_b)
    for bv in phase_b:
        for av in phase_a:
            diff = (av - bv) if direction == "lower" else (bv - av)
            if diff > tol:
                wins += 1
            elif abs(diff) <= tol:
                ties += 1
    nap_pct = int(round(((wins + 0.5 * ties) / total_pairs) * 100))
    a_med = _quantile(phase_a, 0.5)
    above = 0
    tied = 0
    below = 0
    favorable = 0
    unfavorable = 0
    if a_med is not None:
        for bv in phase_b:
            if bv > a_med + tol:
                above += 1
            elif abs(bv - a_med) <= tol:
                tied += 1
            else:
                below += 1
            dir_diff = (a_med - bv) if direction == "lower" else (bv - a_med)
            if dir_diff > tol:
                favorable += 1
            elif dir_diff < -tol:
                unfavorable += 1
    return {
        "nap_pct": nap_pct,
        "above": above,
        "tied": tied,
        "below": below,
        "favorable": favorable,
        "unfavorable": unfavorable,
        "total": len(phase_b),
    }


def _compute_baseline_trend(
    dated_pairs: list[tuple[str, float]],
    *,
    direction: str = "higher",
    floor: float = 0.25,
) -> dict[str, Any]:
    """Check whether pre-trial Phase A baseline was already trending strongly in the goal direction."""
    empty: dict[str, Any] = {
        "baseline_slope": None,
        "baseline_trending_favorable": False,
        "baseline_trend_start_date": "",
        "baseline_trend_intercept": None,
        "baseline_trend_r": None,
    }
    if len(dated_pairs) < 4:
        return empty
    ordered = sorted(dated_pairs, key=lambda x: x[0])
    d0 = date.fromisoformat(ordered[0][0][:10])
    xs = [float((date.fromisoformat(d[:10]) - d0).days) for d, _ in ordered]
    ys = [float(v) for _, v in ordered]
    span_days = xs[-1] - xs[0]
    if span_days < 3.0:
        return empty
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 1e-9:
        return empty
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=False))
    slope = sxy / sxx
    intercept = my - slope * mx
    r = _pearson_r(xs, ys)
    favorable_slope = -slope if direction == "lower" else slope
    total_drift = favorable_slope * span_days
    trending_fav = bool(
        favorable_slope > 0
        and total_drift >= max(floor, 0.35)
        and r is not None
        and abs(r) >= 0.55
    )
    return {
        "baseline_slope": round(slope, 3),
        "baseline_trending_favorable": trending_fav,
        "baseline_trend_start_date": ordered[0][0][:10],
        "baseline_trend_intercept": round(intercept, 3),
        "baseline_trend_r": r,
    }


def _detect_phase_outliers(
    dated_pairs: list[tuple[str, float]],
    *,
    q1: float | None,
    q3: float | None,
    floor: float,
) -> list[str]:
    if len(dated_pairs) < 4 or q1 is None or q3 is None:
        return []
    iqr = max(0.0, q3 - q1)
    fence = max(1.5 * iqr, floor * 2.2, 0.6)
    lo = q1 - fence
    hi = q3 + fence
    return [d for d, v in dated_pairs if v < lo or v > hi]


def _pooled_sd(a: list[float], b: list[float]) -> float:
    if len(a) < 2 and len(b) < 2:
        return 0.0
    ma = sum(a) / len(a) if a else 0.0
    mb = sum(b) / len(b) if b else 0.0
    ss = sum((x - ma) ** 2 for x in a) + sum((x - mb) ** 2 for x in b)
    df = max(1, len(a) + len(b) - 2)
    return math.sqrt(ss / df)


def _pearson_r(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 4 or len(xs) != len(ys):
        return None
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    dx = [x - mx for x in xs]
    dy = [y - my for y in ys]
    den_x = sum(a * a for a in dx)
    den_y = sum(b * b for b in dy)
    if den_x <= 1e-9 or den_y <= 1e-9:
        return None
    return round(sum(a * b for a, b in zip(dx, dy, strict=False)) / math.sqrt(den_x * den_y), 2)


def _noise_floor_for_metric(m: dict[str, Any], on_vals: list[float], off_vals: list[float]) -> float:
    if m.get("type") == "scale_1_3":
        return 0.25
    hf = str(m.get("health_field") or m.get("key") or "")
    preset_floor = float((HEALTH_BRIDGE_METRICS.get(hf) or {}).get("noise_floor") or 0.0)
    if preset_floor == 0.0 and hf.startswith("tracker_"):
        rng = float(m.get("max_val") or 5.0) - float(m.get("min_val") or 1.0)
        if 0 < rng <= 5.0:
            preset_floor = 0.3
    sd_floor = 0.35 * _pooled_sd(on_vals, off_vals)
    step = float(m.get("step") or 0.5)
    return max(preset_floor, sd_floor, step * 0.5, 0.2)


def _fmt_num(val: float, m: dict[str, Any]) -> str:
    if m.get("type") == "scale_1_3":
        return f"{val:.2f}"
    if m.get("unit") == "time":
        return format_minutes_12h(val)
    step = float(m.get("step") or 1.0)
    if step >= 1.0 and abs(val - round(val)) < 0.05:
        return f"{round(val):d}"
    return f"{val:.1f}"


def _fmt_signed_delta(delta: float, m: dict[str, Any]) -> str:
    sign = "+" if delta > 0 else ""
    unit = str(m.get("unit") or "").strip()
    sep = "" if (not unit or unit.startswith("/")) else " "
    if m.get("type") == "scale_1_3":
        return f"{sign}{delta:.2f}"
    if unit == "time":
        return f"{sign}{round(delta)} min"
    return f"{sign}{delta:.1f}{sep}{unit}"


def _fmt_var_val(val: float, vcfg: dict[str, Any]) -> str:
    vtype = str(vcfg.get("type") or "")
    unit = str(vcfg.get("unit") or "").strip()
    if vtype in {"timed", "health_time"} or unit == "time":
        return format_minutes_12h(val)
    sep = "" if (not unit or unit.startswith("/")) else " "
    if abs(val - round(val)) < 0.05:
        return f"{round(val):d}{sep}{unit}".strip()
    return f"{val:.1f}{sep}{unit}".strip()


def _parse_iso(ts: str) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt
    except ValueError:
        return None


def _local_hour_from_timestamp(time_label: str, occurred_at: str, tz_name: str = "UTC") -> int | None:
    raw = str(time_label or "").strip()
    if raw and ":" in raw:
        try:
            return int(raw.split(":", 1)[0]) % 24
        except ValueError:
            pass
    dt = _parse_iso(str(occurred_at or "").strip())
    if dt is not None:
        valid = validate_tz(tz_name) or "UTC"
        try:
            return dt.astimezone(ZoneInfo(valid)).hour
        except Exception:
            return dt.hour
    return None


def _time_bucket(time_label: str, occurred_at: str, tz_name: str = "UTC") -> str:
    hour = _local_hour_from_timestamp(time_label, occurred_at, tz_name)
    if hour is None:
        return "afternoon"
    if hour < 12:
        return "morning"
    if hour < 17:
        return "afternoon"
    return "evening"


def _hhmm_to_minutes(hhmm: str) -> int | None:
    raw = str(hhmm or "").strip()
    if ":" not in raw:
        return None
    try:
        h_s, m_s = raw.split(":", 1)
        h, m = int(h_s), int(m_s[:2])
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h * 60 + m
    except ValueError:
        return None
    return None


def _minutes_to_hhmm(mins: float | int | None) -> str:
    if mins is None:
        return ""
    total = int(round(float(mins))) % (24 * 60)
    return f"{total // 60:02d}:{total % 60:02d}"


def _minutes_to_12h(total_mins: int) -> str:
    return format_minutes_12h(total_mins)


def _resolve_facets(facet_config: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    base = default_facet_config()["facets"]
    raw_f = (facet_config or {}).get("facets") if isinstance(facet_config, dict) else None
    if not isinstance(raw_f, dict):
        return base
    out: dict[str, dict[str, Any]] = {}
    for slot in FACET_SLOTS:
        dflt = base[slot]
        sp_raw = raw_f.get(slot)
        sp: dict[str, Any] = sp_raw if isinstance(sp_raw, dict) else {}
        opts_raw = sp.get("options")
        opts: dict[str, Any] = opts_raw if isinstance(opts_raw, dict) else {}
        out[slot] = {
            "label": str(sp.get("label") or dflt["label"]),
            "options": {k: str(opts.get(k) or dflt["options"][k]) for k in ("1", "2", "3")},
            "enabled": bool(sp.get("enabled", dflt["enabled"])),
            "effective_from": str(sp.get("effective_from") or ""),
        }
    return out


def _pulse_meets_cutoff(pulse: dict[str, Any], cutoff_dt: datetime | None) -> bool:
    if cutoff_dt is None:
        return True
    p_dt = _parse_iso(str(pulse.get("occurred_at") or ""))
    if p_dt is not None:
        return p_dt >= cutoff_dt
    return str(pulse.get("local_date") or "")[:10] >= cutoff_dt.date().isoformat()


def evaluate_health_variable_day(
    vcfg: dict[str, Any],
    day_rec: dict[str, Any] | None,
    *,
    is_today: bool = False,
) -> dict[str, Any] | None:
    """Evaluate a Health-sourced Variable for one day -> status ('done'|'on_track'|'skipped'), numeric value & label."""
    if not isinstance(vcfg, dict) or vcfg.get("source") != "health":
        return None
    hf = str(vcfg.get("health_field") or "").strip()
    if not hf:
        return None
    rec = day_rec or {}
    has_log = bool(rec.get("has_any_log")) or any(
        k not in {"date", "has_any_log"} and rec.get(k) is not None for k in rec
    )
    raw_val = rec.get(hf)
    vtype = str(vcfg.get("type") or "health_rule")
    op = str(vcfg.get("rule_op") or "")
    rv = vcfg.get("rule_value")
    unit = str(vcfg.get("unit") or "")

    if vtype == "health_rule":
        if op == "bool_true":
            truthy = bool(raw_val) and float(raw_val) > 0 if isinstance(raw_val, (int, float)) else bool(raw_val)
            if truthy:
                # Check if companion med time exists for richer display
                t_key = hf[:-6] + "_time_min" if hf.endswith("_taken") else ""
                t_min = rec.get(t_key) if t_key else None
                disp = f"Taken {format_minutes_12h(t_min)}" if t_min is not None else "Logged"
                return {
                    "status": "done",
                    "variable_num": 1.0,
                    "logged_time": _minutes_to_hhmm(t_min) if t_min is not None else "",
                    "display": disp,
                    "source": "health",
                }
            if is_today or not has_log:
                return None
            return {"status": "skipped", "variable_num": 0.0, "logged_time": "", "display": "Not logged", "source": "health"}

        if op == "bool_false":
            truthy = bool(raw_val) and float(raw_val) > 0 if isinstance(raw_val, (int, float)) else bool(raw_val)
            if truthy:
                return {"status": "skipped", "variable_num": 1.0, "logged_time": "", "display": "Logged (missed rule)", "source": "health"}
            if is_today:
                return {"status": "on_track", "variable_num": 0.0, "logged_time": "", "display": "On track", "source": "health"}
            if not has_log:
                return None
            return {"status": "done", "variable_num": 0.0, "logged_time": "", "display": "None logged", "source": "health"}

        if op == "absent_or_lte":
            cutoff = float(rv) if rv is not None else 780.0
            if raw_val is not None:
                fval = float(raw_val)
                disp_v = format_minutes_12h(fval) if unit == "time" else f"{fval:g}"
                if fval <= cutoff:
                    return {
                        "status": "on_track" if is_today else "done",
                        "variable_num": fval,
                        "logged_time": _minutes_to_hhmm(fval) if unit == "time" else "",
                        "display": f"On track (last {disp_v})" if is_today else f"Last {disp_v}",
                        "source": "health",
                    }
                return {
                    "status": "skipped",
                    "variable_num": fval,
                    "logged_time": _minutes_to_hhmm(fval) if unit == "time" else "",
                    "display": f"Missed ({disp_v})",
                    "source": "health",
                }
            if is_today:
                return {"status": "on_track", "variable_num": None, "logged_time": "", "display": "On track (none yet)", "source": "health"}
            if not has_log:
                return None
            return {"status": "done", "variable_num": None, "logged_time": "", "display": "None logged", "source": "health"}

        # Numeric comparison rule (lte, lt, gte, gt, eq)
        if raw_val is None:
            if is_today or not has_log:
                return None
            return {"status": "skipped", "variable_num": None, "logged_time": "", "display": "No log", "source": "health"}
        fval = float(raw_val)
        thresh = float(rv) if rv is not None else 0.0
        passed = (
            (fval <= thresh) if op == "lte"
            else (fval < thresh) if op == "lt"
            else (fval >= thresh) if op == "gte"
            else (fval > thresh) if op == "gt"
            else (abs(fval - thresh) < 1e-6)
        )
        disp_v = _fmt_var_val(fval, vcfg)
        if passed:
            return {
                "status": "done",
                "variable_num": fval,
                "logged_time": _minutes_to_hhmm(fval) if unit == "time" else "",
                "display": disp_v,
                "source": "health",
            }
        if is_today and op in {"gte", "gt"}:
            return {"status": "on_track", "variable_num": fval, "logged_time": "", "display": f"{disp_v} so far", "source": "health"}
        return {
            "status": "skipped",
            "variable_num": fval,
            "logged_time": _minutes_to_hhmm(fval) if unit == "time" else "",
            "display": f"Missed ({disp_v})",
            "source": "health",
        }

    # Continuous / Timed Health Variable (`health_number` or `health_time`)
    if raw_val is None:
        return None
    fval = float(raw_val)
    return {
        "status": "done",
        "variable_num": fval,
        "logged_time": _minutes_to_hhmm(fval) if (vtype == "health_time" or unit == "time") else "",
        "display": _fmt_var_val(fval, vcfg),
        "source": "health",
    }


def suggest_tags_from_history(
    *,
    pulses: list[dict[str, Any]] | None = None,
    daily_logs: list[dict[str, Any]] | None = None,
    checkins: list[dict[str, Any]] | None = None,
    sessions: list[dict[str, Any]] | None = None,
    existing_tag_slugs: set[str],
    min_count: int = 3,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Surface recurring activities or keywords from daily check-ins, field notes, and pulses."""
    act_counts: Counter[str] = Counter()
    act_display: dict[str, str] = {}
    note_entries: list[str] = []
    seen_day_notes: set[tuple[str, str]] = set()

    def _push_note(entry_key: str, raw_note: Any) -> None:
        txt = str(raw_note or "").strip()
        if not txt:
            return
        norm = txt.lower()
        dedupe = (entry_key, norm)
        if dedupe in seen_day_notes:
            return
        seen_day_notes.add(dedupe)
        note_entries.append(norm)

    for d in daily_logs or ():
        _push_note(str(d.get("local_date") or "")[:10], d.get("note"))
    for c in checkins or ():
        _push_note(
            f"ci:{c.get('experiment_id', '')}:{str(c.get('local_date') or '')[:10]}",
            c.get("note"),
        )
    for s in sessions or ():
        _push_note(
            f"ses:{s.get('id', '')}:{str(s.get('local_date') or '')[:10]}",
            s.get("note"),
        )
    for p in pulses or ():
        raw_act = str(p.get("activity") or "").strip()
        if raw_act:
            slg = slugify_tag(raw_act)
            if slg and slg not in existing_tag_slugs and len(slg) >= 3:
                act_counts[slg] += 1
                act_display.setdefault(slg, raw_act[:36])
        _push_note(str(p.get("local_date") or "")[:10], p.get("note"))

    bigram_counts: Counter[str] = Counter()
    word_counts: Counter[str] = Counter()
    for note in note_entries:
        tokens = [m.strip("'-") for m in _WORD_RE.findall(note)]
        seen_bg: set[str] = set()
        for a, b in zip(tokens, tokens[1:], strict=False):
            if len(a) < 3 or len(b) < 3 or a in _BIGRAM_STOP or b in _BIGRAM_STOP:
                continue
            slg = slugify_tag(f"{a} {b}")
            if slg and slg not in existing_tag_slugs and slg not in seen_bg:
                seen_bg.add(slg)
                bigram_counts[slg] += 1
        seen_in_note: set[str] = set()
        for w in tokens:
            if len(w) < 4 or w in _STOP_WORDS:
                continue
            slg = slugify_tag(w)
            if slg and slg not in existing_tag_slugs and slg not in seen_in_note:
                seen_in_note.add(slg)
                word_counts[slg] += 1

    suggestions: list[dict[str, Any]] = []
    seen_slugs: set[str] = set()
    covered_words: set[str] = set()
    for slg, cnt in act_counts.most_common(limit):
        if cnt >= min_count:
            seen_slugs.add(slg)
            suggestions.append(
                {
                    "slug": slg,
                    "label": act_display[slg].strip().capitalize(),
                    "count": cnt,
                    "source": "activity",
                    "category": "context",
                }
            )
    for slg, cnt in bigram_counts.most_common(limit * 2):
        if len(suggestions) >= limit:
            break
        if cnt >= min_count and slg not in seen_slugs:
            seen_slugs.add(slg)
            covered_words.update(slg.split("_"))
            suggestions.append(
                {
                    "slug": slg,
                    "label": slg.replace("_", " ").capitalize(),
                    "count": cnt,
                    "source": "note",
                    "category": "context",
                }
            )
    for slg, cnt in word_counts.most_common(limit * 2):
        if len(suggestions) >= limit:
            break
        if cnt >= min_count and slg not in seen_slugs and slg not in covered_words:
            seen_slugs.add(slg)
            suggestions.append(
                {
                    "slug": slg,
                    "label": slg.replace("_", " ").capitalize(),
                    "count": cnt,
                    "source": "note",
                    "category": "context",
                }
            )
    return suggestions[:limit]


def _build_daily_window_impact(
    *,
    target_m: dict[str, Any],
    target_mkey: str,
    target_lag: int,
    target_dir: str,
    win_on_pairs: list[tuple[str, float]],
    win_off_pairs: list[tuple[str, float]],
    win_baseline_label: str,
    win_phase_date: str,
    trend_pairs: list[tuple[str, float]],
) -> dict[str, Any]:
    w_on_vals = [v for _, v in win_on_pairs]
    w_off_vals = [v for _, v in win_off_pairs]
    w_on_avg = _avg(w_on_vals)
    w_off_avg = _avg(w_off_vals)
    w_delta = round(w_on_avg - w_off_avg, 2) if (w_on_avg is not None and w_off_avg is not None) else None
    w_on_med = _quantile(w_on_vals, 0.5)
    w_off_med = _quantile(w_off_vals, 0.5)
    w_med_delta = (
        round(w_on_med - w_off_med, 2)
        if (w_on_med is not None and w_off_med is not None)
        else None
    )
    w_floor = _noise_floor_for_metric(target_m, w_on_vals, w_off_vals)
    w_nap = _compute_nap(w_off_vals, w_on_vals, direction=target_dir)
    w_trend = _compute_baseline_trend(trend_pairs, direction=target_dir, floor=w_floor)
    w_outliers = _detect_phase_outliers(
        win_on_pairs,
        q1=_quantile(w_on_vals, 0.25),
        q3=_quantile(w_on_vals, 0.75),
        floor=w_floor,
    )
    if len(w_on_vals) < 4 or len(w_off_vals) < 4 or w_delta is None or w_on_avg is None or w_off_avg is None:
        w_status = "gathering"
        w_label = f"Gathering data ({len(w_on_vals)}/4 days)"
        lag_txt = "next-morning " if target_lag else ""
        w_detail = f"Needs 4+ paired {lag_txt}{target_m['label']} days to check for a shift."
    else:
        w_fav = (w_delta > 0) if target_dir == "higher" else (w_delta < 0)
        u_str = str(target_m.get("unit") or "")
        u_sep = "" if (not u_str or u_str.startswith("/")) else " "
        lag_note = "next morning" if target_lag else "same day"
        raw_cmp = (
            f"{_fmt_num(w_on_avg, target_m)} vs {_fmt_num(w_off_avg, target_m)}{u_sep}{u_str} "
            f"({win_baseline_label}, {lag_note})"
        )
        if abs(w_delta) < w_floor:
            w_status = "flat"
            w_label = f"No clear shift in {target_m['label']}"
            w_detail = raw_cmp
        else:
            w_status = "positive" if w_fav else "negative"
            prefix = "Proven lift" if w_fav else "Dip"
            w_label = f"{prefix}: {_fmt_signed_delta(w_delta, target_m)} {target_m['label']}"
            w_detail = raw_cmp
    return {
        "kind": "lever",
        "cadence": "daily",
        "chart_mode": "timeseries",
        "target_metric": target_mkey,
        "target_metric_label": target_m["label"],
        "target_unit": target_m.get("unit", ""),
        "target_lag_days": target_lag,
        "target_direction": target_dir,
        "phase_change_date": win_phase_date,
        "status": w_status,
        "label": w_label,
        "detail": w_detail,
        "sufficient": w_status in {"positive", "negative", "flat"},
        "baseline_label": win_baseline_label,
        "on_days": len(w_on_vals),
        "off_days": len(w_off_vals),
        "on_avg": w_on_avg,
        "off_avg": w_off_avg,
        "delta": w_delta,
        "on_median": w_on_med,
        "off_median": w_off_med,
        "on_q1": _quantile(w_on_vals, 0.25),
        "on_q3": _quantile(w_on_vals, 0.75),
        "off_q1": _quantile(w_off_vals, 0.25),
        "off_q3": _quantile(w_off_vals, 0.75),
        "median_delta": w_med_delta,
        "nap_pct": w_nap["nap_pct"] if w_nap else None,
        "nap_counts": w_nap,
        "baseline_slope": w_trend["baseline_slope"],
        "baseline_trending_favorable": w_trend["baseline_trending_favorable"],
        "baseline_trend_start_date": w_trend["baseline_trend_start_date"],
        "baseline_trend_intercept": w_trend["baseline_trend_intercept"],
        "baseline_trend_r": w_trend["baseline_trend_r"],
        "outlier_dates": w_outliers,
        "parent_comparison": None,
        "pearson_r": None,
        "timing_insight": None,
        "scatter_points": [],
        "session_stats": None,
    }


def _build_session_window_impact(
    *,
    base_impact: dict[str, Any],
    target_m: dict[str, Any],
    target_dir: str,
    sess_list: list[dict[str, Any]],
    today_count: int,
) -> dict[str, Any]:
    w_s = [float(s["outcome_num"]) for s in sess_list if s.get("exposure") == "with"]
    wo_s = [float(s["outcome_num"]) for s in sess_list if s.get("exposure") == "without"]
    w_a = _avg(w_s)
    wo_a = _avg(wo_s)
    w_d = round(w_a - wo_a, 2) if (w_a is not None and wo_a is not None) else None
    w_m = _quantile(w_s, 0.5)
    wo_m = _quantile(wo_s, 0.5)
    w_md = round(w_m - wo_m, 2) if (w_m is not None and wo_m is not None) else None
    w_nap = _compute_nap(wo_s, w_s, direction=target_dir)
    if not w_s or not wo_s or w_d is None or w_a is None or wo_a is None:
        s_st = "gathering"
        s_lbl = f"Gathering sessions ({len(w_s)} with · {len(wo_s)} without)"
        s_det = f"Log blocks With and Without to compare {target_m['label']}."
    else:
        w_fl = _noise_floor_for_metric(target_m, w_s, wo_s)
        w_fav = (w_d > 0) if target_dir == "higher" else (w_d < 0)
        s_det = f"{_fmt_num(w_a, target_m)} with vs {_fmt_num(wo_a, target_m)} without ({len(w_s)} vs {len(wo_s)} sessions)"
        if abs(w_d) < w_fl:
            s_st = "flat"
            s_lbl = f"No clear shift in {target_m['label']}"
        else:
            s_st = "positive" if w_fav else "negative"
            s_lbl = f"{'With lift' if w_fav else 'With dip'}: {_fmt_signed_delta(w_d, target_m)} {target_m['label']}"
    return {
        **base_impact,
        "status": s_st,
        "label": s_lbl,
        "detail": s_det,
        "sufficient": s_st in {"positive", "negative", "flat"},
        "on_days": len(w_s),
        "off_days": len(wo_s),
        "on_avg": w_a,
        "off_avg": wo_a,
        "delta": w_d,
        "on_median": w_m,
        "off_median": wo_m,
        "on_q1": _quantile(w_s, 0.25),
        "on_q3": _quantile(w_s, 0.75),
        "off_q1": _quantile(wo_s, 0.25),
        "off_q3": _quantile(wo_s, 0.75),
        "median_delta": w_md,
        "nap_pct": w_nap["nap_pct"] if w_nap else None,
        "nap_counts": w_nap,
        "session_stats": {
            "total": len(sess_list),
            "with_n": len(w_s),
            "without_n": len(wo_s),
            "with_avg": w_a,
            "without_avg": wo_a,
            "delta": w_d,
            "today_count": today_count,
            "sessions": [
                {
                    "id": s["id"],
                    "date": s["local_date"],
                    "occurred_at": s["occurred_at"],
                    "time_label": s.get("time_label") or "",
                    "exposure": s["exposure"],
                    "variable_num": s.get("variable_num"),
                    "outcome_num": s["outcome_num"],
                    "note": s.get("note") or "",
                }
                for s in sess_list[-80:]
            ],
        },
    }


def build_analytics_bundle(
    *,
    daily_logs: list[dict[str, Any]],
    pulses: list[dict[str, Any]],
    experiments: list[dict[str, Any]],
    checkins: list[dict[str, Any]],
    today_str: str,
    window_days: int = 30,
    user_tags: list[dict[str, Any]] | None = None,
    metric_values: list[dict[str, Any]] | None = None,
    metrics_config: list[dict[str, Any]] | None = None,
    goal_preset: str = "focus",
    goal_statement: str = "",
    facet_config: dict[str, Any] | None = None,
    tz_name: str = "UTC",
    experiment_sessions: list[dict[str, Any]] | None = None,
    health_daily_cache: dict[str, dict[str, Any]] | None = None,
    health_catalog: dict[str, Any] | None = None,
    # Ignored legacy kwargs preserved for backward call compatibility
    medications: list[dict[str, Any]] | None = None,
    medication_changes: list[dict[str, Any]] | None = None,
    filter_med_id: str = "",
) -> dict[str, Any]:
    today = date.fromisoformat(today_str[:10])
    today_iso = today.isoformat()
    since_7 = (today - timedelta(days=6)).isoformat()
    since_14 = (today - timedelta(days=13)).isoformat()
    since_win = (today - timedelta(days=max(6, window_days - 1))).isoformat()

    resolved_facets = _resolve_facets(facet_config)
    metrics = normalize_metrics_config(
        metrics_config,
        fallback_facet_config=facet_config,
        preset_key=goal_preset,
    )
    enabled_metrics = [m for m in metrics if m.get("enabled", True)]
    if not enabled_metrics:
        enabled_metrics = metrics[:1]
    metrics_by_key = {m["key"]: m for m in metrics}
    primary_metric = enabled_metrics[0]

    health_days = health_daily_cache or {}
    dyn_health_fields = list((health_catalog or {}).get("available_fields") or [])

    # Ensure any outcome_config attached to an experiment is also indexed for time-series charts
    for exp in experiments:
        ocfg = exp.get("outcome_config")
        if isinstance(ocfg, dict) and ocfg.get("key") and ocfg["key"] not in metrics_by_key:
            norm_o = normalize_metric(ocfg, dynamic_health_fields=dyn_health_fields)
            if norm_o:
                metrics.append(norm_o)
                metrics_by_key[norm_o["key"]] = norm_o
        tkey = str(exp.get("target_metric") or "").strip()
        if tkey and tkey not in metrics_by_key and is_health_outcome_key(tkey):
            hm = lookup_health_field(tkey, dyn_health_fields)
            if hm:
                norm_hm = normalize_metric(
                    {**hm, "type": "number", "source": "health", "health_field": tkey, "enabled": True},
                    dynamic_health_fields=dyn_health_fields,
                )
                if norm_hm:
                    metrics.append(norm_hm)
                    metrics_by_key[norm_hm["key"]] = norm_hm

    # Index pulses, daily_logs, metric_values, and sessions by day
    pulses_by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in pulses:
        pulses_by_day[str(p["local_date"])[:10]].append(p)

    daily_by_day: dict[str, dict[str, Any]] = {
        str(d["local_date"])[:10]: d for d in daily_logs
    }

    mv_manual: dict[tuple[str, str], list[float]] = defaultdict(list)
    mv_health: dict[tuple[str, str], list[float]] = defaultdict(list)
    for mv in metric_values or []:
        d = str(mv.get("local_date") or "")[:10]
        k = str(mv.get("metric_key") or "").strip()
        if not d or not k:
            continue
        val = float(mv["value_num"])
        if str(mv.get("source") or "").lower() == "health":
            mv_health[(d, k)].append(val)
        else:
            mv_manual[(d, k)].append(val)

    # Also expose any Health daily cache numbers for Health-sourced metrics
    for d_str, hrec in health_days.items():
        if not isinstance(hrec, dict):
            continue
        for m in metrics:
            hf = str(m.get("health_field") or "")
            if m.get("source") == "health" and hf and not mv_health.get((d_str, m["key"])):
                raw_v = hrec.get(hf)
                if raw_v is not None and not isinstance(raw_v, bool):
                    try:
                        mv_health[(d_str, m["key"])].append(float(raw_v))
                    except (TypeError, ValueError):
                        pass

    all_days = (
        set(pulses_by_day.keys())
        | set(daily_by_day.keys())
        | set(health_days.keys())
        | {d for d, _k in mv_manual.keys()}
        | {d for d, _k in mv_health.keys()}
    )

    day_metric_val: dict[str, dict[str, float]] = defaultdict(dict)
    day_metric_src: dict[str, dict[str, str]] = defaultdict(dict)
    day_tags: dict[str, set[str]] = defaultdict(set)
    day_has_signal: set[str] = set()

    for day in sorted(all_days):
        dl = daily_by_day.get(day) or {}
        ps = pulses_by_day.get(day) or []

        for t in dl.get("context_tags") or []:
            if t:
                day_tags[day].add(str(t))
        for p in ps:
            for t in p.get("tags") or []:
                if t:
                    day_tags[day].add(str(t))

        if ps or dl.get("note") or day_tags[day]:
            day_has_signal.add(day)

        for m in metrics:
            mkey = m["key"]
            slot = m.get("slot") or ""
            cutoff = _parse_iso(str(m.get("effective_from") or ""))
            vals: list[float] = []
            src = "manual"

            if m["type"] == "scale_1_3" and slot in FACET_SLOTS:
                for p in ps:
                    v = p.get(slot)
                    if v in {1, 2, 3} and _pulse_meets_cutoff(p, cutoff):
                        vals.append(float(v))
                if dl.get(slot) in {1, 2, 3} and (
                    cutoff is None or day >= cutoff.date().isoformat()
                ):
                    vals.append(float(dl[slot]))
                if mv_manual.get((day, mkey)):
                    vals.extend(mv_manual[(day, mkey)])
            else:
                if mv_manual.get((day, mkey)):
                    vals.extend(mv_manual[(day, mkey)])
                    src = "manual"
                elif mv_health.get((day, mkey)):
                    vals.extend(mv_health[(day, mkey)])
                    src = "health"

            avg_v = _avg(vals)
            if avg_v is not None:
                day_metric_val[day][mkey] = avg_v
                day_metric_src[day][mkey] = src
                day_has_signal.add(day)

    window_dates = [(today - timedelta(days=o)).isoformat() for o in range(window_days - 1, -1, -1)]

    referenced_metric_keys = {
        str(e.get("target_metric") or "").strip()
        for e in experiments
        if str(e.get("target_metric") or "").strip()
    }
    series_metrics = [
        m for m in metrics if m.get("enabled", True) or m["key"] in referenced_metric_keys
    ] or enabled_metrics

    metric_series: list[dict[str, Any]] = []
    for m in series_metrics:
        mkey = m["key"]
        pts: list[dict[str, Any]] = []
        rolling: list[float] = []
        win_vals: list[float] = []
        has_health = False

        for pre_o in range(window_days + 5, window_days - 1, -1):
            pre_d = (today - timedelta(days=pre_o)).isoformat()
            pv = day_metric_val.get(pre_d, {}).get(mkey)
            if pv is not None:
                rolling.append(pv)
                if len(rolling) > 7:
                    rolling.pop(0)

        for d_str in window_dates:
            v = day_metric_val.get(d_str, {}).get(mkey)
            src = day_metric_src.get(d_str, {}).get(mkey, "")
            if src == "health":
                has_health = True
            if v is not None:
                win_vals.append(v)
                rolling.append(v)
                if len(rolling) > 7:
                    rolling.pop(0)
            ma7 = _avg(rolling) if (v is not None and len(rolling) >= 2) else None
            pts.append(
                {
                    "date": d_str,
                    "value": v,
                    "ma7": ma7,
                    "source": src,
                }
            )

        metric_series.append(
            {
                "key": mkey,
                "label": m["label"],
                "type": m["type"],
                "unit": m.get("unit", ""),
                "direction": m.get("direction", "higher"),
                "lag_days": int(m.get("lag_days") or 0),
                "source": m.get("source", "manual"),
                "health_field": m.get("health_field", ""),
                "options": m.get("options") or {},
                "slot": m.get("slot", ""),
                "logged_days": len(win_vals),
                "avg": _avg(win_vals),
                "min": round(min(win_vals), 2) if win_vals else None,
                "max": round(max(win_vals), 2) if win_vals else None,
                "has_health_data": has_health,
                "points": pts,
            }
        )

    slot_to_key = {m["slot"]: m["key"] for m in metrics if m.get("slot") in FACET_SLOTS}
    series: list[dict[str, Any]] = []
    for d_str in window_dates:
        dm = day_metric_val.get(d_str) or {}
        series.append(
            {
                "date": d_str,
                "focus": dm.get(slot_to_key.get("focus", "focus")),
                "mood": dm.get(slot_to_key.get("mood", "mood")),
                "energy": dm.get(slot_to_key.get("energy", "energy")),
                "metrics": dict(dm),
                "pulse_count": len(pulses_by_day.get(d_str) or []),
            }
        )

    logged_7 = sum(1 for d in day_has_signal if d >= since_7)
    logged_14 = sum(1 for d in day_has_signal if d >= since_14)
    logged_win_dates = sorted(d for d in day_has_signal if d >= since_win)
    pulses_win = [p for p in pulses if str(p["local_date"])[:10] >= since_win]
    pulses_7 = sum(1 for p in pulses if str(p["local_date"])[:10] >= since_7)

    tod_buckets: dict[str, list[dict[str, Any]]] = {"morning": [], "afternoon": [], "evening": []}
    for p in pulses_win:
        b = _time_bucket(
            str(p.get("time_label") or ""),
            str(p.get("occurred_at") or ""),
            str(p.get("tz") or tz_name or "UTC"),
        )
        tod_buckets[b].append(p)

    time_of_day = {
        name: {
            "count": len(items),
            "focus": _avg([float(p["focus"]) for p in items if p.get("focus") in {1, 2, 3}]),
            "mood": _avg([float(p["mood"]) for p in items if p.get("mood") in {1, 2, 3}]),
            "energy": _avg([float(p["energy"]) for p in items if p.get("energy") in {1, 2, 3}]),
        }
        for name, items in tod_buckets.items()
    }

    # Lag-aware Tag Correlations for every enabled metric
    tag_label_map: dict[str, str] = {**CONTEXT_TAG_LABELS, **MED_FEEL_LABELS}
    for ut in user_tags or []:
        tag_label_map[str(ut["slug"])] = str(ut["label"])
    observed_tags = {t for d in logged_win_dates for t in day_tags.get(d, set())}
    for t in observed_tags:
        tag_label_map.setdefault(t, t.replace("_", " ").capitalize())

    tag_signals_by_metric: dict[str, list[dict[str, Any]]] = {}
    for m in enabled_metrics:
        mkey = m["key"]
        lag = int(m.get("lag_days") or 0)
        direction = str(m.get("direction") or "higher")
        unit = str(m.get("unit") or "")
        sigs: list[dict[str, Any]] = []

        for tag, label in tag_label_map.items():
            with_vals: list[float] = []
            without_vals: list[float] = []
            for d_str in logged_win_dates:
                tgt_day = (date.fromisoformat(d_str) + timedelta(days=lag)).isoformat()
                val = day_metric_val.get(tgt_day, {}).get(mkey)
                if val is None:
                    continue
                if tag in day_tags.get(d_str, set()):
                    with_vals.append(val)
                else:
                    without_vals.append(val)

            if len(with_vals) < 4 or len(without_vals) < 4:
                continue
            w_avg = _avg(with_vals)
            wo_avg = _avg(without_vals)
            if w_avg is None or wo_avg is None:
                continue
            delta = round(w_avg - wo_avg, 2)
            floor = _noise_floor_for_metric(m, with_vals, without_vals) * 0.75
            if abs(delta) < floor:
                continue
            favorable = (delta > 0) if direction == "higher" else (delta < 0)
            sigs.append(
                {
                    "tag": tag,
                    "label": label,
                    "metric_key": mkey,
                    "metric_label": m["label"],
                    "unit": unit,
                    "lag_days": lag,
                    "days_with": len(with_vals),
                    "days_without": len(without_vals),
                    "with_avg": w_avg,
                    "without_avg": wo_avg,
                    "delta": delta,
                    "delta_display": _fmt_signed_delta(delta, m),
                    "favorable": favorable,
                    "magnitude": round(abs(delta) / max(0.1, floor), 2),
                }
            )
        sigs.sort(key=lambda x: x["magnitude"], reverse=True)
        tag_signals_by_metric[mkey] = sigs

    # Index check-ins and per-session logs by experiment
    checkins_by_exp: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in checkins:
        checkins_by_exp[str(c["experiment_id"])].append(c)

    sessions_by_exp: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s in experiment_sessions or []:
        sessions_by_exp[str(s["experiment_id"])].append(s)

    raw_exp_by_id = {str(e["id"]): e for e in experiments}
    active_retest_by_parent: dict[str, str] = {}
    for e in experiments:
        pid = str(e.get("parent_experiment_id") or "").strip()
        if pid and e.get("status") in {"active", "queued"}:
            active_retest_by_parent[pid] = str(e["id"])

    enriched_experiments: list[dict[str, Any]] = []
    rotate_ready: list[dict[str, Any]] = []
    queued_ready: list[dict[str, Any]] = []

    for exp in experiments:
        eid = str(exp["id"])
        effort_key = normalize_effort(exp.get("lift"))
        cadence = "session" if str(exp.get("cadence") or "daily").strip().lower() == "session" else "daily"
        track_time = bool(exp.get("track_time"))
        vcfg = normalize_variable_config(
            exp.get("variable_config"),
            title=str(exp.get("title") or ""),
            track_time=track_time,
            cadence=cadence,
            dynamic_health_fields=dyn_health_fields,
        )
        vtype = str(vcfg.get("type") or "binary")
        vsource = str(vcfg.get("source") or "manual")
        track_time = track_time or vtype in {"timed", "health_time"}

        raw_target = str(exp.get("target_metric") or "").strip()
        ocfg = exp.get("outcome_config") if isinstance(exp.get("outcome_config"), dict) else None
        base_m = metrics_by_key.get(raw_target) if raw_target else None
        norm_o = normalize_metric(ocfg, dynamic_health_fields=dyn_health_fields) if ocfg else None
        if base_m and norm_o and norm_o["key"] == base_m["key"]:
            target_m = {**base_m, "lag_days": int(norm_o.get("lag_days") or 0)}
        else:
            target_m = base_m or norm_o or primary_metric
        target_mkey = str(target_m["key"])
        target_lag = int(target_m.get("lag_days") or 0)
        target_dir = str(target_m.get("direction") or "higher")

        start_d = date.fromisoformat(exp["start_date"][:10])
        start_iso = start_d.isoformat()
        elapsed_days = max(1, (today - start_d).days + 1)
        target_days = int(exp.get("target_days") or 7)
        target_end_date = (start_d + timedelta(days=max(1, target_days) - 1)).isoformat()
        days_remaining = max(0, target_days - elapsed_days)

        manual_c_list = checkins_by_exp.get(eid) or []
        manual_by_date: dict[str, dict[str, Any]] = {
            str(c["local_date"])[:10]: c for c in manual_c_list
        }

        # Merge Health-sourced variable evaluations with manual overrides
        effective_by_date: dict[str, dict[str, Any]] = {}
        eval_dates = set(manual_by_date.keys())
        if vsource == "health" and cadence == "daily":
            eval_dates |= set(health_days.keys())
            eval_dates.add(today_iso)

        for d_iso in sorted(eval_dates):
            man = manual_by_date.get(d_iso)
            h_eval = (
                evaluate_health_variable_day(
                    vcfg,
                    health_days.get(d_iso),
                    is_today=(d_iso == today_iso),
                )
                if (vsource == "health" and cadence == "daily")
                else None
            )
            if man is not None and str(man.get("status") or "") == "health_note":
                if h_eval is not None:
                    effective_by_date[d_iso] = {
                        "date": d_iso,
                        "status": str(h_eval["status"]),
                        "logged_time": str(h_eval.get("logged_time") or ""),
                        "variable_num": h_eval.get("variable_num"),
                        "note": str(man.get("note") or ""),
                        "source": "health",
                        "display": str(h_eval.get("display") or ""),
                        "has_health_backing": True,
                        "health_display": str(h_eval.get("display") or ""),
                    }
            elif man is not None:
                effective_by_date[d_iso] = {
                    "date": d_iso,
                    "status": str(man.get("status") or "done"),
                    "logged_time": str(man.get("logged_time") or ""),
                    "variable_num": man.get("variable_num"),
                    "note": str(man.get("note") or ""),
                    "source": "manual",
                    "display": "",
                    "has_health_backing": h_eval is not None,
                    "health_display": str(h_eval.get("display") or "") if h_eval is not None else "",
                }
            elif h_eval is not None:
                effective_by_date[d_iso] = {
                    "date": d_iso,
                    "status": str(h_eval["status"]),
                    "logged_time": str(h_eval.get("logged_time") or ""),
                    "variable_num": h_eval.get("variable_num"),
                    "note": "",
                    "source": "health",
                    "display": str(h_eval.get("display") or ""),
                    "has_health_backing": True,
                    "health_display": str(h_eval.get("display") or ""),
                }

        done_dates = {
            d for d, r in effective_by_date.items() if r["status"] in {"done", "partial", "on_track"}
        }
        partial_dates = {d for d, r in effective_by_date.items() if r["status"] == "partial"}
        skipped_dates = {d for d, r in effective_by_date.items() if r["status"] == "skipped"}

        exp_sessions = sorted(
            sessions_by_exp.get(eid) or [],
            key=lambda r: (str(r.get("local_date") or ""), str(r.get("occurred_at") or ""), str(r.get("created_at") or "")),
        )
        today_sessions = [s for s in exp_sessions if str(s.get("local_date") or "")[:10] == today_iso]
        if cadence == "session":
            session_dates = {str(s["local_date"])[:10] for s in exp_sessions}
            done_dates |= session_dates

        cycle_done = sum(1 for d in done_dates if d >= start_iso)
        cycle_partial = sum(1 for d in partial_dates if d >= start_iso)
        cycle_logged = sum(1 for d in (done_dates | skipped_dates) if d >= start_iso)

        # Consecutive streak
        current_streak = 0
        if today_iso in done_dates:
            cursor = today
            while cursor.isoformat() in done_dates:
                current_streak += 1
                cursor -= timedelta(days=1)
        elif today_iso not in skipped_dates:
            cursor = today - timedelta(days=1)
            while cursor.isoformat() in done_dates:
                current_streak += 1
                cursor -= timedelta(days=1)

        def _paired_val(src_day: str, mkey: str = target_mkey, lag: int = target_lag) -> float | None:
            tgt = (date.fromisoformat(src_day) + timedelta(days=lag)).isoformat()
            return day_metric_val.get(tgt, {}).get(mkey)

        # Compute impact, chart_mode, scatter points, and session stats
        is_continuous_var = cadence == "daily" and vtype in {"timed", "number", "health_time", "health_number"}
        scatter_points: list[dict[str, Any]] = []
        split_insight: dict[str, Any] | None = None
        pearson_r: float | None = None
        session_stats: dict[str, Any] | None = None

        on_vals: list[float] = []
        off_vals: list[float] = []
        on_dated_pairs: list[tuple[str, float]] = []
        off_dated_pairs: list[tuple[str, float]] = []
        on_avg: float | None = None
        off_avg: float | None = None
        delta: float | None = None
        baseline_label = "Pre-trial baseline"
        baseline_trend_info: dict[str, Any] = {
            "baseline_slope": None,
            "baseline_trending_favorable": False,
            "baseline_trend_start_date": "",
            "baseline_trend_intercept": None,
            "baseline_trend_r": None,
        }
        outlier_dates: list[str] = []

        if cadence == "session":
            chart_mode = "session_compare"
            with_sessions = [s for s in exp_sessions if s.get("exposure") == "with"]
            without_sessions = [s for s in exp_sessions if s.get("exposure") == "without"]
            with_vals = [float(s["outcome_num"]) for s in with_sessions]
            without_vals = [float(s["outcome_num"]) for s in without_sessions]
            on_vals = with_vals
            off_vals = without_vals
            on_avg = _avg(with_vals)
            off_avg = _avg(without_vals)
            delta = round(on_avg - off_avg, 2) if (on_avg is not None and off_avg is not None) else None
            baseline_label = "Without blocks"

            if len(with_vals) == 0 and len(without_vals) == 0:
                sig_status = "gathering"
                sig_label = "No sessions logged yet"
                sig_detail = f"Log blocks With and Without to compare {target_m['label']}."
            elif len(with_vals) < 3 or len(without_vals) < 3 or delta is None or on_avg is None or off_avg is None:
                sig_status = "gathering"
                sig_label = f"Gathering sessions ({len(with_vals)} with · {len(without_vals)} without)"
                sig_detail = f"Needs 3+ sessions each With and Without to compare {target_m['label']}."
            else:
                floor = _noise_floor_for_metric(target_m, with_vals, without_vals)
                favorable = (delta > 0) if target_dir == "higher" else (delta < 0)
                unit = str(target_m.get("unit") or "")
                sep = "" if (not unit or unit.startswith("/")) else " "
                raw_cmp = (
                    f"{_fmt_num(on_avg, target_m)} with vs {_fmt_num(off_avg, target_m)}{sep}{unit} without "
                    f"({len(with_vals)} vs {len(without_vals)} sessions)"
                )
                if abs(delta) < floor:
                    sig_status = "flat"
                    sig_label = f"No clear shift in {target_m['label']} yet"
                    sig_detail = raw_cmp
                else:
                    sig_status = "positive" if favorable else "negative"
                    prefix = "With lift" if favorable else "With dip"
                    sig_label = f"{prefix}: {_fmt_signed_delta(delta, target_m)} {target_m['label']}"
                    sig_detail = raw_cmp

            session_stats = {
                "total": len(exp_sessions),
                "with_n": len(with_vals),
                "without_n": len(without_vals),
                "with_avg": on_avg,
                "without_avg": off_avg,
                "delta": delta,
                "today_count": len(today_sessions),
                "sessions": [
                    {
                        "id": s["id"],
                        "date": s["local_date"],
                        "occurred_at": s["occurred_at"],
                        "time_label": s.get("time_label") or "",
                        "exposure": s["exposure"],
                        "variable_num": s.get("variable_num"),
                        "outcome_num": s["outcome_num"],
                        "note": s.get("note") or "",
                    }
                    for s in exp_sessions[-80:]
                ],
            }

        else:
            # Daily experiment (binary / health_rule OR continuous / timed)
            chart_mode = "scatter" if is_continuous_var else "timeseries"

            # Build continuous/timed scatter pairs when applicable
            if is_continuous_var:
                for d_iso, rec in sorted(effective_by_date.items()):
                    if rec["status"] == "skipped":
                        continue
                    x_val: float | None = None
                    if vtype in {"timed", "health_time"}:
                        if rec.get("variable_num") is not None:
                            x_val = float(rec["variable_num"])
                        else:
                            m_val = _hhmm_to_minutes(str(rec.get("logged_time") or ""))
                            x_val = float(m_val) if m_val is not None else None
                    else:
                        if rec.get("variable_num") is not None:
                            x_val = float(rec["variable_num"])
                    y_val = _paired_val(d_iso)
                    if x_val is not None and y_val is not None:
                        paired_d = (date.fromisoformat(d_iso) + timedelta(days=target_lag)).isoformat()
                        scatter_points.append(
                            {
                                "date": d_iso,
                                "paired_date": paired_d,
                                "x": round(x_val, 2),
                                "x_display": _fmt_var_val(x_val, vcfg),
                                "y": round(y_val, 2),
                                "source": rec["source"],
                                "note": rec.get("note", ""),
                            }
                        )

                if len(scatter_points) >= 4:
                    pearson_r = _pearson_r(
                        [pt["x"] for pt in scatter_points],
                        [pt["y"] for pt in scatter_points],
                    )
                    by_x = sorted(scatter_points, key=lambda pt: pt["x"])
                    mid = len(by_x) // 2
                    low_half = by_x[:mid]
                    high_half = by_x[mid:]
                    if low_half and high_half and low_half[-1]["x"] < high_half[0]["x"]:
                        cutoff_x = (low_half[-1]["x"] + high_half[0]["x"]) / 2.0
                        low_avg = _avg([pt["y"] for pt in low_half])
                        high_avg = _avg([pt["y"] for pt in high_half])
                        if low_avg is not None and high_avg is not None:
                            is_time = vtype in {"timed", "health_time"} or vcfg.get("unit") == "time"
                            cut_lbl = _fmt_var_val(cutoff_x, vcfg)
                            split_insight = {
                                "is_time": is_time,
                                "cutoff_x": round(cutoff_x, 2),
                                "cutoff_label": cut_lbl,
                                "low_n": len(low_half),
                                "high_n": len(high_half),
                                "low_avg": low_avg,
                                "high_avg": high_avg,
                                "early_avg": low_avg,
                                "late_avg": high_avg,
                                "delta": round(high_avg - low_avg, 2),
                                "summary": (
                                    f"Before {cut_lbl}: {_fmt_num(low_avg, target_m)} ({len(low_half)}d) "
                                    f"vs after: {_fmt_num(high_avg, target_m)} ({len(high_half)}d)"
                                    if is_time
                                    else f"Below {cut_lbl}: {_fmt_num(low_avg, target_m)} ({len(low_half)}d) "
                                    f"vs {cut_lbl}+: {_fmt_num(high_avg, target_m)} ({len(high_half)}d)"
                                ),
                            }

            # Standard lag-aware On vs Off comparison for daily trials
            if int(exp.get("rotated_count") or 0) > 0:
                active_done_dates = sorted(d for d in done_dates if d >= start_iso)
            else:
                active_done_dates = sorted(done_dates)

            on_dated_pairs = [
                ((date.fromisoformat(d) + timedelta(days=target_lag)).isoformat(), v)
                for d in active_done_dates
                if (v := _paired_val(d)) is not None
            ]
            on_vals = [v for _, v in on_dated_pairs]

            pre_start = (start_d - timedelta(days=10)).isoformat()
            pre_end = (start_d - timedelta(days=1)).isoformat()
            pre_pairs = [
                ((date.fromisoformat(d) + timedelta(days=target_lag)).isoformat(), v)
                for d in sorted(all_days)
                if pre_start <= d <= pre_end and d not in done_dates and (v := _paired_val(d)) is not None
            ]
            skipped_pairs = [
                ((date.fromisoformat(d) + timedelta(days=target_lag)).isoformat(), v)
                for d in sorted(skipped_dates)
                if (v := _paired_val(d)) is not None
            ]
            all_off_pairs = [
                ((date.fromisoformat(d) + timedelta(days=target_lag)).isoformat(), v)
                for d in sorted(all_days)
                if d not in done_dates and (v := _paired_val(d)) is not None
            ]

            if len(skipped_pairs) >= 4 and vsource == "health" and vtype == "health_rule":
                off_dated_pairs = skipped_pairs
                baseline_label = "Missed days"
            elif len(pre_pairs) >= 4:
                off_dated_pairs = pre_pairs
                baseline_label = "Pre-trial baseline"
            else:
                off_dated_pairs = all_off_pairs
                baseline_label = "Other days"
            off_vals = [v for _, v in off_dated_pairs]

            sced_floor = _noise_floor_for_metric(target_m, on_vals, off_vals)
            trend_source_pairs = pre_pairs if len(pre_pairs) >= 4 else [
                (d, v) for d, v in off_dated_pairs if d < (start_d + timedelta(days=target_lag)).isoformat()
            ]
            baseline_trend_info = _compute_baseline_trend(
                trend_source_pairs, direction=target_dir, floor=sced_floor
            )
            outlier_dates = _detect_phase_outliers(
                on_dated_pairs,
                q1=_quantile(on_vals, 0.25),
                q3=_quantile(on_vals, 0.75),
                floor=sced_floor,
            )

            on_avg = _avg(on_vals)
            off_avg = _avg(off_vals)
            delta = round(on_avg - off_avg, 2) if (on_avg is not None and off_avg is not None) else None

            handled_continuous = False
            if is_continuous_var and split_insight is not None and len(scatter_points) >= 4:
                # Continuous / timed trial evaluated directly by high-vs-low split + correlation
                low_y = [pt["y"] for pt in sorted(scatter_points, key=lambda p: p["x"])[: len(scatter_points) // 2]]
                high_y = [pt["y"] for pt in sorted(scatter_points, key=lambda p: p["x"])[len(scatter_points) // 2 :]]
                sp_delta = float(split_insight["delta"])
                floor = _noise_floor_for_metric(target_m, high_y, low_y)
                r_txt = f" · r={pearson_r:+.2f}" if pearson_r is not None else ""
                if abs(sp_delta) >= floor:
                    handled_continuous = True
                    # For time/higher-is-better: note whichever side is better plainly
                    best_earlier = (
                        (sp_delta < 0 and target_dir == "higher")
                        or (sp_delta > 0 and target_dir == "lower")
                    )
                    sig_status = "positive"
                    if split_insight["is_time"]:
                        lead = (
                            f"Earlier ({split_insight['cutoff_label']}) wins"
                            if best_earlier
                            else f"Later ({split_insight['cutoff_label']}) wins"
                        )
                        sig_label = f"{lead}: {_fmt_signed_delta(abs(sp_delta) if target_dir == 'higher' else -abs(sp_delta), target_m)} {target_m['label']}"
                    else:
                        favorable = (sp_delta > 0) if target_dir == "higher" else (sp_delta < 0)
                        sig_status = "positive" if favorable else "negative"
                        sig_label = f"{'Higher' if sp_delta > 0 else 'Lower'} {vcfg['label']}: {_fmt_signed_delta(sp_delta, target_m)} {target_m['label']}"
                    sig_detail = f"{split_insight['summary']}{r_txt}"
                elif len(on_vals) < 4 or len(off_vals) < 4 or delta is None or on_avg is None or off_avg is None:
                    handled_continuous = True
                    sig_status = "flat"
                    sig_label = f"No clear shift in {target_m['label']} yet"
                    sig_detail = f"{split_insight['summary']}{r_txt}"

            if handled_continuous:
                pass
            elif len(on_vals) < 4 or len(off_vals) < 4 or delta is None or on_avg is None or off_avg is None:
                sig_status = "gathering"
                cnt_n = len(scatter_points) if is_continuous_var else len(on_vals)
                sig_label = f"Gathering data ({cnt_n}/4 days)"
                lag_txt = "next-morning " if target_lag else ""
                sig_detail = f"Needs 4+ paired {lag_txt}{target_m['label']} days to check for a shift."
            else:
                floor = _noise_floor_for_metric(target_m, on_vals, off_vals)
                favorable = (delta > 0) if target_dir == "higher" else (delta < 0)
                unit = str(target_m.get("unit") or "")
                sep = "" if (not unit or unit.startswith("/")) else " "
                lag_note = "next morning" if target_lag else "same day"
                raw_cmp = f"{_fmt_num(on_avg, target_m)} vs {_fmt_num(off_avg, target_m)}{sep}{unit} ({baseline_label}, {lag_note})"
                if abs(delta) < floor:
                    sig_status = "flat"
                    sig_label = f"No clear shift in {target_m['label']} yet"
                    sig_detail = raw_cmp
                else:
                    sig_status = "positive" if favorable else "negative"
                    prefix = "Early lift" if favorable else "Dip"
                    sig_label = f"{prefix}: {_fmt_signed_delta(delta, target_m)} {target_m['label']}"
                    sig_detail = raw_cmp

        on_median = _quantile(on_vals, 0.5)
        off_median = _quantile(off_vals, 0.5)
        on_q1 = _quantile(on_vals, 0.25)
        on_q3 = _quantile(on_vals, 0.75)
        off_q1 = _quantile(off_vals, 0.25)
        off_q3 = _quantile(off_vals, 0.75)
        median_delta = (
            round(on_median - off_median, 2)
            if (on_median is not None and off_median is not None)
            else None
        )
        nap_info = _compute_nap(off_vals, on_vals, direction=target_dir)

        impact: dict[str, Any] = {
            "kind": "lever",
            "cadence": cadence,
            "chart_mode": chart_mode,
            "target_metric": target_mkey,
            "target_metric_label": target_m["label"],
            "target_unit": target_m.get("unit", ""),
            "target_lag_days": target_lag,
            "target_direction": target_dir,
            "phase_change_date": (start_d + timedelta(days=target_lag)).isoformat() if cadence == "daily" else "",
            "status": sig_status,
            "label": sig_label,
            "detail": sig_detail,
            "sufficient": sig_status in {"positive", "negative", "flat"},
            "baseline_label": baseline_label,
            "on_days": len(on_vals),
            "off_days": len(off_vals),
            "on_avg": on_avg,
            "off_avg": off_avg,
            "delta": delta,
            "on_median": on_median,
            "off_median": off_median,
            "on_q1": on_q1,
            "on_q3": on_q3,
            "off_q1": off_q1,
            "off_q3": off_q3,
            "median_delta": median_delta,
            "nap_pct": nap_info["nap_pct"] if nap_info else None,
            "nap_counts": nap_info,
            "baseline_slope": baseline_trend_info["baseline_slope"],
            "baseline_trending_favorable": baseline_trend_info["baseline_trending_favorable"],
            "baseline_trend_start_date": baseline_trend_info["baseline_trend_start_date"],
            "baseline_trend_intercept": baseline_trend_info["baseline_trend_intercept"],
            "baseline_trend_r": baseline_trend_info["baseline_trend_r"],
            "outlier_dates": outlier_dates,
            "parent_comparison": None,
            "pearson_r": pearson_r,
            "timing_insight": split_insight,
            "scatter_points": scatter_points,
            "session_stats": session_stats,
        }

        today_eff = effective_by_date.get(today_iso)
        today_manual = manual_by_date.get(today_iso)
        ready_for_verdict = exp["status"] == "active" and elapsed_days >= target_days
        is_rotate_ready = (
            exp["status"] == "shelved"
            and bool(exp.get("rotate_after_date"))
            and str(exp["rotate_after_date"])[:10] <= today_iso
        )

        waiting_on_id = str(exp.get("waiting_on_experiment_id") or "")
        blocker = raw_exp_by_id.get(waiting_on_id) if waiting_on_id else None
        waiting_on_title = str(blocker.get("title") or "") if blocker else ""
        is_queue_ready = exp["status"] == "queued" and (
            blocker is None or str(blocker.get("status") or "") != "active"
        )

        # Habits <-> Experiments provenance & evidence pill
        has_trial_evidence = bool(
            exp.get("evidence_summary")
            or exp.get("graduated_at")
            and (
                len(done_dates) > 0
                or len(exp_sessions) > 0
                or bool(exp.get("verdict_helped"))
            )
            and bool(raw_target)
        )
        evidence_badge = str(exp.get("evidence_summary") or "").strip()
        if not evidence_badge and has_trial_evidence:
            if cadence == "session" and len(exp_sessions) > 0:
                if delta is not None and on_avg is not None and off_avg is not None:
                    evidence_badge = f"{target_m['label']} {_fmt_signed_delta(delta, target_m)} · {len(exp_sessions)} sessions"
                else:
                    evidence_badge = f"{target_m['label']} · {len(exp_sessions)} sessions"
            elif delta is not None and len(on_vals) >= 4:
                evidence_badge = f"{target_m['label']} {_fmt_signed_delta(delta, target_m)} · {len(done_dates)}d trial"
            elif len(done_dates) > 0:
                evidence_badge = f"{target_m['label']} · {len(done_dates)}d trial"

        recent_checkins_limit = max(30, window_days + 5)
        recent_checkins_rows = [
            {
                "date": r["date"],
                "status": r["status"],
                "logged_time": r.get("logged_time", ""),
                "variable_num": r.get("variable_num"),
                "source": r.get("source", "manual"),
                "display": r.get("display", ""),
                "has_health_backing": bool(r.get("has_health_backing", False)),
                "health_display": r.get("health_display", ""),
                "note": r.get("note", ""),
                "paired_date": (date.fromisoformat(r["date"][:10]) + timedelta(days=target_lag)).isoformat(),
                "paired_value": _paired_val(r["date"]),
            }
            for r in sorted(effective_by_date.values(), key=lambda row: row["date"], reverse=True)[:recent_checkins_limit]
        ]

        # HABITS-2: Calm rolling 21-day weighted Consistency Rhythm & non-shaming 14-day drift check
        all_logged_iso = [d for d in (done_dates | skipped_dates) if d <= today_iso]
        eff_rhythm_start = min([start_iso, *all_logged_iso]) if all_logged_iso else start_iso
        if eff_rhythm_start > today_iso:
            eff_rhythm_start = today_iso
        rhythm_21_dates = [
            (today - timedelta(days=o)).isoformat()
            for o in range(20, -1, -1)
            if (today - timedelta(days=o)).isoformat() >= eff_rhythm_start
        ] or [today_iso]

        def _rhythm_day_score(
            d_str: str,
            *,
            eff_map: dict[str, dict[str, Any]] = effective_by_date,
            cad: str = cadence,
            done_set: set[str] = done_dates,
        ) -> float:
            rec = eff_map.get(d_str)
            if rec is not None:
                st = rec.get("status", "")
                if st in {"done", "on_track"}:
                    return 1.0
                if st == "partial":
                    return 0.5
                return 0.0
            if cad == "session" and d_str in done_set:
                return 1.0
            return 0.0

        n_21 = len(rhythm_21_dates)
        w_sum = 0.0
        s_sum = 0.0
        for idx, d_str in enumerate(rhythm_21_dates):
            w = 0.75 + 0.5 * (idx / (n_21 - 1)) if n_21 > 1 else 1.0
            w_sum += w
            s_sum += w * _rhythm_day_score(d_str)
        rolling_consistency_21d = int(round((s_sum / w_sum) * 100)) if w_sum > 0 else 0

        rhythm_14_dates = [d for d in rhythm_21_dates if d >= since_14]
        recent_14d_rate = (
            int(round((sum(_rhythm_day_score(d) for d in rhythm_14_dates) / len(rhythm_14_dates)) * 100))
            if rhythm_14_dates
            else None
        )
        quiet_drift = bool(
            exp["status"] == "playbook"
            and len(rhythm_14_dates) >= 7
            and recent_14d_rate is not None
            and recent_14d_rate < 45
            and (has_trial_evidence or len(done_dates) >= 3)
        )

        # HABITS-3.16: Original Trial vs Last 30d SCED evidence windows for graduated Habits
        trial_evidence: dict[str, Any] | None = None
        recent_evidence: dict[str, Any] | None = None
        if exp["status"] == "playbook" and has_trial_evidence and bool(raw_target):
            recent_30_start = (today - timedelta(days=29)).isoformat()

            if cadence == "daily":
                t_done = sorted(d for d in done_dates if start_iso <= d <= target_end_date)
                t_partial = sorted(d for d in partial_dates if start_iso <= d <= target_end_date)
                t_on_pairs = [
                    ((date.fromisoformat(d) + timedelta(days=target_lag)).isoformat(), v)
                    for d in t_done
                    if (v := _paired_val(d)) is not None
                ]
                t_pre_start = (start_d - timedelta(days=10)).isoformat()
                t_pre_end = (start_d - timedelta(days=1)).isoformat()
                t_pre_pairs = [
                    ((date.fromisoformat(d) + timedelta(days=target_lag)).isoformat(), v)
                    for d in sorted(all_days)
                    if t_pre_start <= d <= t_pre_end and d not in done_dates and (v := _paired_val(d)) is not None
                ]
                t_fallback_off = [
                    ((date.fromisoformat(d) + timedelta(days=target_lag)).isoformat(), v)
                    for d in sorted(all_days)
                    if d <= target_end_date and d not in done_dates and (v := _paired_val(d)) is not None
                ]
                if len(t_pre_pairs) >= 4:
                    t_off_pairs = t_pre_pairs
                    t_base_lbl = "Pre-trial baseline"
                else:
                    t_off_pairs = t_fallback_off
                    t_base_lbl = "Pre-trial days"

                t_phase_date = (start_d + timedelta(days=target_lag)).isoformat()
                t_impact = _build_daily_window_impact(
                    target_m=target_m,
                    target_mkey=target_mkey,
                    target_lag=target_lag,
                    target_dir=target_dir,
                    win_on_pairs=t_on_pairs,
                    win_off_pairs=t_off_pairs,
                    win_baseline_label=t_base_lbl,
                    win_phase_date=t_phase_date,
                    trend_pairs=t_pre_pairs if len(t_pre_pairs) >= 4 else [p for p in t_off_pairs if p[0] < t_phase_date],
                )

                # Build dedicated Original Trial outcome series covering Phase A baseline -> Phase B trial end
                base_start_d = start_d - timedelta(days=10)
                if t_off_pairs:
                    first_off_d = date.fromisoformat(t_off_pairs[0][0][:10])
                    base_start_d = min(base_start_d, first_off_d - timedelta(days=target_lag))
                series_start_d = base_start_d + timedelta(days=target_lag)
                series_end_d = date.fromisoformat(target_end_date) + timedelta(days=target_lag)
                if series_end_d > today:
                    series_end_d = today
                t_span = max(7, (series_end_d - series_start_d).days + 1)
                t_dates = [(series_start_d + timedelta(days=i)).isoformat() for i in range(t_span)]
                t_pts: list[dict[str, Any]] = []
                t_vals: list[float] = []
                t_has_health = False
                for d_s in t_dates:
                    v_s = day_metric_val.get(d_s, {}).get(target_mkey)
                    s_s = day_metric_src.get(d_s, {}).get(target_mkey, "")
                    if s_s == "health":
                        t_has_health = True
                    if v_s is not None:
                        t_vals.append(v_s)
                    t_pts.append({"date": d_s, "value": v_s, "ma7": None, "source": s_s})

                t_series = {
                    "key": target_mkey,
                    "label": target_m["label"],
                    "type": target_m["type"],
                    "unit": target_m.get("unit", ""),
                    "direction": target_dir,
                    "lag_days": target_lag,
                    "source": target_m.get("source", "manual"),
                    "health_field": target_m.get("health_field", ""),
                    "options": target_m.get("options") or {},
                    "slot": target_m.get("slot", ""),
                    "logged_days": len(t_vals),
                    "avg": _avg(t_vals),
                    "min": round(min(t_vals), 2) if t_vals else None,
                    "max": round(max(t_vals), 2) if t_vals else None,
                    "has_health_data": t_has_health,
                    "points": t_pts,
                }
                t_shift_val = (
                    t_impact["delta"]
                    if (
                        target_m.get("type") == "scale_1_3"
                        or t_impact["median_delta"] is None
                        or (t_impact["median_delta"] == 0 and t_impact["delta"])
                    )
                    else t_impact["median_delta"]
                )
                trial_evidence = {
                    "start_date": start_iso,
                    "end_date": target_end_date,
                    "target_days": target_days,
                    "phase_change_date": t_phase_date,
                    "done_dates": t_done,
                    "partial_dates": t_partial,
                    "shift_display": _fmt_signed_delta(float(t_shift_val), target_m) if t_shift_val is not None else "",
                    "impact": t_impact,
                    "series": t_series,
                }

                # Last 30d persistence check for graduated habit
                r_done = sorted(d for d in done_dates if recent_30_start <= d <= today_iso)
                r_on_pairs = [
                    ((date.fromisoformat(d) + timedelta(days=target_lag)).isoformat(), v)
                    for d in r_done
                    if (v := _paired_val(d)) is not None
                ]
                r_off_recent = [
                    ((date.fromisoformat(d) + timedelta(days=target_lag)).isoformat(), v)
                    for d in sorted(all_days)
                    if recent_30_start <= d <= today_iso and d not in done_dates and (v := _paired_val(d)) is not None
                ]
                if len(t_pre_pairs) >= 4 and len(r_off_recent) < 4:
                    r_off_pairs = t_pre_pairs
                    r_base_lbl = "Pre-trial baseline"
                elif len(r_off_recent) >= 4:
                    r_off_pairs = r_off_recent
                    r_base_lbl = "Off days (30d)"
                else:
                    r_off_pairs = t_off_pairs
                    r_base_lbl = t_base_lbl

                r_impact = _build_daily_window_impact(
                    target_m=target_m,
                    target_mkey=target_mkey,
                    target_lag=target_lag,
                    target_dir=target_dir,
                    win_on_pairs=r_on_pairs,
                    win_off_pairs=r_off_pairs,
                    win_baseline_label=r_base_lbl,
                    win_phase_date=t_phase_date if start_iso >= recent_30_start else "",
                    trend_pairs=[],
                )
                r_shift_val = (
                    r_impact["delta"]
                    if (
                        target_m.get("type") == "scale_1_3"
                        or r_impact["median_delta"] is None
                        or (r_impact["median_delta"] == 0 and r_impact["delta"])
                    )
                    else r_impact["median_delta"]
                )
                recent_evidence = {
                    "window_days": 30,
                    "start_date": recent_30_start,
                    "end_date": today_iso,
                    "done_days": len(r_done),
                    "shift_display": _fmt_signed_delta(float(r_shift_val), target_m) if r_shift_val is not None else "",
                    "persisted": bool(r_impact["status"] == "positive"),
                    "impact": r_impact,
                }
            else:
                # Session-based graduated habit: Original Trial vs Last 30d sessions
                t_sessions = [
                    s for s in exp_sessions if start_iso <= str(s.get("local_date") or "")[:10] <= target_end_date
                ] or list(exp_sessions)
                r_sessions = [
                    s for s in exp_sessions if recent_30_start <= str(s.get("local_date") or "")[:10] <= today_iso
                ]

                t_s_imp = _build_session_window_impact(
                    base_impact=impact,
                    target_m=target_m,
                    target_dir=target_dir,
                    sess_list=t_sessions,
                    today_count=len(today_sessions),
                )
                r_s_imp = _build_session_window_impact(
                    base_impact=impact,
                    target_m=target_m,
                    target_dir=target_dir,
                    sess_list=r_sessions,
                    today_count=len(today_sessions),
                )
                t_s_val = (
                    t_s_imp["delta"]
                    if (
                        target_m.get("type") == "scale_1_3"
                        or t_s_imp["median_delta"] is None
                        or (t_s_imp["median_delta"] == 0 and t_s_imp["delta"])
                    )
                    else t_s_imp["median_delta"]
                )
                r_s_val = (
                    r_s_imp["delta"]
                    if (
                        target_m.get("type") == "scale_1_3"
                        or r_s_imp["median_delta"] is None
                        or (r_s_imp["median_delta"] == 0 and r_s_imp["delta"])
                    )
                    else r_s_imp["median_delta"]
                )
                trial_evidence = {
                    "start_date": start_iso,
                    "end_date": target_end_date,
                    "target_days": target_days,
                    "phase_change_date": "",
                    "done_dates": sorted({str(s["local_date"])[:10] for s in t_sessions}),
                    "partial_dates": [],
                    "shift_display": _fmt_signed_delta(float(t_s_val), target_m) if t_s_val is not None else "",
                    "impact": t_s_imp,
                    "series": None,
                }
                recent_evidence = {
                    "window_days": 30,
                    "start_date": recent_30_start,
                    "end_date": today_iso,
                    "done_days": len(r_sessions),
                    "shift_display": _fmt_signed_delta(float(r_s_val), target_m) if r_s_val is not None else "",
                    "persisted": bool(r_s_imp["status"] == "positive"),
                    "impact": r_s_imp,
                }

        item = {
            **exp,
            "kind": "lever",
            "cadence": cadence,
            "variable_config": vcfg,
            "variable_summary": variable_summary_text(vcfg),
            "target_metric": target_mkey if (raw_target or exp["status"] != "playbook") else "",
            "target_metric_label": target_m["label"],
            "track_time": track_time,
            "effort": effort_key,
            "goal_label": (GOALS.get(exp["goal"]) or {}).get("short", "Custom"),
            "effort_label": (EFFORTS.get(effort_key) or {}).get("short", "Low"),
            "target_end_date": target_end_date,
            "elapsed_days": elapsed_days,
            "days_remaining": days_remaining,
            "current_streak": current_streak,
            "rolling_consistency_21d": rolling_consistency_21d,
            "consistency_21d_days": n_21,
            "recent_14d_rate": recent_14d_rate,
            "quiet_drift": quiet_drift,
            "cycle_done": cycle_done,
            "cycle_partial": cycle_partial,
            "cycle_logged": cycle_logged,
            "total_done": len(done_dates),
            "session_count": len(exp_sessions),
            "today_sessions": today_sessions,
            "done_dates": sorted(done_dates),
            "partial_dates": sorted(partial_dates),
            "today_status": today_eff["status"] if today_eff else "",
            "today_source": today_eff["source"] if today_eff else "",
            "today_display": today_eff["display"] if today_eff else "",
            "today_time": today_eff.get("logged_time", "") if today_eff else "",
            "today_variable_num": today_eff.get("variable_num") if today_eff else None,
            "today_manual_override": today_manual is not None and str(today_manual.get("status") or "") != "health_note",
            "ready_for_verdict": ready_for_verdict,
            "rotate_ready": is_rotate_ready,
            "waiting_on_experiment_id": waiting_on_id,
            "waiting_on_title": waiting_on_title,
            "queue_ready": is_queue_ready,
            "has_trial_evidence": has_trial_evidence,
            "evidence_badge": evidence_badge,
            "active_retest_id": active_retest_by_parent.get(eid, ""),
            "impact": impact,
            "trial_evidence": trial_evidence,
            "recent_evidence": recent_evidence,
            "recent_dates": [
                {
                    "date": (today - timedelta(days=o)).isoformat(),
                    "status": (effective_by_date.get((today - timedelta(days=o)).isoformat()) or {}).get("status", ""),
                    "source": (effective_by_date.get((today - timedelta(days=o)).isoformat()) or {}).get("source", ""),
                    "display": (effective_by_date.get((today - timedelta(days=o)).isoformat()) or {}).get("display", ""),
                    "note": (effective_by_date.get((today - timedelta(days=o)).isoformat()) or {}).get("note", ""),
                }
                for o in range(6, -1, -1)
            ],
            "recent_checkins": recent_checkins_rows,
            "target_metric_spec": target_m,
            "overlaps": [],
            "overlap_dates": [],
            "confounding_note": "",
        }
        enriched_experiments.append(item)
        if is_rotate_ready:
            rotate_ready.append(item)
        if is_queue_ready:
            queued_ready.append(item)

    # HABITS-1: A-B-A-B Replication comparison when an active/completed Re-test references a graduated parent habit
    enriched_by_id = {str(e["id"]): e for e in enriched_experiments}
    for exp_item in enriched_experiments:
        pid = str(exp_item.get("parent_experiment_id") or "").strip()
        if not pid or pid not in enriched_by_id:
            continue
        parent = enriched_by_id[pid]
        p_te = parent.get("trial_evidence")
        p_imp = (p_te.get("impact") if isinstance(p_te, dict) else None) or parent.get("impact") or {}
        c_imp = exp_item.get("impact") or {}
        p_target_m = parent.get("target_metric_spec") or primary_metric
        c_target_m = exp_item.get("target_metric_spec") or primary_metric

        p_shift = p_imp.get("median_delta") if p_imp.get("median_delta") is not None else p_imp.get("delta")
        c_shift = c_imp.get("median_delta") if c_imp.get("median_delta") is not None else c_imp.get("delta")
        p_nap = p_imp.get("nap_pct")
        c_nap = c_imp.get("nap_pct")
        c_dir = str(c_imp.get("target_direction") or "higher")
        c_favorable = (
            c_shift is not None
            and ((c_shift > 0) if c_dir == "higher" else (c_shift < 0))
            and c_imp.get("status") == "positive"
        )
        p_favorable = (
            p_imp.get("status") == "positive"
            or parent.get("verdict_helped") == "helped"
            or bool(parent.get("evidence_badge"))
        )
        replicated = bool(c_favorable and p_favorable)
        p_shift_txt = _fmt_signed_delta(float(p_shift), p_target_m) if p_shift is not None else ""
        c_shift_txt = _fmt_signed_delta(float(c_shift), c_target_m) if c_shift is not None else ""

        exp_item["impact"]["parent_comparison"] = {
            "parent_id": parent["id"],
            "parent_title": parent["title"],
            "parent_status": parent["status"],
            "parent_evidence_badge": parent.get("evidence_badge") or "",
            "parent_delta": p_imp.get("delta"),
            "parent_median_delta": p_imp.get("median_delta"),
            "parent_shift_display": p_shift_txt,
            "parent_nap_pct": p_nap,
            "parent_on_days": p_imp.get("on_days", 0),
            "current_delta": c_imp.get("delta"),
            "current_median_delta": c_imp.get("median_delta"),
            "current_shift_display": c_shift_txt,
            "current_nap_pct": c_nap,
            "current_on_days": c_imp.get("on_days", 0),
            "replicated": replicated,
        }

    # Smart, Quiet Confounding: ONLY flag conflicts targeting the EXACT SAME outcome metric!
    for exp_a in enriched_experiments:
        if exp_a["status"] in {"playbook", "queued", "archived"}:
            continue
        target_a = str(exp_a.get("target_metric") or "").strip()
        if not target_a:
            continue
        done_a = set(exp_a["done_dates"])
        start_a = str(exp_a.get("start_date") or "")[:10]
        end_a = str(exp_a.get("target_end_date") or today_iso)[:10]
        overlaps_for_a: list[dict[str, Any]] = []
        all_overlap_dates: set[str] = set()

        for exp_b in enriched_experiments:
            if exp_b["id"] == exp_a["id"] or exp_b["status"] in {"playbook", "queued", "archived"}:
                continue
            target_b = str(exp_b.get("target_metric") or "").strip()
            if target_a != target_b:
                continue
            done_b = set(exp_b["done_dates"])
            shared = sorted(done_a & done_b)
            both_active_concurrent = (
                exp_a["status"] == "active"
                and exp_b["status"] == "active"
                and start_a <= str(exp_b.get("target_end_date") or today_iso)[:10]
                and str(exp_b.get("start_date") or "")[:10] <= end_a
            )
            if len(shared) >= 1 or both_active_concurrent:
                all_overlap_dates.update(shared)
                overlaps_for_a.append(
                    {
                        "id": exp_b["id"],
                        "title": exp_b["title"],
                        "status": exp_b["status"],
                        "shared_days": len(shared),
                        "shared_dates": shared,
                        "same_metric": True,
                    }
                )

        overlaps_for_a.sort(key=lambda o: (-o["shared_days"], o["title"]))
        exp_a["overlaps"] = overlaps_for_a
        exp_a["overlap_dates"] = sorted(all_overlap_dates)
        if overlaps_for_a:
            top = overlaps_for_a[0]
            extra_n = len(overlaps_for_a) - 1
            extra_txt = f" (+{extra_n} more)" if extra_n > 0 else ""
            if top["shared_days"] > 0:
                exp_a["confounding_note"] = (
                    f"Overlapped {top['shared_days']}d with \"{top['title']}\"{extra_txt} "
                    f"on {exp_a['target_metric_label']} — results may be confounded."
                )
            else:
                exp_a["confounding_note"] = (
                    f"Running alongside \"{top['title']}\"{extra_txt} on {exp_a['target_metric_label']} "
                    "— consider pausing one to isolate the effect."
                )

    avg_by_metric = {ms["key"]: ms["avg"] for ms in metric_series}
    averages_window = {
        "days": len(logged_win_dates),
        "focus": avg_by_metric.get(slot_to_key.get("focus", "focus")),
        "mood": avg_by_metric.get(slot_to_key.get("mood", "mood")),
        "energy": avg_by_metric.get(slot_to_key.get("energy", "energy")),
        "by_metric": avg_by_metric,
    }

    return {
        "today": today_iso,
        "window_days": window_days,
        "goal_preset": goal_preset,
        "goal_statement": goal_statement,
        "primary_metric": primary_metric["key"],
        "metrics": enabled_metrics,
        "facets": resolved_facets,
        "coverage": {
            "logged_7": logged_7,
            "logged_14": logged_14,
            "logged_window": len(logged_win_dates),
            "pulses_7": pulses_7,
            "total_pulses_window": len(pulses_win),
        },
        "averages_window": averages_window,
        "series": series,
        "metric_series": metric_series,
        "time_of_day": time_of_day,
        "tag_signals_by_metric": tag_signals_by_metric,
        "context_signals": tag_signals_by_metric.get(primary_metric["key"], []),
        "experiments": enriched_experiments,
        "rotate_ready": rotate_ready,
        "queued_ready": queued_ready,
        "health_fields_count": len(dyn_health_fields) or len(HEALTH_BRIDGE_FIELDS),
    }
