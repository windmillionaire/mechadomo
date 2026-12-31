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
    "smooth": "Smooth",
    "flat": "Flat",
    "wired": "Wired",
    "anxious": "Anxious",
    "no_appetite": "No appetite",
    "headache": "Headache",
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
    pulses: list[dict[str, Any]],
    existing_tag_slugs: set[str],
    min_count: int = 3,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Surface recurring activities or keywords from notes as 1-tap tag suggestions."""
    act_counts: Counter[str] = Counter()
    act_display: dict[str, str] = {}
    for p in pulses:
        raw_act = str(p.get("activity") or "").strip()
        if raw_act:
            slg = slugify_tag(raw_act)
            if slg and slg not in existing_tag_slugs and len(slg) >= 3:
                act_counts[slg] += 1
                act_display.setdefault(slg, raw_act[:36])

    bigram_counts: Counter[str] = Counter()
    word_counts: Counter[str] = Counter()
    for p in pulses:
        note = str(p.get("note") or "").lower()
        if not note:
            continue
        tokens = [m.strip("'-") for m in _WORD_RE.findall(note)]
        seen_bg: set[str] = set()
        for a, b in zip(tokens, tokens[1:], strict=False):
            if len(a) < 3 or len(b) < 3 or a in _BIGRAM_STOP or b in _BIGRAM_STOP:
                continue
            slg = slugify_tag(f"{a} {b}")
            if slg and slg not in existing_tag_slugs and slg not in seen_bg:
                seen_bg.add(slg)
                bigram_counts[slg] += 1
        seen_in_pulse: set[str] = set()
        for w in tokens:
            if len(w) < 4 or w in _STOP_WORDS:
                continue
            slg = slugify_tag(w)
            if slg and slg not in existing_tag_slugs and slg not in seen_in_pulse:
                seen_in_pulse.add(slg)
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
            norm_o = normalize_metric(ocfg)
            if norm_o:
                metrics.append(norm_o)
                metrics_by_key[norm_o["key"]] = norm_o
        tkey = str(exp.get("target_metric") or "").strip()
        if tkey and tkey not in metrics_by_key and tkey in HEALTH_BRIDGE_METRICS:
            hm = HEALTH_BRIDGE_METRICS[tkey]
            norm_hm = normalize_metric({**hm, "type": "number", "source": "health", "health_field": tkey, "enabled": True})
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
        target_m = (
            (metrics_by_key.get(raw_target) if raw_target else None)
            or (normalize_metric(ocfg) if ocfg else None)
            or primary_metric
        )
        target_mkey = target_m["key"]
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
            if man is not None:
                effective_by_date[d_iso] = {
                    "date": d_iso,
                    "status": str(man.get("status") or "done"),
                    "logged_time": str(man.get("logged_time") or ""),
                    "variable_num": man.get("variable_num"),
                    "note": str(man.get("note") or ""),
                    "source": "manual",
                    "display": "",
                }
            elif vsource == "health" and cadence == "daily":
                h_eval = evaluate_health_variable_day(
                    vcfg,
                    health_days.get(d_iso),
                    is_today=(d_iso == today_iso),
                )
                if h_eval is not None:
                    effective_by_date[d_iso] = {
                        "date": d_iso,
                        "status": str(h_eval["status"]),
                        "logged_time": str(h_eval.get("logged_time") or ""),
                        "variable_num": h_eval.get("variable_num"),
                        "note": "",
                        "source": "health",
                        "display": str(h_eval.get("display") or ""),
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
        on_avg: float | None = None
        off_avg: float | None = None
        delta: float | None = None
        baseline_label = "Pre-trial baseline"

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

            on_vals = [v for d in active_done_dates if (v := _paired_val(d)) is not None]

            pre_start = (start_d - timedelta(days=10)).isoformat()
            pre_end = (start_d - timedelta(days=1)).isoformat()
            pre_vals = [
                v
                for d in sorted(all_days)
                if pre_start <= d <= pre_end and d not in done_dates and (v := _paired_val(d)) is not None
            ]
            skipped_vals = [
                v
                for d in sorted(skipped_dates)
                if (v := _paired_val(d)) is not None
            ]
            all_off_vals = [
                v
                for d in sorted(all_days)
                if d not in done_dates and (v := _paired_val(d)) is not None
            ]

            if len(skipped_vals) >= 4 and vsource == "health" and vtype == "health_rule":
                off_vals = skipped_vals
                baseline_label = "Missed days"
            elif len(pre_vals) >= 4:
                off_vals = pre_vals
                baseline_label = "Pre-trial baseline"
            else:
                off_vals = all_off_vals
                baseline_label = "Other days"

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

        impact = {
            "kind": "lever",
            "cadence": cadence,
            "chart_mode": chart_mode,
            "target_metric": target_mkey,
            "target_metric_label": target_m["label"],
            "target_unit": target_m.get("unit", ""),
            "target_lag_days": target_lag,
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

        recent_checkins_rows = [
            {
                "date": r["date"],
                "status": r["status"],
                "logged_time": r.get("logged_time", ""),
                "variable_num": r.get("variable_num"),
                "source": r.get("source", "manual"),
                "display": r.get("display", ""),
                "note": r.get("note", ""),
                "paired_date": (date.fromisoformat(r["date"][:10]) + timedelta(days=target_lag)).isoformat(),
                "paired_value": _paired_val(r["date"]),
            }
            for r in sorted(effective_by_date.values(), key=lambda row: row["date"], reverse=True)[:18]
        ]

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
            "today_manual_override": today_manual is not None,
            "ready_for_verdict": ready_for_verdict,
            "rotate_ready": is_rotate_ready,
            "waiting_on_experiment_id": waiting_on_id,
            "waiting_on_title": waiting_on_title,
            "queue_ready": is_queue_ready,
            "has_trial_evidence": has_trial_evidence,
            "evidence_badge": evidence_badge,
            "active_retest_id": active_retest_by_parent.get(eid, ""),
            "impact": impact,
            "recent_dates": [
                {
                    "date": (today - timedelta(days=o)).isoformat(),
                    "status": (effective_by_date.get((today - timedelta(days=o)).isoformat()) or {}).get("status", ""),
                    "source": (effective_by_date.get((today - timedelta(days=o)).isoformat()) or {}).get("source", ""),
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
