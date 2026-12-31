"""Generalized, lag-aware, honest-signal analytics engine for Habits."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.catalog import EFFORTS, GOALS, normalize_effort
from app.db import FACET_SLOTS, default_facet_config, slugify_tag
from app.presets import HEALTH_BRIDGE_METRICS, normalize_metrics_config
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
    return f"{sign}{delta:.1f}{sep}{unit}"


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


def _minutes_to_12h(total_mins: int) -> str:
    h = (total_mins // 60) % 24
    m = total_mins % 60
    ampm = "PM" if h >= 12 else "AM"
    h12 = h % 12 or 12
    return f"{h12}:{m:02d} {ampm}"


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
    # Ignored legacy kwargs preserved for backward call compatibility
    medications: list[dict[str, Any]] | None = None,
    medication_changes: list[dict[str, Any]] | None = None,
    filter_med_id: str = "",
) -> dict[str, Any]:
    today = date.fromisoformat(today_str[:10])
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

    # Index pulses, daily_logs, and metric_values by day
    pulses_by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in pulses:
        pulses_by_day[str(p["local_date"])[:10]].append(p)

    daily_by_day: dict[str, dict[str, Any]] = {
        str(d["local_date"])[:10]: d for d in daily_logs
    }

    # metric_values: manual takes priority over health on same (day, key)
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

    all_days = (
        set(pulses_by_day.keys())
        | set(daily_by_day.keys())
        | {d for d, _k in mv_manual.keys()}
        | {d for d, _k in mv_health.keys()}
    )

    # Effective per-day values for every metric + context tags
    day_metric_val: dict[str, dict[str, float]] = defaultdict(dict)
    day_metric_src: dict[str, dict[str, str]] = defaultdict(dict)
    day_tags: dict[str, set[str]] = defaultdict(set)
    day_has_signal: set[str] = set()

    for day in sorted(all_days):
        dl = daily_by_day.get(day) or {}
        ps = pulses_by_day.get(day) or []

        # Collect context tags from daily check-in and pulses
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

    # Window date list
    window_dates = [(today - timedelta(days=o)).isoformat() for o in range(window_days - 1, -1, -1)]

    # Build per-metric time series with 7-day rolling average for all enabled or referenced metrics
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

        # Prime rolling window with up to 6 days prior to window start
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

    # Legacy-compatible daily series for 1-3 tap bars chart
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

    # Within-day time-of-day breakdown (shown when intraday scale pulses exist)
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
                # Only count days where the user logged at least a note/tag/pulse or metric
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

    # Experiment & Habit evaluation (honest tactic feedback vs lag-aware lever outcomes)
    checkins_by_exp: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in checkins:
        checkins_by_exp[str(c["experiment_id"])].append(c)

    enriched_experiments: list[dict[str, Any]] = []
    rotate_ready: list[dict[str, Any]] = []

    for exp in experiments:
        eid = exp["id"]
        effort_key = normalize_effort(exp.get("lift"))
        kind = str(exp.get("kind") or "lever").strip().lower()
        if kind not in {"tactic", "lever"}:
            kind = "lever"
        track_time = bool(exp.get("track_time"))

        raw_target = str(exp.get("target_metric") or "").strip()
        target_m = metrics_by_key.get(raw_target) or primary_metric
        target_mkey = target_m["key"]
        target_lag = int(target_m.get("lag_days") or 0)
        target_dir = str(target_m.get("direction") or "higher")

        c_list = checkins_by_exp.get(eid) or []
        done_dates = {c["local_date"] for c in c_list if c["status"] in {"done", "partial"}}
        partial_dates = {c["local_date"] for c in c_list if c["status"] == "partial"}
        skipped_dates = {c["local_date"] for c in c_list if c["status"] == "skipped"}

        start_d = date.fromisoformat(exp["start_date"][:10])
        start_iso = start_d.isoformat()
        elapsed_days = max(1, (today - start_d).days + 1)
        target_days = int(exp.get("target_days") or 7)
        target_end_date = (start_d + timedelta(days=max(1, target_days) - 1)).isoformat()
        days_remaining = max(0, target_days - elapsed_days)
        cycle_done = sum(1 for d in done_dates if d >= start_iso)
        cycle_partial = sum(1 for d in partial_dates if d >= start_iso)
        cycle_logged = sum(1 for d in (done_dates | skipped_dates) if d >= start_iso)

        # Consecutive streak
        current_streak = 0
        today_iso = today.isoformat()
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

        # Tactic helpfulness tally
        helped_cnt = sum(1 for c in c_list if c.get("helpful") == "helped")
        meh_cnt = sum(1 for c in c_list if c.get("helpful") == "meh")
        not_really_cnt = sum(1 for c in c_list if c.get("helpful") == "not_really")
        rated_cnt = helped_cnt + meh_cnt + not_really_cnt

        # Outcome pairing for levers (lag-aware against target_metric!)
        if int(exp.get("rotated_count") or 0) > 0:
            active_done_dates = sorted(d for d in done_dates if d >= start_iso)
        else:
            active_done_dates = sorted(done_dates)

        def _paired_val(src_day: str, mkey: str = target_mkey, lag: int = target_lag) -> float | None:
            tgt = (date.fromisoformat(src_day) + timedelta(days=lag)).isoformat()
            return day_metric_val.get(tgt, {}).get(mkey)

        on_vals = [v for d in active_done_dates if (v := _paired_val(d)) is not None]

        pre_start = (start_d - timedelta(days=10)).isoformat()
        pre_end = (start_d - timedelta(days=1)).isoformat()
        pre_vals = [
            v
            for d in sorted(all_days)
            if pre_start <= d <= pre_end and d not in done_dates and (v := _paired_val(d)) is not None
        ]
        all_off_vals = [
            v
            for d in sorted(all_days)
            if d not in done_dates and (v := _paired_val(d)) is not None
        ]

        use_pre = len(pre_vals) >= 4
        off_vals = pre_vals if use_pre else all_off_vals
        baseline_label = "Pre-trial baseline" if use_pre else "Other days"

        on_avg = _avg(on_vals)
        off_avg = _avg(off_vals)
        delta = round(on_avg - off_avg, 2) if (on_avg is not None and off_avg is not None) else None

        # Honest signal synthesis
        if kind == "tactic":
            if len(done_dates) == 0:
                sig_status = "gathering"
                sig_label = "Not tried yet"
                sig_detail = "Tap Helped, Meh, or Didn't when you use it."
            elif rated_cnt >= 2:
                ratio = helped_cnt / rated_cnt
                if ratio >= 0.6:
                    sig_status = "positive"
                elif ratio >= 0.35:
                    sig_status = "flat"
                else:
                    sig_status = "negative"
                sig_label = f"Helped {helped_cnt} of {rated_cnt} times"
                parts = []
                if meh_cnt:
                    parts.append(f"{meh_cnt} meh")
                if not_really_cnt:
                    parts.append(f"{not_really_cnt} didn't")
                sig_detail = f"Used {len(done_dates)}×" + (f" ({', '.join(parts)})" if parts else "")
            else:
                sig_status = "gathering"
                sig_label = f"Used {len(done_dates)}×" + (f" · Helped {helped_cnt}/{rated_cnt}" if rated_cnt else "")
                sig_detail = "Rate a few uses to see if it's worth keeping."
        else:
            if len(on_vals) < 4 or len(off_vals) < 4 or delta is None or on_avg is None or off_avg is None:
                sig_status = "gathering"
                sig_label = f"Gathering data ({len(on_vals)}/4 days)"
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

        # Optional timing comparison for track_time levers (e.g., meds, supplements, bedtime)
        timing_insight: dict[str, Any] | None = None
        if track_time:
            timed_pairs: list[tuple[int, float]] = []
            for c in c_list:
                if c["status"] not in {"done", "partial"}:
                    continue
                mins = _hhmm_to_minutes(str(c.get("logged_time") or ""))
                val = _paired_val(c["local_date"])
                if mins is not None and val is not None:
                    timed_pairs.append((mins, val))
            if len(timed_pairs) >= 4:
                timed_pairs.sort(key=lambda x: x[0])
                mid = len(timed_pairs) // 2
                early = timed_pairs[:mid]
                late = timed_pairs[mid:]
                if early and late and early[-1][0] < late[0][0]:
                    cutoff_m = (early[-1][0] + late[0][0]) // 2
                    e_avg = _avg([x[1] for x in early])
                    l_avg = _avg([x[1] for x in late])
                    if e_avg is not None and l_avg is not None:
                        timing_insight = {
                            "cutoff_label": _minutes_to_12h(cutoff_m),
                            "early_n": len(early),
                            "late_n": len(late),
                            "early_avg": e_avg,
                            "late_avg": l_avg,
                            "summary": (
                                f"Before {_minutes_to_12h(cutoff_m)}: {_fmt_num(e_avg, target_m)} ({len(early)}d) "
                                f"vs after: {_fmt_num(l_avg, target_m)} ({len(late)}d)"
                            ),
                        }

        impact = {
            "kind": kind,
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
            "helpful_counts": {
                "helped": helped_cnt,
                "meh": meh_cnt,
                "not_really": not_really_cnt,
                "total_rated": rated_cnt,
            },
            "timing_insight": timing_insight,
        }

        today_checkin = next((c for c in c_list if c["local_date"] == today_iso), None)
        ready_for_verdict = (
            exp["status"] == "active"
            and elapsed_days >= target_days
        )
        is_rotate_ready = (
            exp["status"] == "shelved"
            and bool(exp.get("rotate_after_date"))
            and str(exp["rotate_after_date"])[:10] <= today_iso
        )

        item = {
            **exp,
            "kind": kind,
            "target_metric": target_mkey,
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
            "done_dates": sorted(done_dates),
            "partial_dates": sorted(partial_dates),
            "today_status": today_checkin["status"] if today_checkin else "",
            "today_helpful": today_checkin.get("helpful", "") if today_checkin else "",
            "today_time": today_checkin.get("logged_time", "") if today_checkin else "",
            "ready_for_verdict": ready_for_verdict,
            "rotate_ready": is_rotate_ready,
            "impact": impact,
            "recent_dates": [
                {
                    "date": (today - timedelta(days=o)).isoformat(),
                    "status": next(
                        (
                            c["status"]
                            for c in c_list
                            if c["local_date"] == (today - timedelta(days=o)).isoformat()
                        ),
                        "",
                    ),
                }
                for o in range(6, -1, -1)
            ],
            "recent_checkins": [
                {
                    "date": c["local_date"],
                    "status": c["status"],
                    "helpful": c.get("helpful", ""),
                    "logged_time": c.get("logged_time", ""),
                    "paired_date": (
                        date.fromisoformat(c["local_date"][:10]) + timedelta(days=target_lag)
                    ).isoformat(),
                    "paired_value": _paired_val(c["local_date"]),
                }
                for c in sorted(c_list, key=lambda row: row["local_date"], reverse=True)[:14]
            ],
            "target_metric_spec": target_m,
            "overlaps": [],
            "overlap_dates": [],
            "confounding_note": "",
        }
        enriched_experiments.append(item)
        if is_rotate_ready:
            rotate_ready.append(item)

    # Detect concurrent / overlapping experiments for honest confounding annotations
    for exp_a in enriched_experiments:
        if exp_a["status"] == "playbook":
            continue
        done_a = set(exp_a["done_dates"])
        start_a = str(exp_a.get("start_date") or "")[:10]
        end_a = str(exp_a.get("target_end_date") or today_str[:10])[:10]
        overlaps_for_a: list[dict[str, Any]] = []
        all_overlap_dates: set[str] = set()

        for exp_b in enriched_experiments:
            if exp_b["id"] == exp_a["id"] or exp_b["status"] == "playbook":
                continue
            done_b = set(exp_b["done_dates"])
            shared = sorted(done_a & done_b)
            same_metric = (
                exp_a["kind"] == "lever"
                and exp_b["kind"] == "lever"
                and bool(exp_a["target_metric"])
                and exp_a["target_metric"] == exp_b["target_metric"]
            )
            # Also count concurrently active trials even on day 1 before check-ins accumulate
            both_active_concurrent = (
                exp_a["status"] == "active"
                and exp_b["status"] == "active"
                and start_a <= str(exp_b.get("target_end_date") or today_str[:10])[:10]
                and str(exp_b.get("start_date") or "")[:10] <= end_a
            )
            if len(shared) >= 2 or (same_metric and (len(shared) >= 1 or both_active_concurrent)):
                all_overlap_dates.update(shared)
                overlaps_for_a.append(
                    {
                        "id": exp_b["id"],
                        "title": exp_b["title"],
                        "status": exp_b["status"],
                        "shared_days": len(shared),
                        "shared_dates": shared,
                        "same_metric": same_metric,
                    }
                )

        overlaps_for_a.sort(key=lambda o: (not o["same_metric"], -o["shared_days"], o["title"]))
        exp_a["overlaps"] = overlaps_for_a
        exp_a["overlap_dates"] = sorted(all_overlap_dates)
        if overlaps_for_a:
            top = overlaps_for_a[0]
            extra_n = len(overlaps_for_a) - 1
            extra_txt = f" (+{extra_n} more)" if extra_n > 0 else ""
            if top["same_metric"]:
                if top["shared_days"] > 0:
                    exp_a["confounding_note"] = (
                        f"Overlapped {top['shared_days']}d with \"{top['title']}\"{extra_txt} "
                        f"on {exp_a['target_metric_label']} — hard to separate effects."
                    )
                else:
                    exp_a["confounding_note"] = (
                        f"Running alongside \"{top['title']}\"{extra_txt} on {exp_a['target_metric_label']} "
                        "— results may be confounded."
                    )
            else:
                exp_a["confounding_note"] = (
                    f"Overlapped {top['shared_days']}d with \"{top['title']}\"{extra_txt} — "
                    "keep concurrent changes in mind."
                )

    # Window averages for primary & legacy slots
    avg_by_metric = {ms["key"]: ms["avg"] for ms in metric_series}
    averages_window = {
        "days": len(logged_win_dates),
        "focus": avg_by_metric.get(slot_to_key.get("focus", "focus")),
        "mood": avg_by_metric.get(slot_to_key.get("mood", "mood")),
        "energy": avg_by_metric.get(slot_to_key.get("energy", "energy")),
        "by_metric": avg_by_metric,
    }

    return {
        "today": today_str[:10],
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
    }
