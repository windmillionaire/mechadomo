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


def _compact_taste_summary(summary: dict[str, Any] | None) -> dict[str, Any]:
    """Distill a taste summary into a compact, cross-medium-safe context block for the AI Curator."""
    if not isinstance(summary, dict):
        return {}
    top_genres = [
        {
            "name": g["name"],
            "count": g.get("count", 0),
            "great_count": g.get("great_count", 0),
            **({"sample_greats": list(g["sample_greats"][:3])} if g.get("sample_greats") else {}),
        }
        for g in (summary.get("genres") or [])
        if isinstance(g, dict) and int(g.get("count") or 0) > 0
    ][:10]
    return {
        "medium": str(summary.get("medium") or ""),
        "total": int(summary.get("total") or 0),
        "counts": summary.get("counts") or {},
        "ratings": summary.get("ratings") or {},
        "top_genres": top_genres,
        "top_subgenres": list((summary.get("top_subgenres") or [])[:8]),
        "top_creators": list((summary.get("top_creators") or [])[:10]),
        "decades": list(summary.get("decades") or []),
        "sample_greats": list((summary.get("sample_greats") or [])[:12]),
        "anti_count": int(summary.get("anti_count") or 0),
        "want_count": int(summary.get("want_count") or 0),
        "notes": str(summary.get("notes") or ""),
    }


def write_workspace_context(
    workspace_dir: Path,
    *,
    data_dir: Path,
    medium: str,
    taste_summary: dict[str, Any] | None = None,
    taste_summaries: dict[str, dict[str, Any]] | None = None,
    active_trail: dict[str, Any] | None = None,
    today_iso: str = "",
    timezone: str = "",
) -> Path:
    workspace_dir.mkdir(parents=True, exist_ok=True)
    custom = load_custom_prompt(data_dir)
    if taste_summaries is not None:
        compact_by_medium = {
            med: _compact_taste_summary(raw_sum)
            for med, raw_sum in taste_summaries.items()
        }
    else:
        compact_by_medium = {medium: _compact_taste_summary(taste_summary)}

    ctx_payload: dict[str, Any] = {
        "active_medium": medium,
        "taste_summaries": compact_by_medium,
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
        "- Read `taste_context.json` for compact taste summaries across both books and movies (`taste_summaries`, with `active_medium` flagged), personal taste notes, and the current exploration trail.",
        "- Read `_toolbox_manifest.json` for available capabilities and allowed proposal actions.",
    ]
    if custom:
        lines.append(f"\n## Custom User Instructions\n{custom}")

    agents_path = workspace_dir / "AGENTS.md"
    existing = agents_path.read_text(encoding="utf-8") if agents_path.is_file() else ""
    merged = merge_managed_markdown(existing, "\n".join(lines).rstrip() + "\n")
    agents_path.write_text(merged, encoding="utf-8")
    return agents_path
