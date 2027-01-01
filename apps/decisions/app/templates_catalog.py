from __future__ import annotations

from typing import Any

DECISION_TEMPLATES: list[dict[str, Any]] = [
    {
        "key": "quick_choice",
        "name": "Quick Choice",
        "mode": "manual",
        "reversibility": "two_way",
        "tagline": "Fast framework for everyday reversible choices.",
        "good_enough_bar": "Reversible choice — pick the clearest workable option and move on.",
        "options": [],
        "criteria": [
            {"name": "Upside / Fit", "weight": 4, "is_dealbreaker": False, "description": "How well does this actually solve what I want?"},
            {"name": "Low Effort & Ease", "weight": 3, "is_dealbreaker": False, "description": "How easy is this to start and sustain?"},
            {"name": "Peace of Mind", "weight": 3, "is_dealbreaker": False, "description": "How calm and un-regretful does this feel?"},
        ],
    },
    {
        "key": "keep_or_drop",
        "name": "Keep, Shrink, or Drop?",
        "mode": "manual",
        "reversibility": "two_way",
        "tagline": "Decide whether to continue a commitment, shrink it, or let it go.",
        "good_enough_bar": "Protect energy and stop carrying half-committed obligations.",
        "options": [
            {"title": "Keep as-is", "summary": "Continue at the current level of time and effort."},
            {"title": "Shrink or pause 30 days", "summary": "Test a smaller scope or temporary break before deciding permanently."},
            {"title": "Drop cleanly", "summary": "Close the loop and free up the time and attention."},
        ],
        "criteria": [
            {"name": "Return on Energy", "weight": 4, "is_dealbreaker": False, "description": "Does what I get back feel worth the effort?"},
            {"name": "Mental Relief", "weight": 4, "is_dealbreaker": False, "description": "How much calmer and lighter would I feel?"},
            {"name": "Cost to Re-enter", "weight": 2, "is_dealbreaker": False, "description": "Could I pick this back up later if I miss it?"},
        ],
    },
    {
        "key": "next_project",
        "name": "What to Focus On Next",
        "mode": "manual",
        "reversibility": "two_way",
        "tagline": "Pick one concrete priority instead of bouncing between four.",
        "good_enough_bar": "Pick one thing for the next 7–14 days and park the rest cleanly.",
        "options": [],
        "criteria": [
            {"name": "Impact if Finished", "weight": 4, "is_dealbreaker": False, "description": "How meaningfully does finishing this move things forward?"},
            {"name": "Clarity of First Step", "weight": 4, "is_dealbreaker": False, "description": "Can I start in 15 minutes without getting stuck?"},
            {"name": "Personal Pull", "weight": 3, "is_dealbreaker": False, "description": "Do I actually have energy for this right now?"},
        ],
    },
    {
        "key": "big_purchase",
        "name": "Big Purchase",
        "mode": "manual",
        "reversibility": "costly",
        "tagline": "Compare major purchases without drowning in spec sheets.",
        "good_enough_bar": "Meets core needs comfortably within budget with low buyer's remorse.",
        "options": [
            {"title": "Wait / keep current setup", "summary": "Delay buying until the need or options become clearer."},
        ],
        "criteria": [
            {"name": "Everyday Usefulness", "weight": 5, "is_dealbreaker": False, "description": "How often and how noticeably will I feel the upgrade?"},
            {"name": "Total Cost & Budget Fit", "weight": 4, "is_dealbreaker": True, "description": "Comfortable total cost including upkeep and accessories."},
            {"name": "Longevity & Quality", "weight": 3, "is_dealbreaker": False, "description": "Reliability, warranty, and how well it ages over 3–5 years."},
            {"name": "Everyday Simplicity", "weight": 3, "is_dealbreaker": False, "description": "Easy setup, low maintenance, and painless daily use."},
        ],
    },
    {
        "key": "career_move",
        "name": "Career or Role Change",
        "mode": "manual",
        "reversibility": "costly",
        "tagline": "Weigh role changes, offers, or pivots across energy, growth, and life fit.",
        "good_enough_bar": "Improves at least two core dimensions without triggering a dealbreaker.",
        "options": [
            {"title": "Stay in current role (with adjustments)", "summary": "Keep current stability while negotiating or reshaping scope."},
        ],
        "criteria": [
            {"name": "Day-to-Day Energy", "weight": 5, "is_dealbreaker": False, "description": "How will an ordinary Tuesday actually feel?"},
            {"name": "Growth & Trajectory", "weight": 4, "is_dealbreaker": False, "description": "Skills, people, and options this opens 2 years out."},
            {"name": "Compensation & Security", "weight": 4, "is_dealbreaker": True, "description": "Meets financial floor and stability requirements."},
            {"name": "Time & Life Flexibility", "weight": 4, "is_dealbreaker": False, "description": "Schedule autonomy, commute, and room for life outside work."},
        ],
    },
    {
        "key": "where_to_live",
        "name": "Where to Live / Move",
        "mode": "manual",
        "reversibility": "one_way",
        "tagline": "Untangle neighborhood, city, or housing decisions one factor at a time.",
        "good_enough_bar": "Fits daily routine, budget, and community without major lifestyle strain.",
        "options": [
            {"title": "Stay where I am", "summary": "Avoid moving costs and keep current baseline."},
        ],
        "criteria": [
            {"name": "Daily Routine & Space", "weight": 5, "is_dealbreaker": False, "description": "Light, quiet, commute, walkability, and daily livability."},
            {"name": "People & Community", "weight": 4, "is_dealbreaker": False, "description": "Closeness to friends, family, and sense of belonging."},
            {"name": "Housing Affordability", "weight": 4, "is_dealbreaker": True, "description": "Comfortable all-in monthly cost with cushion left over."},
            {"name": "Optionality", "weight": 3, "is_dealbreaker": False, "description": "How easy it is to adapt if life changes in 1–3 years."},
        ],
    },
]

TEMPLATES_BY_KEY: dict[str, dict[str, Any]] = {t["key"]: t for t in DECISION_TEMPLATES}
