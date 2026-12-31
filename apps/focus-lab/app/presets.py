"""Goal presets, generalized metric definitions, and Health bridge metric catalog."""

from __future__ import annotations

import copy
import re
from typing import Any

_METRIC_KEY_RE = re.compile(r"[^a-z0-9]+")

HEALTH_BRIDGE_METRICS: dict[str, dict[str, Any]] = {
    "sleep_hours": {
        "key": "sleep_hours",
        "label": "Sleep",
        "unit": "hrs",
        "direction": "higher",
        "lag_days": 1,
        "step": 0.25,
        "min_val": 0.0,
        "max_val": 18.0,
        "noise_floor": 0.35,
    },
    "sleep_quality": {
        "key": "sleep_quality",
        "label": "Sleep Quality",
        "unit": "/5",
        "direction": "higher",
        "lag_days": 1,
        "step": 1.0,
        "min_val": 1.0,
        "max_val": 5.0,
        "noise_floor": 0.35,
    },
    "awakenings": {
        "key": "awakenings",
        "label": "Awakenings",
        "unit": "times",
        "direction": "lower",
        "lag_days": 1,
        "step": 1.0,
        "min_val": 0.0,
        "max_val": 20.0,
        "noise_floor": 0.4,
    },
    "hrv_ms": {
        "key": "hrv_ms",
        "label": "Overnight HRV",
        "unit": "ms",
        "direction": "higher",
        "lag_days": 1,
        "step": 1.0,
        "min_val": 5.0,
        "max_val": 250.0,
        "noise_floor": 4.0,
    },
    "resting_hr": {
        "key": "resting_hr",
        "label": "Resting HR",
        "unit": "bpm",
        "direction": "lower",
        "lag_days": 1,
        "step": 1.0,
        "min_val": 30.0,
        "max_val": 140.0,
        "noise_floor": 2.0,
    },
    "bp_systolic": {
        "key": "bp_systolic",
        "label": "Systolic BP",
        "unit": "mmHg",
        "direction": "lower",
        "lag_days": 1,
        "step": 1.0,
        "min_val": 70.0,
        "max_val": 220.0,
        "noise_floor": 3.0,
    },
    "bp_diastolic": {
        "key": "bp_diastolic",
        "label": "Diastolic BP",
        "unit": "mmHg",
        "direction": "lower",
        "lag_days": 1,
        "step": 1.0,
        "min_val": 40.0,
        "max_val": 140.0,
        "noise_floor": 2.5,
    },
    "weight_lb": {
        "key": "weight_lb",
        "label": "Weight",
        "unit": "lb",
        "direction": "lower",
        "lag_days": 0,
        "step": 0.2,
        "min_val": 40.0,
        "max_val": 500.0,
        "noise_floor": 0.8,
    },
    "active_min": {
        "key": "active_min",
        "label": "Active Time",
        "unit": "min",
        "direction": "higher",
        "lag_days": 0,
        "step": 5.0,
        "min_val": 0.0,
        "max_val": 480.0,
        "noise_floor": 10.0,
    },
    "energy": {
        "key": "health_energy",
        "label": "Daily Energy",
        "unit": "/5",
        "direction": "higher",
        "lag_days": 0,
        "step": 1.0,
        "min_val": 1.0,
        "max_val": 5.0,
        "noise_floor": 0.35,
    },
}


def slugify_metric_key(raw: str) -> str:
    txt = _METRIC_KEY_RE.sub("_", str(raw or "").strip().lower()).strip("_")
    return txt[:32]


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
        "summary": "Quick 1–3 tap bars for Focus, Mood, and Energy with tactics and daily levers.",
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
                "target_metric": "focus",
                "track_time": False,
                "target_days": 7,
            },
            {
                "key": "brown_noise_start",
                "title": "Brown noise while working",
                "rule_text": "Put steady brown noise on headphones or speakers when sitting down to work.",
                "why_it_helps": "Masks background distractions without lyrics pulling attention away.",
                "goal": "focus",
                "effort": "low",
                "kind": "tactic",
                "target_metric": "focus",
                "track_time": False,
                "target_days": 7,
            },
            {
                "key": "two_minute_start",
                "title": "2-minute start rule",
                "rule_text": "Open the task and do just 2 minutes — you can stop after if you want.",
                "why_it_helps": "Starting is usually the hardest part; once moving, momentum takes over.",
                "goal": "start",
                "effort": "low",
                "kind": "tactic",
                "target_metric": "focus",
                "track_time": False,
                "target_days": 7,
            },
            {
                "key": "phone_other_room_20m",
                "title": "Phone out of reach for 20 min",
                "rule_text": "Put your phone across the room or in another room for one 20-minute block.",
                "why_it_helps": "Breaks automatic phone-checking without relying on willpower.",
                "goal": "focus",
                "effort": "low",
                "kind": "tactic",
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
                "target_metric": "sleep_hours",
                "track_time": True,
                "target_days": 7,
            },
            {
                "key": "sleep_magnesium_bedtime",
                "title": "Bedtime supplement / wind-down",
                "rule_text": "Take your evening sleep supplement or herbal tea at a consistent time.",
                "why_it_helps": "Tracks whether consistent timing helps you fall asleep faster.",
                "goal": "sleep",
                "effort": "low",
                "kind": "lever",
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
                "kind": "tactic",
                "target_metric": "sleep_hours",
                "track_time": False,
                "target_days": 7,
            },
            {
                "key": "sleep_breathing_reset",
                "title": "Slow exhale reset on night wakes",
                "rule_text": "If you wake up at night, do 6 slow 4-in / 8-out breaths without checking the clock.",
                "why_it_helps": "Downshifts heart rate and avoids clock-watching anxiety.",
                "goal": "sleep",
                "effort": "low",
                "kind": "tactic",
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
                "target_metric": "energy",
                "track_time": False,
                "target_days": 7,
            },
            {
                "key": "energy_non_phone_break",
                "title": "Non-phone break reset",
                "rule_text": "Step away from screens for 5 minutes when feeling drained instead of scrolling.",
                "why_it_helps": "Gives your attention a genuine break instead of passive fatigue.",
                "goal": "mood",
                "effort": "low",
                "kind": "tactic",
                "target_metric": "energy",
                "track_time": False,
                "target_days": 7,
            },
        ],
    },
    "custom": {
        "key": "custom",
        "name": "Custom",
        "summary": "Pick your own outcome metrics, lag, and AI-suggested experiments.",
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


def normalize_metric(raw: dict[str, Any], *, index: int = 0) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    label = str(raw.get("label") or "").strip()[:24]
    raw_key = str(raw.get("key") or "").strip()
    key = slugify_metric_key(raw_key or label)
    if not key:
        return None
    if not label:
        label = key.replace("_", " ").title()[:24]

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
    health_field = str(raw.get("health_field") or "").strip().lower()
    if health_field not in HEALTH_BRIDGE_METRICS:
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
    hm = HEALTH_BRIDGE_METRICS.get(health_field) if health_field else None
    if mtype == "number" and hm and not unit:
        unit = str(hm["unit"])

    try:
        step = float(raw.get("step") or (hm["step"] if hm else (0.5 if unit == "hrs" else 1.0)))
        step = max(0.05, min(100.0, step))
    except (TypeError, ValueError):
        step = 0.5
    try:
        min_val = float(raw["min_val"]) if raw.get("min_val") is not None else float(hm["min_val"] if hm else 0.0)
    except (TypeError, ValueError):
        min_val = 0.0
    try:
        max_val = float(raw["max_val"]) if raw.get("max_val") is not None else float(hm["max_val"] if hm else 100.0)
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
        for idx, item in enumerate(raw_metrics[:6]):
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
