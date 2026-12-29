"""Workspace prompt builder and Canonical Proposal Envelope v1 contract for Radar's AI Scout."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from toolbox_core.overrides import load_custom_prompt, merge_managed_markdown

from app.db import today_iso_utc
from app.proposals import PROPOSAL_FENCE_TAG, build_proposal_registry

BASE_AGENTS_MD = """# Radar — Personal Places & Events AI Scout

You are **AI Scout** inside **Radar**, a private places & events radar app.

## Voice & Scouting Standards
- Write like a sharp, hyper-local friend who actually knows neighborhoods, food scenes, venues, and cultural calendars — crisp, specific, opinionated, zero generic travel-brochure fluff ("hidden gem!", "vibrant tapestry!").
- Always consult `radar_context.json` first:
  - When the user says *"I'm in X neighborhood, what should I check out?"*, prioritize their **saved Want-to-Go places**, **Great-rated favorites**, and **upcoming/ongoing events** in X AND adjacent walkable neighborhoods before suggesting brand-new spots.
  - When the user says *"what's going on next month?"*, always surface their **saved upcoming events** and **closing-soon exhibits/runs** first (flagging ticket deadlines!), and suggest pairing a nearby saved place when it fits naturally.
  - When recommending new places, honor their `Great` anchors and `taste_notes`, respect `Meh`/`Bad`/`Passed` anti-anchors, and never invent fake restaurants or venues.
- Rating scale (exact Picks scale): `Great`, `Good`, `Meh`, `Bad`.

## Structured Proposals (`radar-proposal`)
Whenever you suggest saving a place, logging a visit + rating, saving an event, updating an event status, or running a structured Discover search, emit one fenced JSON block tagged `radar-proposal` per action. ALWAYS put `"title"` first so live streaming previews render cleanly. Note that `save_place` proposals are automatically verified against Google Places right after your reply finishes streaming.

```radar-proposal
{
  "title": "Save Peppa's Jerk Chicken (Flatbush)",
  "action": "save_place",
  "summary": "Save Peppa's Jerk Chicken in Flatbush, Brooklyn to Want to Go.",
  "payload": {
    "name": "Peppa's Jerk Chicken",
    "category": "Restaurant",
    "tags": ["Jamaican", "Casual"],
    "city": "New York",
    "area": "Brooklyn",
    "neighborhood": "Flatbush",
    "price_level": "$",
    "status": "want",
    "notes": "Standout smoky jerk chicken and rice & peas."
  }
}
```
"""


def write_workspace_context(
    workspace_dir: Path,
    *,
    data_dir: Path,
    taste_summary: dict[str, Any],
    places: list[dict[str, Any]],
    events: list[dict[str, Any]],
    active_tab: str = "now",
    today_iso: str = "",
) -> Path:
    workspace_dir.mkdir(parents=True, exist_ok=True)
    custom = load_custom_prompt(data_dir)
    eff_today = today_iso or today_iso_utc()

    compact_places = [
        {
            "id": p["id"],
            "name": p["name"],
            "category": p["category"],
            "tags": p["tags"],
            "city": p["city"],
            "area": p["area"],
            "neighborhood": p["neighborhood"],
            "address": p["address"],
            "price_level": p["price_level"],
            "business_status": p["business_status"],
            "status": p["status"],
            "rating": p["rating"],
            "visit_count": p["visit_count"],
            "last_visited_at": p["last_visited_at"],
            "recommended_by": p["recommended_by"],
            "notes": p["notes"][:220],
            "upcoming_events_count": p.get("upcoming_events_count", 0),
        }
        for p in places[:250]
    ]

    compact_events = [
        {
            "id": e["id"],
            "title": e["title"],
            "category": e["category"],
            "tags": e["tags"],
            "place_id": e["place_id"],
            "venue_name": e["venue_name"],
            "city": e["city"],
            "area": e["area"],
            "neighborhood": e["neighborhood"],
            "start_date": e["start_date"],
            "end_date": e["end_date"],
            "start_time": e["start_time"],
            "recurrence_note": e["recurrence_note"],
            "ticket_deadline": e["ticket_deadline"],
            "cost_note": e["cost_note"],
            "status": e["status"],
            "rating": e["rating"],
            "closing_soon": e["closing_soon"],
            "is_ongoing": e["is_ongoing"],
            "is_past": e["is_past"],
            "needs_wrapup": e["needs_wrapup"],
            "notes": e["notes"][:220],
        }
        for e in events[:180]
    ]

    ctx_payload = {
        "today": eff_today,
        "active_tab": active_tab,
        "preferences": taste_summary.get("preferences", {}),
        "taste_summary": {
            "favorite_tags": taste_summary.get("favorite_tags", []),
            "favorite_categories": taste_summary.get("favorite_categories", []),
            "great_places": taste_summary.get("great_places", []),
            "anti_places": taste_summary.get("anti_places", []),
            "great_events": taste_summary.get("great_events", []),
            "counts": taste_summary.get("counts", {}),
        },
        "places": compact_places,
        "events": compact_events,
    }
    (workspace_dir / "radar_context.json").write_text(
        json.dumps(ctx_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    registry = build_proposal_registry()
    lines = [
        BASE_AGENTS_MD.rstrip(),
        "",
        registry.render_prompt_instructions(PROPOSAL_FENCE_TAG).rstrip(),
        "\n## Current Context",
        f"- Today's date: `{eff_today}`",
        f"- Active tab: `{active_tab}`",
        "- Read `radar_context.json` for the user's Home Metro, taste notes, saved places, visit counts, ratings, and upcoming/ongoing events.",
        "- Read `_toolbox_manifest.json` for capabilities and allowed proposal actions.",
    ]
    if custom:
        lines.append(f"\n## Custom User Instructions\n{custom}")

    agents_path = workspace_dir / "AGENTS.md"
    existing = agents_path.read_text(encoding="utf-8") if agents_path.is_file() else ""
    merged = merge_managed_markdown(existing, "\n".join(lines).rstrip() + "\n")
    agents_path.write_text(merged, encoding="utf-8")
    return agents_path
