"""Workspace prompt builder and Canonical Proposal Envelope v1 contract for Picks' AI Curator."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from toolbox_core.overrides import load_custom_prompt, merge_managed_markdown

from app.proposals import PROPOSAL_FENCE_TAG, build_proposal_registry

BASE_AGENTS_MD = """# Picks — Personal Taste Curator Workspace Instructions

You are the AI Curator inside **Picks**, a private interactive book & movie discovery app.

## Voice & Curation Standards
- Write like a sharp, widely read bookstore buyer and repertory film programmer — concise, specific, opinionated, and completely free of generic fluff ("Dive into...", "A thrilling ride!").
- Use the user's **Great** favorites as a compass, not a straitjacket (and respect what they rated **Meh/Bad** or passed on — see `taste_context.json`). When pitching a set of options, include 1–2 surprising or left-field picks alongside bullseye matches rather than only safe dead-center hits.
- Never invent fake titles, directors, authors, or release years. Keep plot descriptions strictly spoiler-free.
- Do NOT recommend titles the user has already read or watched unless they explicitly ask about re-reads/re-watches.

## Structured Proposals (`picks-proposal`)
Whenever you recommend saving a title to the Library, logging something the user already read/watched, or spinning up a new Exploration Trail, emit one fenced JSON block tagged `picks-proposal` per action. ALWAYS put `"title"` first so live streaming previews show cleanly:

```picks-proposal
{
  "title": "Save The Gone World to Books Library",
  "action": "save_want",
  "summary": "Save The Gone World (Tom Sweterlitsch, 2018) to your Books shelf.",
  "payload": {
    "medium": "book",
    "title": "The Gone World",
    "creator": "Tom Sweterlitsch",
    "release_year": 2018,
    "genres": ["Sci-Fi", "Crime", "Horror"],
    "subgenre": "Time-travel noir",
    "description": "NCIS investigator Shannon Moss investigates a Navy SEAL's missing family using deep-time travel into unstable futures."
  }
}
```
"""


def write_workspace_context(
    workspace_dir: Path,
    *,
    data_dir: Path,
    medium: str,
    taste_summary: dict[str, Any],
    active_trail: dict[str, Any] | None = None,
    today_iso: str = "",
    timezone: str = "",
) -> Path:
    workspace_dir.mkdir(parents=True, exist_ok=True)
    custom = load_custom_prompt(data_dir)
    ctx_payload: dict[str, Any] = {
        "active_medium": medium,
        "taste_summary": taste_summary,
        "active_trail": (
            {
                "title": active_trail.get("title"),
                "medium": active_trail.get("medium"),
                "steps": [
                    {
                        "label": s.get("label"),
                        "picks": [
                            {"title": p.get("title"), "creator": p.get("creator"), "year": p.get("release_year")}
                            for p in (s.get("picks") or [])
                        ],
                    }
                    for s in (active_trail.get("steps") or [])[-5:]
                ],
            }
            if active_trail
            else None
        ),
    }
    if today_iso:
        ctx_payload["today"] = today_iso
    if timezone:
        ctx_payload["timezone"] = timezone
    (workspace_dir / "taste_context.json").write_text(
        json.dumps(ctx_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    registry = build_proposal_registry()
    lines = [
        BASE_AGENTS_MD.rstrip(),
        "",
        registry.render_prompt_instructions(PROPOSAL_FENCE_TAG).rstrip(),
        "\n## Current Context",
        f"- Active medium: `{medium}`",
        "- Read `taste_context.json` for the user's ratings, favorite creators, genre mix, personal taste notes, and current exploration trail.",
        "- Read `_toolbox_manifest.json` for available capabilities and allowed proposal actions.",
    ]
    if custom:
        lines.append(f"\n## Custom User Instructions\n{custom}")

    agents_path = workspace_dir / "AGENTS.md"
    existing = agents_path.read_text(encoding="utf-8") if agents_path.is_file() else ""
    merged = merge_managed_markdown(existing, "\n".join(lines).rstrip() + "\n")
    agents_path.write_text(merged, encoding="utf-8")
    return agents_path
