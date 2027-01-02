"""AI Memory Coach workspace export and system prompt builder."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from toolbox_core.proposals import ProposalRegistry

from app.db import MemoryDB
from app.proposals import PROPOSAL_FENCE_TAG


def export_advisor_workspace(
    db: MemoryDB,
    workspace_dir: Path,
    *,
    user: dict[str, Any],
    tz_name: str,
    proposal_registry: ProposalRegistry,
) -> Path:
    workspace_dir.mkdir(parents=True, exist_ok=True)
    uid = user["id"]
    decks = db.list_decks(uid, tz_name=tz_name)
    insights = db.get_review_insights(uid, tz_name=tz_name)
    leeches = db.list_cards(uid, only_leeches=True, include_suspended=False, limit=40)
    recent_cards = db.list_cards(uid, include_suspended=True, limit=60)

    state = {
        "decks": decks,
        "insights": insights,
        "leeches": [
            {
                "id": c["id"],
                "deck": c["deck"],
                "card_type": c["card_type"],
                "front": c["front"],
                "back": c["back"],
                "hint": c["hint"],
                "lapses": c["lapses"],
                "reps": c["reps"],
            }
            for c in leeches
        ],
        "recent_cards": [
            {
                "id": c["id"],
                "deck": c["deck"],
                "card_type": c["card_type"],
                "front": c["front"],
                "back": c["back"],
                "tags": c["tags"],
                "source_app": c["source_app"],
                "suspended": c["suspended"],
            }
            for c in recent_cards
        ],
    }
    (workspace_dir / "memory_state.json").write_text(
        json.dumps(state, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    agents_md = (
        "# AI Memory Coach\n\n"
        "You help the user build crisp, atomic spaced-repetition flashcards (FSRS-4.5), "
        "audit decks for vague or overloaded prompts, and rewrite stubborn leech cards.\n\n"
        "## Workspace Files\n"
        "- `memory_state.json`: All decks (with due/new counts, `daily_new_limit`, `tts_dialect`), "
        "7-day forecast & Leitner maturity insights, active leech cards (`lapses >= 3`), and recent cards.\n\n"
        "## Card Design Principles\n"
        "- Keep each card atomic (one fact, rule, verb form, or person per card).\n"
        "- Use `cloze` with `{{c1::answer}}` when context-driven fill-in-the-blank works best.\n"
        "- Reuse existing deck names from `memory_state.json` when appropriate.\n\n"
        f"{proposal_registry.render_prompt_instructions(PROPOSAL_FENCE_TAG)}\n"
    )
    (workspace_dir / "AGENTS.md").write_text(agents_md, encoding="utf-8")
    return workspace_dir


def build_system_prompt(user_context: dict[str, Any] | None = None) -> str:
    ctx = user_context or {}
    active_tab = str(ctx.get("active_tab") or "review")
    deck_name = str(ctx.get("active_deck_name") or "").strip()
    scope_line = f'Active deck filter: "{deck_name}".' if deck_name else "Viewing All Decks."
    return (
        "You are the user's AI Memory Coach inside Mechadomo Memory.\n"
        f"Current tab: {active_tab}. {scope_line}\n"
        "Read `memory_state.json` when answering questions about decks, due load, or leech cards.\n"
        f"Whenever suggesting card additions, rewrites, or deck updates, emit a fenced ```` ```{PROPOSAL_FENCE_TAG} ```` JSON block."
    )
