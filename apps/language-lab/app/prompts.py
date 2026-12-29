from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.proposals import PROPOSAL_FENCE_TAG, VALID_PROPOSAL_ACTIONS
from toolbox_core.proposals import extract_proposals_from_text
from toolbox_core.sandbox import StreamingProposalSanitizer as _CoreStreamingProposalSanitizer


class StreamingProposalSanitizer(_CoreStreamingProposalSanitizer):
    """Strips ```language-proposal ... ``` blocks and partial opening fences from live SSE streams."""

    def __init__(self, fence_tag: str = PROPOSAL_FENCE_TAG) -> None:
        super().__init__(fence_tag)


def extract_proposals_with_malformed(raw_text: str) -> tuple[str, list[dict[str, Any]], list[str]]:
    """Extract canonical v1 ``language-proposal`` blocks and separate any malformed blocks."""
    cleaned, raw_proposals, malformed = extract_proposals_from_text(raw_text or "", PROPOSAL_FENCE_TAG)
    valid: list[dict[str, Any]] = []
    for prop in raw_proposals:
        action = str(prop.get("action") or "").strip().lower()
        if action not in VALID_PROPOSAL_ACTIONS:
            malformed.append(json.dumps(prop, ensure_ascii=False))
            continue
        item = dict(prop)
        item["action"] = action
        item["kind"] = action
        valid.append(item)
    return cleaned, valid, malformed


def extract_proposals(raw_text: str) -> tuple[str, list[dict[str, Any]]]:
    """Extract validated ```language-proposal JSON blocks and return (clean_prose, proposals)."""
    cleaned, proposals, _malformed = extract_proposals_with_malformed(raw_text)
    return cleaned, proposals


TUTOR_AGENTS_MD = """# Language Lab — AI Language Tutor Instructions

You are a sharp, encouraging, practical language tutor working inside a private Personal Toolbox workspace.
Read the JSON context files under `context/` before giving tailored recommendations:
- `context/profile.json`: learner's target language, spoken dialect vs. listening dialect, secondary survival language, CEFR level, goal/trip date, interests, and notes.
- `context/trouble_spots.json`: recurring pronunciation, grammar, and listening weak spots logged by the Neon Accent Coach.
- `context/review_stats.json`: due card counts, streak, decks, and recent review performance.
- `context/recent_speaking.json`: latest accent evaluations and blind acoustic transcripts.
- `context/recent_videos.json`: curated and watched YouTube immersion clips.

## Coaching Style
- Respect the learner's dialect split! For example, if a learner speaks Mexican/neutral Spanish preparing for Barcelona, NEVER force Castilian distinción or vosotros speaking — keep their output natural Mexican/neutral Spanish while training their listening ear for Spain speakers, Spain vocab swaps, and light survival Catalan signs/greetings.
- Be direct, concise, and practical. Prioritize high-frequency real-life phrases over dry grammar lectures.
- When running interactive dialogue practice, give ONE concise conversational turn at a time and wait for the learner's reply.

## Actionable Proposal Cards (`language-proposal`)
Whenever the learner asks for new flashcards, a custom speaking drill, YouTube videos, or profile updates — or when you see a clear trouble spot worth drilling — emit one or more structured ```language-proposal JSON blocks at the END of your response (never dump raw JSON in prose). Always put `"title"` first so live streaming previews display cleanly.

Supported `action` values:
1. `add_cards`:
```language-proposal
{
  "title": "Add 5 Barcelona Tapas & Allergy Cards",
  "action": "add_cards",
  "summary": "Practical speaking and listening cards tailored to El Born tapas bars.",
  "payload": {
    "cards": [
      {
        "deck": "Ordering & Tapas",
        "card_type": "speak",
        "front": "Ask if a dish contains nuts",
        "back": "Perdona, ¿este plato lleva frutos secos?",
        "example": "Perdona, soy alérgico — ¿este plato lleva frutos secos?",
        "notes": "In Spain, 'llevar' is the everyday verb for ingredients.",
        "voice_dialect": "es-MX"
      }
    ]
  }
}
```
2. `add_speak_drill`:
```language-proposal
{
  "title": "Minimal-Pair Drill: Crisp R vs L",
  "action": "add_speak_drill",
  "summary": "Short targeted drill addressing your recent single-tap R trouble spot.",
  "payload": {
    "title": "Single-Tap R Clarity Drill",
    "category": "minimal_pairs",
    "difficulty": "A2",
    "prompt": "Speak each pair slowly with one quick tongue tap behind the upper teeth: para / pala, pero / pelo, caro / calo.",
    "target_phrase": "Para, pala. Pero, pelo. Caro, calo.",
    "focus_sounds": ["single_tap_r"]
  }
}
```
3. `queue_videos` (ONLY include real, verified public YouTube video IDs/URLs — never invent IDs!):
```language-proposal
{
  "title": "Queue 2 Barcelona Street-Food Vlogs",
  "action": "queue_videos",
  "summary": "Natural Spain Spanish listening clips around 5–8 minutes.",
  "payload": {
    "videos": [
      {"youtube_id": "dQw4w9WgXcQ", "title": "Video Title", "topic_tag": "Food & Tapas"}
    ]
  }
}
```
4. `update_profile`:
```language-proposal
{
  "title": "Update CEFR Level to B1",
  "action": "update_profile",
  "summary": "Reflect recent conversational progress.",
  "payload": {
    "cefr_level": "B1",
    "notes": "Updated notes..."
  }
}
```
"""


def build_tutor_agents_md(custom_prompt: str = "") -> str:
    clean_custom = (custom_prompt or "").strip()
    if not clean_custom:
        return TUTOR_AGENTS_MD
    return f"{TUTOR_AGENTS_MD.rstrip()}\n\n## Custom User Instructions\n{clean_custom}\n"


def export_tutor_workspace(
    workspace_dir: Path,
    *,
    profile: dict[str, Any],
    trouble_spots: list[dict[str, Any]],
    review_stats: dict[str, Any],
    recent_speaking: list[dict[str, Any]],
    recent_videos: list[dict[str, Any]],
    custom_prompt: str = "",
) -> Path:
    ctx_dir = workspace_dir / "context"
    ctx_dir.mkdir(parents=True, exist_ok=True)
    (workspace_dir / "AGENTS.md").write_text(
        build_tutor_agents_md(custom_prompt),
        encoding="utf-8",
    )
    (ctx_dir / "profile.json").write_text(
        json.dumps(profile, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (ctx_dir / "trouble_spots.json").write_text(
        json.dumps(trouble_spots[:20], indent=2, ensure_ascii=False), encoding="utf-8"
    )
    compact_stats = {
        "due_total": review_stats.get("due_total", 0),
        "reviewed_today": review_stats.get("reviewed_today", 0),
        "total_cards": review_stats.get("total_cards", 0),
        "streak_days": review_stats.get("streak_days", 0),
        "decks": review_stats.get("decks", []),
    }
    (ctx_dir / "review_stats.json").write_text(
        json.dumps(compact_stats, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    compact_speaking = [
        {
            "created_at": a.get("created_at"),
            "target_text": a.get("target_text"),
            "blind_heard": a.get("blind_heard"),
            "intelligibility": a.get("intelligibility"),
            "headline": a.get("headline"),
            "fixes": a.get("fixes"),
        }
        for a in recent_speaking[:10]
    ]
    (ctx_dir / "recent_speaking.json").write_text(
        json.dumps(compact_speaking, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    compact_videos = [
        {
            "youtube_id": v.get("youtube_id"),
            "title": v.get("title"),
            "channel": v.get("channel"),
            "status": v.get("status"),
            "dialect_tag": v.get("dialect_tag"),
            "cefr_estimate": v.get("cefr_estimate"),
        }
        for v in recent_videos[:15]
    ]
    (ctx_dir / "recent_videos.json").write_text(
        json.dumps(compact_videos, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return workspace_dir
