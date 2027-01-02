"""Goal presets, generalized Variable/Outcome definitions, and Health bridge field catalog."""

from __future__ import annotations

import copy
import re
from typing import Any

_METRIC_KEY_RE = re.compile(r"[^a-z0-9]+")

# Canonical static Health Tracker fields usable as Variables (inputs) and/or Outcomes (targets).
# Dynamic medication/supplement fields (med_<slug>_taken, med_<slug>_time_min) are merged at runtime
# from Health Tracker's /internal/context payload.
HEALTH_BRIDGE_FIELDS: dict[str, dict[str, Any]] = {
    "sleep_hours": {
        "key": "sleep_hours",
        "label": "Sleep",
        "category": "sleep",
        "value_type": "number",
        "unit": "hrs",
        "direction": "higher",
        "lag_days": 1,
        "step": 0.25,
        "min_val": 0.0,
        "max_val": 18.0,
        "noise_floor": 0.35,
        "usable_as": ["variable", "outcome"],
    },
    "sleep_quality": {
        "key": "sleep_quality",
        "label": "Sleep Quality",
        "category": "sleep",
        "value_type": "number",
        "unit": "/5",
        "direction": "higher",
        "lag_days": 1,
        "step": 1.0,
        "min_val": 1.0,
        "max_val": 5.0,
        "noise_floor": 0.35,
        "usable_as": ["variable", "outcome"],
    },
    "awakenings": {
        "key": "awakenings",
        "label": "Awakenings",
        "category": "sleep",
        "value_type": "number",
        "unit": "times",
        "direction": "lower",
        "lag_days": 1,
        "step": 1.0,
        "min_val": 0.0,
        "max_val": 20.0,
        "noise_floor": 0.4,
        "usable_as": ["variable", "outcome"],
    },
    "hrv_ms": {
        "key": "hrv_ms",
        "label": "Overnight HRV",
        "category": "sleep",
        "value_type": "number",
        "unit": "ms",
        "direction": "higher",
        "lag_days": 1,
        "step": 1.0,
        "min_val": 5.0,
        "max_val": 250.0,
        "noise_floor": 4.0,
        "usable_as": ["variable", "outcome"],
    },
    "resting_hr": {
        "key": "resting_hr",
        "label": "Resting HR",
        "category": "sleep",
        "value_type": "number",
        "unit": "bpm",
        "direction": "lower",
        "lag_days": 1,
        "step": 1.0,
        "min_val": 30.0,
        "max_val": 140.0,
        "noise_floor": 2.0,
        "usable_as": ["variable", "outcome"],
    },
    "bedtime_min": {
        "key": "bedtime_min",
        "label": "Bedtime",
        "category": "sleep",
        "value_type": "time_min",
        "unit": "time",
        "direction": "lower",
        "lag_days": 1,
        "step": 15.0,
        "min_val": 1080.0,
        "max_val": 1800.0,
        "noise_floor": 20.0,
        "usable_as": ["variable", "outcome"],
    },
    "wake_time_min": {
        "key": "wake_time_min",
        "label": "Wake Time",
        "category": "sleep",
        "value_type": "time_min",
        "unit": "time",
        "direction": "higher",
        "lag_days": 0,
        "step": 15.0,
        "min_val": 180.0,
        "max_val": 780.0,
        "noise_floor": 20.0,
        "usable_as": ["variable", "outcome"],
    },
    "bp_systolic": {
        "key": "bp_systolic",
        "label": "Systolic BP",
        "category": "vitals",
        "value_type": "number",
        "unit": "mmHg",
        "direction": "lower",
        "lag_days": 1,
        "step": 1.0,
        "min_val": 70.0,
        "max_val": 220.0,
        "noise_floor": 3.0,
        "usable_as": ["variable", "outcome"],
    },
    "bp_diastolic": {
        "key": "bp_diastolic",
        "label": "Diastolic BP",
        "category": "vitals",
        "value_type": "number",
        "unit": "mmHg",
        "direction": "lower",
        "lag_days": 1,
        "step": 1.0,
        "min_val": 40.0,
        "max_val": 140.0,
        "noise_floor": 2.5,
        "usable_as": ["variable", "outcome"],
    },
    "pulse": {
        "key": "pulse",
        "label": "Pulse",
        "category": "vitals",
        "value_type": "number",
        "unit": "bpm",
        "direction": "lower",
        "lag_days": 0,
        "step": 1.0,
        "min_val": 35.0,
        "max_val": 160.0,
        "noise_floor": 3.0,
        "usable_as": ["variable", "outcome"],
    },
    "weight_lb": {
        "key": "weight_lb",
        "label": "Weight",
        "category": "vitals",
        "value_type": "number",
        "unit": "lb",
        "direction": "lower",
        "lag_days": 0,
        "step": 0.2,
        "min_val": 40.0,
        "max_val": 500.0,
        "noise_floor": 0.8,
        "usable_as": ["variable", "outcome"],
    },
    "body_fat_pct": {
        "key": "body_fat_pct",
        "label": "Body Fat",
        "category": "vitals",
        "value_type": "number",
        "unit": "%",
        "direction": "lower",
        "lag_days": 0,
        "step": 0.1,
        "min_val": 3.0,
        "max_val": 65.0,
        "noise_floor": 0.4,
        "usable_as": ["variable", "outcome"],
    },
    "active_min": {
        "key": "active_min",
        "label": "Active Time",
        "category": "activity",
        "value_type": "number",
        "unit": "min",
        "direction": "higher",
        "lag_days": 0,
        "step": 5.0,
        "min_val": 0.0,
        "max_val": 480.0,
        "noise_floor": 10.0,
        "usable_as": ["variable", "outcome"],
    },
    "walk_min": {
        "key": "walk_min",
        "label": "Walking Time",
        "category": "activity",
        "value_type": "number",
        "unit": "min",
        "direction": "higher",
        "lag_days": 0,
        "step": 5.0,
        "min_val": 0.0,
        "max_val": 360.0,
        "noise_floor": 8.0,
        "usable_as": ["variable", "outcome"],
    },
    "kcal_est": {
        "key": "kcal_est",
        "label": "Calories",
        "category": "nutrition",
        "value_type": "number",
        "unit": "kcal",
        "direction": "lower",
        "lag_days": 0,
        "step": 50.0,
        "min_val": 0.0,
        "max_val": 6000.0,
        "noise_floor": 150.0,
        "usable_as": ["variable", "outcome"],
    },
    "protein_g": {
        "key": "protein_g",
        "label": "Protein",
        "category": "nutrition",
        "value_type": "number",
        "unit": "g",
        "direction": "higher",
        "lag_days": 0,
        "step": 5.0,
        "min_val": 0.0,
        "max_val": 350.0,
        "noise_floor": 12.0,
        "usable_as": ["variable", "outcome"],
    },
    "fiber_g": {
        "key": "fiber_g",
        "label": "Fiber",
        "category": "nutrition",
        "value_type": "number",
        "unit": "g",
        "direction": "higher",
        "lag_days": 0,
        "step": 2.0,
        "min_val": 0.0,
        "max_val": 120.0,
        "noise_floor": 4.0,
        "usable_as": ["variable", "outcome"],
    },
    "sodium_mg": {
        "key": "sodium_mg",
        "label": "Sodium",
        "category": "nutrition",
        "value_type": "number",
        "unit": "mg",
        "direction": "lower",
        "lag_days": 0,
        "step": 100.0,
        "min_val": 0.0,
        "max_val": 8000.0,
        "noise_floor": 300.0,
        "usable_as": ["variable", "outcome"],
    },
    "dinner_time_min": {
        "key": "dinner_time_min",
        "label": "Dinner Time",
        "category": "nutrition",
        "value_type": "time_min",
        "unit": "time",
        "direction": "lower",
        "lag_days": 0,
        "step": 15.0,
        "min_val": 960.0,
        "max_val": 1435.0,
        "noise_floor": 20.0,
        "usable_as": ["variable"],
    },
    "last_meal_time_min": {
        "key": "last_meal_time_min",
        "label": "Last Meal Time",
        "category": "nutrition",
        "value_type": "time_min",
        "unit": "time",
        "direction": "lower",
        "lag_days": 0,
        "step": 15.0,
        "min_val": 600.0,
        "max_val": 1435.0,
        "noise_floor": 20.0,
        "usable_as": ["variable"],
    },
    "caffeine_mg": {
        "key": "caffeine_mg",
        "label": "Caffeine",
        "category": "substances",
        "value_type": "number",
        "unit": "mg",
        "direction": "lower",
        "lag_days": 0,
        "step": 25.0,
        "min_val": 0.0,
        "max_val": 1000.0,
        "noise_floor": 40.0,
        "usable_as": ["variable"],
    },
    "last_caffeine_time_min": {
        "key": "last_caffeine_time_min",
        "label": "Last Caffeine Time",
        "category": "substances",
        "value_type": "time_min",
        "unit": "time",
        "direction": "lower",
        "lag_days": 0,
        "step": 15.0,
        "min_val": 240.0,
        "max_val": 1435.0,
        "noise_floor": 30.0,
        "usable_as": ["variable"],
    },
    "std_drinks": {
        "key": "std_drinks",
        "label": "Alcohol Drinks",
        "category": "substances",
        "value_type": "number",
        "unit": "drinks",
        "direction": "lower",
        "lag_days": 0,
        "step": 0.5,
        "min_val": 0.0,
        "max_val": 15.0,
        "noise_floor": 0.5,
        "usable_as": ["variable"],
    },
    "had_alcohol": {
        "key": "had_alcohol",
        "label": "Alcohol",
        "category": "substances",
        "value_type": "boolean",
        "unit": "",
        "direction": "lower",
        "lag_days": 0,
        "step": 1.0,
        "min_val": 0.0,
        "max_val": 1.0,
        "noise_floor": 0.2,
        "usable_as": ["variable"],
    },
    "had_substance": {
        "key": "had_substance",
        "label": "Other Substance",
        "category": "substances",
        "value_type": "boolean",
        "unit": "",
        "direction": "neutral",
        "lag_days": 0,
        "step": 1.0,
        "min_val": 0.0,
        "max_val": 1.0,
        "noise_floor": 0.2,
        "usable_as": ["variable"],
    },
    "symptom_count": {
        "key": "symptom_count",
        "label": "Symptoms",
        "category": "symptoms",
        "value_type": "number",
        "unit": "/day",
        "direction": "lower",
        "lag_days": 0,
        "step": 1.0,
        "min_val": 0.0,
        "max_val": 20.0,
        "noise_floor": 0.4,
        "usable_as": ["variable", "outcome"],
    },
}

# Outcome-usable subset preserved as HEALTH_BRIDGE_METRICS for compatibility
HEALTH_BRIDGE_METRICS: dict[str, dict[str, Any]] = {
    k: v for k, v in HEALTH_BRIDGE_FIELDS.items() if "outcome" in (v.get("usable_as") or [])
}

VALID_VARIABLE_TYPES: frozenset[str] = frozenset(
    {
        "binary",
        "timed",
        "number",
        "session_toggle",
        "health_rule",
        "health_number",
        "health_time",
    }
)
VALID_RULE_OPS: frozenset[str] = frozenset(
    {
        "",
        "lte",
        "lt",
        "gte",
        "gt",
        "eq",
        "bool_true",
        "bool_false",
        "absent_or_lte",
    }
)


def slugify_metric_key(raw: str) -> str:
    txt = _METRIC_KEY_RE.sub("_", str(raw or "").strip().lower()).strip("_")
    return txt[:48]


def parse_hhmm_to_minutes(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        v = int(round(float(raw)))
        return v if 0 <= v <= 1800 else None
    s = str(raw).strip()
    if not s:
        return None
    if ":" in s:
        parts = s.split(":", 1)
        try:
            h = int(parts[0])
            m = int(parts[1][:2])
            if 0 <= h <= 23 and 0 <= m <= 59:
                return h * 60 + m
        except ValueError:
            return None
    try:
        v = int(round(float(s)))
        return v if 0 <= v <= 1800 else None
    except ValueError:
        return None


def format_minutes_12h(mins: float | int | None) -> str:
    if mins is None:
        return "—"
    total = int(round(float(mins))) % (24 * 60)
    h = (total // 60) % 24
    m = total % 60
    ampm = "PM" if h >= 12 else "AM"
    h12 = h % 12 or 12
    return f"{h12}:{m:02d} {ampm}"


def is_health_field_key(key: str) -> bool:
    k = slugify_metric_key(key)
    if not k:
        return False
    if k in HEALTH_BRIDGE_FIELDS:
        return True
    if k.startswith("tracker_") and len(k) > 8:
        return True
    if k.startswith("med_") and (k.endswith("_taken") or k.endswith("_time_min")):
        return True
    return k.startswith("substance_") and (k.endswith("_taken") or k.endswith("_time_min"))


def is_health_outcome_key(key: str) -> bool:
    k = slugify_metric_key(key)
    if not k:
        return False
    if k in HEALTH_BRIDGE_METRICS:
        return True
    return k.startswith("tracker_") and len(k) > 8


def lookup_health_field(
    key: str, dynamic_fields: list[dict[str, Any]] | None = None
) -> dict[str, Any] | None:
    k = slugify_metric_key(key)
    if not k:
        return None
    if dynamic_fields:
        for f in dynamic_fields:
            if isinstance(f, dict) and slugify_metric_key(str(f.get("key") or "")) == k:
                return f
    if k in HEALTH_BRIDGE_FIELDS:
        return HEALTH_BRIDGE_FIELDS[k]
    if k.startswith("tracker_") and len(k) > 8:
        slug = k[8:]
        name = slug.replace("_", " ").title()
        return {
            "key": k,
            "label": name,
            "category": "trackers",
            "value_type": "number",
            "unit": "",
            "direction": "higher",
            "lag_days": 0,
            "step": 1.0,
            "min_val": 0.0,
            "max_val": 100.0,
            "usable_as": ["variable", "outcome"],
        }
    if k.startswith("med_") and k.endswith("_taken"):
        slug = k[4:-6]
        name = slug.replace("_", " ").title()
        return {
            "key": k,
            "label": f"{name} taken",
            "category": "medications",
            "value_type": "boolean",
            "unit": "",
            "direction": "higher",
            "lag_days": 0,
            "step": 1.0,
            "min_val": 0.0,
            "max_val": 1.0,
            "usable_as": ["variable"],
        }
    if k.startswith("med_") and k.endswith("_time_min"):
        slug = k[4:-9]
        name = slug.replace("_", " ").title()
        return {
            "key": k,
            "label": f"{name} time",
            "category": "medications",
            "value_type": "time_min",
            "unit": "time",
            "direction": "lower",
            "lag_days": 0,
            "step": 15.0,
            "min_val": 0.0,
            "max_val": 1435.0,
            "usable_as": ["variable"],
        }
    if k.startswith("substance_") and k.endswith("_taken"):
        slug = k[10:-6]
        name = slug.replace("_", " ").title()
        return {
            "key": k,
            "label": f"{name} used",
            "category": "substances",
            "value_type": "boolean",
            "unit": "",
            "direction": "neutral",
            "lag_days": 0,
            "step": 1.0,
            "min_val": 0.0,
            "max_val": 1.0,
            "usable_as": ["variable"],
        }
    if k.startswith("substance_") and k.endswith("_time_min"):
        slug = k[10:-9]
        name = slug.replace("_", " ").title()
        return {
            "key": k,
            "label": f"{name} time",
            "category": "substances",
            "value_type": "time_min",
            "unit": "time",
            "direction": "lower",
            "lag_days": 0,
            "step": 15.0,
            "min_val": 0.0,
            "max_val": 1435.0,
            "usable_as": ["variable"],
        }
    return None


def normalize_variable_config(
    raw: Any,
    *,
    title: str = "",
    track_time: bool = False,
    cadence: str = "daily",
    dynamic_health_fields: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Normalize a structured Variable (independent input) specification."""
    d = raw if isinstance(raw, dict) else {}
    cad = "session" if str(cadence or "daily").strip().lower() == "session" else "daily"

    health_field = slugify_metric_key(str(d.get("health_field") or ""))
    source = str(d.get("source") or ("health" if health_field else "manual")).strip().lower()
    if source == "health" and is_health_field_key(health_field):
        source = "health"
    else:
        source = "manual"
        health_field = ""

    hf_meta = lookup_health_field(health_field, dynamic_health_fields) if source == "health" else None

    vtype = str(d.get("type") or "").strip().lower()
    if vtype not in VALID_VARIABLE_TYPES:
        if source == "health" and hf_meta:
            raw_op = str(d.get("rule_op") or "").strip().lower()
            if raw_op or hf_meta.get("value_type") == "boolean":
                vtype = "health_rule"
            elif hf_meta.get("value_type") == "time_min":
                vtype = "health_time"
            else:
                vtype = "health_number"
        elif cad == "session":
            vtype = "session_toggle"
        elif track_time:
            vtype = "timed"
        else:
            vtype = "binary"

    # Coerce incompatible source/type combinations safely
    if source == "health" and vtype not in {"health_rule", "health_number", "health_time"}:
        if hf_meta and hf_meta.get("value_type") == "boolean":
            vtype = "health_rule"
        elif hf_meta and hf_meta.get("value_type") == "time_min":
            vtype = "health_time"
        else:
            vtype = "health_number"
    elif source == "manual" and vtype in {"health_rule", "health_number", "health_time"}:
        vtype = "session_toggle" if cad == "session" else ("timed" if track_time else "binary")
    elif source == "manual" and cad == "session" and vtype == "binary":
        vtype = "session_toggle"
    elif source == "manual" and track_time and vtype == "binary":
        vtype = "timed"

    rule_op = str(d.get("rule_op") or "").strip().lower()
    if rule_op not in VALID_RULE_OPS:
        rule_op = ""

    raw_rv = d.get("rule_value")
    rule_value: float | None = None
    if raw_rv is not None and raw_rv != "":
        if isinstance(raw_rv, str) and ":" in raw_rv:
            parsed_m = parse_hhmm_to_minutes(raw_rv)
            rule_value = float(parsed_m) if parsed_m is not None else None
        else:
            try:
                rule_value = float(raw_rv)
            except (TypeError, ValueError):
                rule_value = None

    if vtype == "health_rule" and not rule_op:
        if hf_meta and hf_meta.get("value_type") == "boolean":
            rule_op = "bool_false" if health_field == "had_alcohol" else "bool_true"
        elif hf_meta and hf_meta.get("value_type") == "time_min":
            rule_op = "absent_or_lte" if health_field in {"last_caffeine_time_min", "dinner_time_min"} else "lte"
        else:
            rule_op = "gte"

    default_label = (
        str(d.get("label") or "").strip()
        or (str(hf_meta.get("label") or "") if hf_meta else "")
        or str(title or "").strip()
        or "Variable"
    )[:64]

    unit = str(d.get("unit") or (hf_meta.get("unit") if hf_meta else "") or "").strip()[:16]
    try:
        raw_step = d.get("step")
        if raw_step is None and hf_meta:
            raw_step = hf_meta.get("step")
        step = float(raw_step if raw_step is not None else 1.0)
        step = max(0.05, min(500.0, step))
    except (TypeError, ValueError):
        step = 1.0
    try:
        min_val = float(d["min_val"]) if d.get("min_val") is not None else float(hf_meta.get("min_val", 0.0) if hf_meta else 0.0)
    except (TypeError, ValueError):
        min_val = 0.0
    try:
        max_val = float(d["max_val"]) if d.get("max_val") is not None else float(hf_meta.get("max_val", 1000.0) if hf_meta else 1000.0)
    except (TypeError, ValueError):
        max_val = 1000.0

    return {
        "label": default_label,
        "source": source,
        "type": vtype,
        "health_field": health_field,
        "rule_op": rule_op,
        "rule_value": rule_value,
        "unit": unit,
        "step": step,
        "min_val": min_val,
        "max_val": max_val,
    }


def variable_summary_text(vcfg: dict[str, Any]) -> str:
    """Human-readable short description of the experiment's Variable (independent input)."""
    lbl = str(vcfg.get("label") or "Variable").strip()
    src = str(vcfg.get("source") or "manual")
    vtype = str(vcfg.get("type") or "binary")
    if src == "health":
        op = str(vcfg.get("rule_op") or "")
        rv = vcfg.get("rule_value")
        unit = str(vcfg.get("unit") or "")
        if vtype == "health_rule":
            if op == "bool_true":
                return f"{lbl} (Health)"
            if op == "bool_false":
                return f"No {lbl.lower()} (Health)"
            if rv is not None:
                val_s = format_minutes_12h(rv) if unit == "time" else f"{rv:g}{(' ' + unit) if unit else ''}"
                sym = {"lte": "≤", "absent_or_lte": "≤", "lt": "<", "gte": "≥", "gt": ">", "eq": "="}.get(op, "")
                return f"{lbl} {sym} {val_s} (Health)".strip()
        return f"{lbl} (Health)"
    if vtype == "session_toggle":
        return f"{lbl} (With / Without)"
    if vtype == "timed":
        return f"{lbl} (Timed)"
    if vtype == "number":
        unit = str(vcfg.get("unit") or "").strip()
        return f"{lbl} ({unit})" if unit else lbl
    return lbl


def _scale_metric(
    key: str,
    label: str,
    options: dict[str, str],
    *,
    slot: str = "",
    lag_days: int = 0,
    direction: str = "higher",
    enabled: bool = True,
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "type": "scale_1_3",
        "enabled": enabled,
        "options": {"1": options["1"], "2": options["2"], "3": options["3"]},
        "unit": "",
        "direction": direction,
        "lag_days": 1 if lag_days else 0,
        "source": "manual",
        "health_field": "",
        "step": 1.0,
        "min_val": 1.0,
        "max_val": 3.0,
        "slot": slot,
        "effective_from": "",
    }


def _number_metric(
    key: str,
    label: str,
    *,
    unit: str = "",
    direction: str = "higher",
    lag_days: int = 0,
    source: str = "manual",
    health_field: str = "",
    step: float = 0.5,
    min_val: float = 0.0,
    max_val: float = 100.0,
    enabled: bool = True,
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "type": "number",
        "enabled": enabled,
        "options": {"1": "Low", "2": "Mid", "3": "High"},
        "unit": unit,
        "direction": direction,
        "lag_days": 1 if lag_days else 0,
        "source": "health" if source == "health" and health_field else "manual",
        "health_field": health_field if source == "health" else "",
        "step": step,
        "min_val": min_val,
        "max_val": max_val,
        "slot": "",
        "effective_from": "",
    }


PRESETS: dict[str, dict[str, Any]] = {
    "focus": {
        "key": "focus",
        "name": "Focus & Attention",
        "summary": "Quick 1–3 tap bars for Focus, Mood, and Energy with daily and per-session trials.",
        "default_goal": "Stay focused, reduce friction starting tasks, and notice what keeps my day steady.",
        "metrics": [
            _scale_metric("focus", "Focus", {"1": "Low", "2": "Okay", "3": "High"}, slot="focus", lag_days=0),
            _scale_metric("mood", "Mood", {"1": "Low", "2": "Flat", "3": "Good"}, slot="mood", lag_days=0),
            _scale_metric("energy", "Energy", {"1": "Low", "2": "Steady", "3": "Wired"}, slot="energy", lag_days=0),
        ],
        "starter_tags": [
            ("ate_protein", "Protein"),
            ("caffeine", "Caffeine"),
            ("moved", "Moved"),
            ("got_outside", "Outside"),
            ("good_sleep", "Good sleep"),
            ("skipped_meal", "Skipped meal"),
            ("late_night", "Late night"),
            ("distracted", "Distracted"),
        ],
        "starter_ideas": [
            {
                "key": "morning_daylight_2m",
                "title": "2 minutes of daylight",
                "rule_text": "Step outside or sit by an open window for 2 minutes after waking up.",
                "why_it_helps": "Helps wake your brain up faster and steadies sleep timing.",
                "goal": "focus",
                "effort": "low",
                "kind": "lever",
                "cadence": "daily",
                "target_metric": "focus",
                "track_time": False,
                "target_days": 7,
            },
            {
                "key": "protein_first",
                "title": "Morning protein",
                "rule_text": "Eat some protein before noon (shake, eggs, PB toast, yogurt, or leftovers).",
                "why_it_helps": "Steadies energy and avoids mid-afternoon fog.",
                "goal": "focus",
                "effort": "low",
                "kind": "lever",
                "cadence": "daily",
                "target_metric": "focus",
                "track_time": False,
                "target_days": 7,
            },
            {
                "key": "brown_noise_start",
                "title": "Brown noise while working",
                "rule_text": "Put steady brown noise on headphones or speakers during work blocks and compare Focus with vs. without it.",
                "why_it_helps": "Masks background distractions without lyrics pulling attention away.",
                "goal": "focus",
                "effort": "low",
                "kind": "lever",
                "cadence": "session",
                "target_metric": "focus",
                "track_time": False,
                "target_days": 7,
            },
            {
                "key": "two_minute_start",
                "title": "2-minute start rule",
                "rule_text": "Open the task and commit to just 2 minutes, then rate Focus for that block.",
                "why_it_helps": "Starting is usually the hardest part; once moving, momentum takes over.",
                "goal": "start",
                "effort": "low",
                "kind": "lever",
                "cadence": "session",
                "target_metric": "focus",
                "track_time": False,
                "target_days": 7,
            },
            {
                "key": "phone_other_room_20m",
                "title": "Phone out of reach for 20 min",
                "rule_text": "Put your phone across the room or in another room for a work block and rate Focus.",
                "why_it_helps": "Breaks automatic phone-checking without relying on willpower.",
                "goal": "focus",
                "effort": "low",
                "kind": "lever",
                "cadence": "session",
                "target_metric": "focus",
                "track_time": False,
                "target_days": 7,
            },
            {
                "key": "walk_outside_5m",
                "title": "5–10 minute walk outside",
                "rule_text": "Walk outside for 5–10 minutes (music or podcast is fine, no gear needed).",
                "why_it_helps": "Daylight plus light movement gives a quick reset for focus and mood.",
                "goal": "mood",
                "effort": "medium",
                "kind": "lever",
                "cadence": "daily",
                "target_metric": "mood",
                "track_time": False,
                "target_days": 7,
            },
        ],
    },
    "sleep": {
        "key": "sleep",
        "name": "Better Sleep",
        "summary": "Track sleep hours (manual or synced from Health) with next-morning lag.",
        "default_goal": "Fall asleep faster, stay asleep longer, and wake up feeling rested.",
        "metrics": [
            _number_metric(
                "sleep_hours",
                "Sleep",
                unit="hrs",
                direction="higher",
                lag_days=1,
                source="manual",
                health_field="",
                step=0.25,
                min_val=0.0,
                max_val=16.0,
            ),
            _scale_metric(
                "rested",
                "Morning Rested",
                {"1": "Groggy", "2": "Okay", "3": "Rested"},
                slot="energy",
                lag_days=1,
            ),
        ],
        "starter_tags": [
            ("late_caffeine", "Late caffeine"),
            ("alcohol", "Alcohol"),
            ("late_meal", "Late meal"),
            ("screens_in_bed", "Screens in bed"),
            ("exercised", "Exercised"),
            ("cool_room", "Cool room"),
            ("stressed", "Stressed"),
            ("morning_daylight", "Morning daylight"),
        ],
        "starter_ideas": [
            {
                "key": "sleep_no_caffeine_1pm",
                "title": "No caffeine after 1 PM",
                "rule_text": "Finish all coffee, tea, and energy drinks before 1:00 PM.",
                "why_it_helps": "Caffeine stays in your system for 8–10 hours and fragments deep sleep.",
                "goal": "sleep",
                "effort": "low",
                "kind": "lever",
                "cadence": "daily",
                "target_metric": "sleep_hours",
                "track_time": False,
                "target_days": 10,
            },
            {
                "key": "sleep_morning_daylight_10m",
                "title": "10 min morning daylight",
                "rule_text": "Get outside for 10 minutes within an hour of waking up.",
                "why_it_helps": "Anchors your circadian clock so melatonin rises earlier at night.",
                "goal": "sleep",
                "effort": "low",
                "kind": "lever",
                "cadence": "daily",
                "target_metric": "sleep_hours",
                "track_time": False,
                "target_days": 10,
            },
            {
                "key": "sleep_screens_off_45m",
                "title": "Screens off 45 min before bed",
                "rule_text": "Plug your phone in across the room 45 minutes before lights out.",
                "why_it_helps": "Reduces mental stimulation and light exposure right before sleep.",
                "goal": "sleep",
                "effort": "medium",
                "kind": "lever",
                "cadence": "daily",
                "target_metric": "sleep_hours",
                "track_time": True,
                "target_days": 7,
            },
            {
                "key": "sleep_magnesium_bedtime",
                "title": "Evening magnesium timing",
                "rule_text": "Take magnesium glycinate in the evening and compare timing against next-morning sleep.",
                "why_it_helps": "Tests whether earlier evening timing improves sleep duration and depth.",
                "goal": "sleep",
                "effort": "low",
                "kind": "lever",
                "cadence": "daily",
                "target_metric": "sleep_hours",
                "track_time": True,
                "target_days": 10,
            },
            {
                "key": "sleep_brain_dump",
                "title": "2-minute bedtime brain dump",
                "rule_text": "Jot down tomorrow's top tasks on paper before getting into bed.",
                "why_it_helps": "Offloads racing thoughts so your mind doesn't loop in the dark.",
                "goal": "sleep",
                "effort": "low",
                "kind": "lever",
                "cadence": "daily",
                "target_metric": "sleep_hours",
                "track_time": False,
                "target_days": 7,
            },
        ],
    },
    "energy": {
        "key": "energy",
        "name": "Energy & Mood",
        "summary": "Track daily Energy and Mood with optional sleep context.",
        "default_goal": "Keep energy steady and avoid afternoon slumps.",
        "metrics": [
            _scale_metric("energy", "Energy", {"1": "Low", "2": "Steady", "3": "High"}, slot="energy", lag_days=0),
            _scale_metric("mood", "Mood", {"1": "Low", "2": "Flat", "3": "Good"}, slot="mood", lag_days=0),
            _number_metric(
                "sleep_hours",
                "Sleep",
                unit="hrs",
                direction="higher",
                lag_days=1,
                source="manual",
                health_field="",
                step=0.25,
                min_val=0.0,
                max_val=16.0,
                enabled=False,
            ),
        ],
        "starter_tags": [
            ("good_sleep", "Good sleep"),
            ("exercised", "Exercised"),
            ("got_outside", "Outside"),
            ("ate_protein", "Protein"),
            ("caffeine", "Caffeine"),
            ("stressed", "Stressed"),
            ("social", "Social"),
        ],
        "starter_ideas": [
            {
                "key": "energy_afternoon_walk",
                "title": "10-min post-lunch walk",
                "rule_text": "Take a brief 10-minute walk outside after lunch.",
                "why_it_helps": "Blunts post-lunch sluggishness and lifts afternoon mood.",
                "goal": "mood",
                "effort": "low",
                "kind": "lever",
                "cadence": "daily",
                "target_metric": "energy",
                "track_time": False,
                "target_days": 7,
            },
            {
                "key": "energy_hydration_2pm",
                "title": "2 PM water & protein snack",
                "rule_text": "Drink a full glass of water and have a small snack mid-afternoon.",
                "why_it_helps": "Tests whether the afternoon dip is dehydration or low blood sugar.",
                "goal": "mood",
                "effort": "low",
                "kind": "lever",
                "cadence": "daily",
                "target_metric": "energy",
                "track_time": False,
                "target_days": 7,
            },
            {
                "key": "energy_morning_protein",
                "title": "High-protein breakfast",
                "rule_text": "Aim for 25g+ protein at breakfast.",
                "why_it_helps": "Prevents mid-morning glucose spikes and crashes.",
                "goal": "mood",
                "effort": "low",
                "kind": "lever",
                "cadence": "daily",
                "target_metric": "energy",
                "track_time": False,
                "target_days": 7,
            },
        ],
    },
    "custom": {
        "key": "custom",
        "name": "Custom",
        "summary": "Pick your own Variable, Outcome metric, cadence, and lag.",
        "default_goal": "",
        "metrics": [
            _scale_metric("focus", "How it went", {"1": "Rough", "2": "Okay", "3": "Great"}, slot="focus", lag_days=0),
        ],
        "starter_tags": [
            ("good_sleep", "Good sleep"),
            ("exercised", "Exercised"),
            ("got_outside", "Outside"),
            ("stressed", "Stressed"),
            ("caffeine", "Caffeine"),
        ],
        "starter_ideas": [],
    },
}


def preset_metrics(preset_key: str, *, health_bridge_available: bool = False) -> list[dict[str, Any]]:
    p = PRESETS.get(preset_key) or PRESETS["focus"]
    metrics = copy.deepcopy(p["metrics"])
    if preset_key == "sleep" and health_bridge_available:
        for m in metrics:
            if m["key"] == "sleep_hours":
                m["source"] = "health"
                m["health_field"] = "sleep_hours"
    return metrics


def normalize_metric(
    raw: dict[str, Any],
    *,
    index: int = 0,
    dynamic_health_fields: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    label = str(raw.get("label") or "").strip()[:32]
    raw_key = str(raw.get("key") or "").strip()
    key = slugify_metric_key(raw_key or label)
    if not key:
        return None
    if not label:
        label = key.replace("_", " ").title()[:32]

    mtype = str(raw.get("type") or "scale_1_3").strip().lower()
    if mtype not in {"scale_1_3", "number"}:
        mtype = "scale_1_3"

    direction = str(raw.get("direction") or "higher").strip().lower()
    if direction not in {"higher", "lower"}:
        direction = "higher"

    try:
        lag_days = 1 if int(raw.get("lag_days") or 0) >= 1 else 0
    except (TypeError, ValueError):
        lag_days = 0

    enabled = bool(raw.get("enabled", True))
    health_field = slugify_metric_key(str(raw.get("health_field") or ""))
    if not is_health_outcome_key(health_field):
        health_field = ""
    source = str(raw.get("source") or "manual").strip().lower()
    if source == "health" and health_field and mtype == "number":
        source = "health"
    else:
        source = "manual"
        health_field = ""

    raw_opts_in = raw.get("options")
    raw_opts: dict[str, Any] = raw_opts_in if isinstance(raw_opts_in, dict) else {}
    dflt_opts = {"1": "Low", "2": "Okay", "3": "High"}
    opts = {
        k: (str(raw_opts.get(k) or "").strip()[:20] or dflt_opts[k])
        for k in ("1", "2", "3")
    }

    unit = str(raw.get("unit") or "").strip()[:12] if mtype == "number" else ""
    hm = lookup_health_field(health_field, dynamic_health_fields) if health_field else None
    if mtype == "number" and hm and not unit:
        unit = str(hm.get("unit") or "")

    try:
        raw_step = raw.get("step")
        hm_step = hm.get("step") if hm else None
        if raw_step not in (None, ""):
            step = float(raw_step)
        elif hm_step is not None:
            step = float(hm_step)
        else:
            step = 0.5 if unit == "hrs" else 1.0
        step = max(0.05, min(500.0, step))
    except (TypeError, ValueError):
        step = 0.5
    try:
        min_val = (
            float(raw["min_val"])
            if raw.get("min_val") is not None
            else float(hm.get("min_val", 0.0) if hm else 0.0)
        )
    except (TypeError, ValueError):
        min_val = 0.0
    try:
        max_val = (
            float(raw["max_val"])
            if raw.get("max_val") is not None
            else float(hm.get("max_val", 100.0) if hm else 100.0)
        )
    except (TypeError, ValueError):
        max_val = 100.0
    if max_val <= min_val:
        max_val = min_val + 10.0

    slot = str(raw.get("slot") or "").strip().lower()
    if mtype != "scale_1_3" or slot not in {"focus", "mood", "energy"}:
        slot = key if (mtype == "scale_1_3" and key in {"focus", "mood", "energy"}) else ""

    return {
        "key": key,
        "label": label,
        "type": mtype,
        "enabled": enabled,
        "options": opts,
        "unit": unit,
        "direction": direction,
        "lag_days": lag_days,
        "source": source,
        "health_field": health_field,
        "step": step,
        "min_val": min_val,
        "max_val": max_val,
        "slot": slot,
        "effective_from": str(raw.get("effective_from") or "")[:40],
    }


def normalize_metrics_config(
    raw_metrics: Any,
    *,
    fallback_facet_config: dict[str, Any] | None = None,
    preset_key: str = "focus",
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    used_slots: set[str] = set()

    if isinstance(raw_metrics, list) and raw_metrics:
        for idx, item in enumerate(raw_metrics[:12]):
            norm = normalize_metric(item, index=idx)
            if not norm or norm["key"] in seen_keys:
                continue
            if norm["slot"] and norm["slot"] in used_slots:
                norm["slot"] = ""
            if norm["slot"]:
                used_slots.add(norm["slot"])
            seen_keys.add(norm["key"])
            out.append(norm)

    if out:
        if not any(m["enabled"] for m in out):
            out[0]["enabled"] = True
        return out

    # Seamless bridge from existing Focus Lab facet_config_json
    if isinstance(fallback_facet_config, dict) and isinstance(fallback_facet_config.get("facets"), dict):
        facets = fallback_facet_config["facets"]
        for slot in ("focus", "mood", "energy"):
            sp = facets.get(slot)
            if not isinstance(sp, dict):
                continue
            m = _scale_metric(
                slot,
                str(sp.get("label") or slot.capitalize())[:24],
                sp.get("options") if isinstance(sp.get("options"), dict) else {"1": "Low", "2": "Okay", "3": "High"},
                slot=slot,
                lag_days=0,
                enabled=bool(sp.get("enabled", True)),
            )
            m["effective_from"] = str(sp.get("effective_from") or "")[:40]
            out.append(m)
        if out:
            if not any(m["enabled"] for m in out):
                out[0]["enabled"] = True
            return out

    return preset_metrics(preset_key)


def metrics_to_legacy_facet_config(metrics: list[dict[str, Any]]) -> dict[str, Any]:
    """Derive a compatible 3-slot facet_config dict for existing UI/test helpers."""
    by_slot = {m["slot"]: m for m in metrics if m.get("type") == "scale_1_3" and m.get("slot") in {"focus", "mood", "energy"}}
    defaults = {
        "focus": ("Focus", {"1": "Low", "2": "Okay", "3": "High"}),
        "mood": ("Mood", {"1": "Low", "2": "Flat", "3": "Good"}),
        "energy": ("Energy", {"1": "Low", "2": "Steady", "3": "Wired"}),
    }
    facets: dict[str, Any] = {}
    for slot, (d_lbl, d_opts) in defaults.items():
        m = by_slot.get(slot)
        if m:
            facets[slot] = {
                "label": m["label"],
                "options": dict(m["options"]),
                "enabled": bool(m["enabled"]),
                "effective_from": m.get("effective_from", ""),
            }
        else:
            facets[slot] = {
                "label": d_lbl,
                "options": dict(d_opts),
                "enabled": False,
                "effective_from": "",
            }
    return {"facets": facets, "show_meds": False, "history": []}


def presets_public_summary(*, health_bridge_available: bool = False) -> list[dict[str, Any]]:
    return [
        {
            "key": p["key"],
            "name": p["name"],
            "summary": p["summary"],
            "default_goal": p["default_goal"],
            "metrics": preset_metrics(p["key"], health_bridge_available=health_bridge_available),
        }
        for p in PRESETS.values()
    ]
