"""Preset-aware starter experiment catalog metadata."""

from __future__ import annotations

from typing import Any

from app.presets import PRESETS

GOALS: dict[str, dict[str, str]] = {
    "focus": {"label": "Focus & attention", "short": "Focus"},
    "start": {"label": "Task initiation", "short": "Starting"},
    "sleep": {"label": "Sleep & recovery", "short": "Sleep"},
    "mood": {"label": "Energy & mood", "short": "Energy"},
    "custom": {"label": "Custom", "short": "Custom"},
}

EFFORTS: dict[str, dict[str, str]] = {
    "low": {"label": "Effort: Low", "short": "Low"},
    "medium": {"label": "Effort: Medium", "short": "Medium"},
    "high": {"label": "Effort: High", "short": "High"},
}

LEGACY_EFFORT_MAP = {
    "micro": "low",
    "light": "medium",
    "medium": "medium",
    "low": "low",
    "high": "high",
}


def normalize_effort(raw: str | None) -> str:
    val = str(raw or "low").strip().lower()
    return LEGACY_EFFORT_MAP.get(val, "low")


def _all_starter_ideas() -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for preset_key, preset in PRESETS.items():
        for item in preset.get("starter_ideas") or []:
            key = str(item["key"])
            if key in seen:
                continue
            seen.add(key)
            out.append({**item, "preset": preset_key, "effort": normalize_effort(item.get("effort"))})
    return out


EXPERIMENT_CATALOG: list[dict[str, Any]] = _all_starter_ideas()
CATALOG_BY_KEY: dict[str, dict[str, Any]] = {item["key"]: item for item in EXPERIMENT_CATALOG}
