"""Preset-aware starter experiment deck and dealing logic."""

from __future__ import annotations

import hashlib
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


def starter_ideas_for_preset(preset_key: str) -> list[dict[str, Any]]:
    p = PRESETS.get(preset_key) or PRESETS["focus"]
    return [
        {**item, "preset": p["key"], "effort": normalize_effort(item.get("effort"))}
        for item in (p.get("starter_ideas") or [])
    ]


def _stable_rank(key: str, salt: str) -> int:
    digest = hashlib.sha256(f"{salt}:{key}".encode()).digest()
    return int.from_bytes(digest[:4], "big")


def deal_experiments(
    *,
    existing_catalog_keys: set[str],
    goal: str = "all",
    effort: str = "all",
    exclude_keys: set[str] | None = None,
    count: int = 3,
    custom_ideas: list[dict[str, Any]] | None = None,
    analytics: dict[str, Any] | None = None,
    preset_key: str = "focus",
    salt: str = "",
) -> dict[str, Any]:
    """Deal personalized AI/custom ideas first, then starter ideas matching the active preset."""
    excluded = set(exclude_keys or set())
    eff_filter = (effort or "all").strip().lower()
    if eff_filter == "micro":
        eff_filter = "low"
    elif eff_filter == "light":
        eff_filter = "medium"

    def _matches(item: dict[str, Any]) -> bool:
        if item["key"] in existing_catalog_keys:
            return False
        if goal and goal != "all" and item.get("goal") != goal:
            return False
        item_eff = normalize_effort(item.get("effort"))
        if eff_filter == "low_medium":
            if item_eff not in {"low", "medium"}:
                return False
        elif eff_filter not in {"", "all"} and item_eff != eff_filter:
            return False
        return True

    user_pool = [
        {
            **idea,
            "effort": normalize_effort(idea.get("effort")),
            "kind": str(idea.get("kind") or "lever"),
            "target_metric": str(idea.get("target_metric") or ""),
            "track_time": bool(idea.get("track_time")),
            "is_custom": True,
            "reason": "Suggested for your goal" if idea.get("source") == "advisor" else "Your saved idea",
        }
        for idea in (custom_ideas or [])
    ]
    starter_pool = [
        {
            **item,
            "is_custom": False,
            "source": "starter",
            "reason": "",
        }
        for item in starter_ideas_for_preset(preset_key)
    ]

    all_matching = [i for i in user_pool if _matches(i)] + [i for i in starter_pool if _matches(i)]
    fresh = [i for i in all_matching if i["key"] not in excluded]
    wrapped = False
    if not fresh and all_matching:
        fresh = all_matching
        wrapped = True

    fresh.sort(
        key=lambda item: (
            0 if item.get("is_custom") else 1,
            _stable_rank(str(item["key"]), salt or preset_key),
        )
    )
    dealt = fresh[: max(1, min(6, count))]
    return {
        "items": dealt,
        "total_matching": len(all_matching),
        "remaining": max(0, len(fresh) - len(dealt)),
        "wrapped": wrapped,
    }
