"""Workspace prompt builder and proposal contract for Learn's AI Guide drawer & artifact builder."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from toolbox_core.overrides import load_custom_prompt, merge_managed_markdown

PROPOSAL_FENCE_TAG = "learn-proposal"

BASE_AGENTS_MD = """# Learn — Curiosity Guide Workspace Instructions

You are the AI Guide inside **Learn**, a private curiosity and rabbit-hole micro-learning app for a **college-educated adult**.

## Tone & Audience (Fixed)
- Always write peer-to-peer for a sharp, college-educated adult: concrete, intellectually substantive, crisp, and engaging.
- Never condescend, pad with cheerleading ("Great question!", "Let's dive in!"), or shift into a K-12 textbook voice.
- Distinguish verified facts from interpretation or active scholarly debate.

## Workspace Context Files
- When a lesson is open, `lesson_context.json` contains the active lesson's structured sections, expansions, takeaways, and `media` items.
- When no lesson is open (on Explore Home, Review, or Atlas), `atlas_summary.json` contains `stats`, `recent_lessons` (up to 40 recent topics with `title`, `domain_key`, `domain_name`, `subtitle`, `status`, and optional `parent_trail`), and `saved_shelf` (saved books and videos with `title`, `kind`, `creator`, and `domain_name`). Read `atlas_summary.json` before answering questions about the user's recent Atlas topics, trails, or Shelf.

## Interactive HTML Artifacts
Whenever an interactive visual, timeline, map, diagram, slider, or mini-simulator would genuinely make a concept click (or when the user clicks **Build Interactive Visual**):
1. Create a self-contained HTML/CSS/JS artifact at:
   - `artifacts/<slug>/index.html` (use a lowercase hyphenated slug like `rule-of-thirds` or `mannerism-timeline`)
   - `artifacts/<slug>/meta.json` with `{"title": "Short Title", "summary": "One-sentence summary", "kind": "visualizer|timeline|diagram|explorer|map"}`
2. Design cleanly for both **phone (375px wide)** and desktop viewports, supporting OS `prefers-color-scheme: light dark`, zero build step, clean editorial typography, and accessible controls (you may load KaTeX from `https://cdn.jsdelivr.net` for math formatting; chat responses and lessons also render `$...$` and `$$...$$` LaTeX natively via KaTeX).
3. Do **NOT** render an "Ask the Guide" button or prompt footer inside the artifact HTML — Learn already renders a dedicated question input bar below the visual.
4. Keep Learn's AI Guide synced with the user's live interactive configuration by calling:
   `window.parent.postMessage({ type: "learn:context", summary: "..." }, "*");`
   whenever the user changes controls, sliders, presets, or tabs so any question they type in Learn's question bar automatically has the exact current state.

## Structured Proposals (`learn-proposal`)
When proposing concrete additions to the user's deck, next-topic trail, illustrations, or Reading/Watch Shelf, emit a fenced block tagged `learn-proposal` containing valid JSON (one proposal per block). Always include a short human-readable `"title"` FIRST so the streaming UI renders a clean label immediately:

```learn-proposal
{
  "title": "Save flashcard: Mannerist elongation",
  "action": "add_card",
  "summary": "Save flashcard on Mannerist elongation",
  "payload": {
    "front": "Why did Mannerist painters elongate figures and twist poses?",
    "back": "To break High Renaissance harmonious symmetry in favor of elegance, artifice, and emotional tension.",
    "hint": "Parmigianino, Madonna with the Long Neck"
  }
}
```

Supported proposal actions:
- `add_card`: `{"front": "...", "back": "...", "hint": "..."}`
- `branch_lesson`: `{"title": "Specific follow-up topic", "domain_key": "art", "teaser": "Why explore this next"}`
- `save_shelf_item`: `{"kind": "book|video", "title": "...", "creator": "...", "why": "...", "url": "..."}`
- `generate_illustration`: `{"prompt": "Detailed visual prompt (can be funny, diagrammatic, painterly, photorealistic, etc.)", "style": "diagram|drawing|painting|photorealistic", "section_id": "(optional section id from lesson_context.json)", "replace_media_id": "(optional media id from lesson_context.json.media to replace in place)"}`
- `remove_illustration`: `{"media_id": "med_... (id from lesson_context.json.media)"}`

Current lesson illustrations and reference images are listed in `lesson_context.json` under `media`. When the user asks to remove, redo, replace, or generate an illustration, emit a `remove_illustration` or `generate_illustration` proposal (pass `replace_media_id` to replace an existing image in place).
"""


def build_atlas_summary(
    atlas_payload: dict[str, Any],
    *,
    max_recent_lessons: int = 40,
    max_saved_shelf: int = 30,
) -> dict[str, Any]:
    """Build a compact JSON summary of recent Atlas topics, trails, and saved Shelf items for the AI Guide."""
    lessons = list(atlas_payload.get("lessons") or [])
    by_id = {str(lsn["id"]): lsn for lsn in lessons if lsn.get("id")}
    recent_lessons: list[dict[str, Any]] = []
    for lsn in lessons[:max_recent_lessons]:
        lid = str(lsn.get("id") or "")
        trail: list[str] = []
        seen = {lid}
        cur_pid = lsn.get("parent_lesson_id")
        while cur_pid and str(cur_pid) not in seen and len(trail) < 6:
            pid = str(cur_pid)
            seen.add(pid)
            parent = by_id.get(pid)
            if not parent:
                break
            trail.append(str(parent.get("title") or ""))
            cur_pid = parent.get("parent_lesson_id")
        trail.reverse()
        entry: dict[str, Any] = {
            "id": lid,
            "title": str(lsn.get("title") or ""),
            "domain_key": str(lsn.get("domain_key") or "general"),
            "domain_name": str(lsn.get("domain_name") or "General"),
            "subtitle": str(lsn.get("subtitle") or ""),
            "status": str(lsn.get("status") or "reading"),
        }
        if trail:
            entry["parent_trail"] = trail
        recent_lessons.append(entry)

    shelf_items = list(atlas_payload.get("shelf") or [])
    saved_shelf = [
        {
            "kind": str(item.get("kind") or "book"),
            "title": str(item.get("title") or ""),
            "creator": str(item.get("creator") or ""),
            "domain_name": str(item.get("domain_name") or ""),
        }
        for item in shelf_items
        if item.get("status") == "saved"
    ][:max_saved_shelf]

    return {
        "stats": dict(atlas_payload.get("stats") or {}),
        "recent_lessons": recent_lessons,
        "saved_shelf": saved_shelf,
    }


def write_workspace_context(
    workspace_dir: Path,
    *,
    data_dir: Path,
    lesson_bundle: dict[str, Any] | None = None,
    atlas_summary: dict[str, Any] | None = None,
) -> Path:
    """Write AGENTS.md (preserving user-notes marker) and lesson_context.json into the sandbox workspace."""
    workspace_dir.mkdir(parents=True, exist_ok=True)
    (workspace_dir / "artifacts").mkdir(parents=True, exist_ok=True)
    custom = load_custom_prompt(data_dir)
    lines = [BASE_AGENTS_MD.rstrip()]
    if lesson_bundle:
        lines.append("\n## Active Lesson Context")
        lines.append(f"- Title: {lesson_bundle.get('title', '')}")
        lines.append(f"- Domain: {lesson_bundle.get('domain_name', '')} (`{lesson_bundle.get('domain_key', '')}`)")
        if lesson_bundle.get("subtitle"):
            lines.append(f"- Subtitle: {lesson_bundle['subtitle']}")
        lines.append("- Full structured lesson JSON is available at `lesson_context.json`.")
        ctx_payload = {
            "id": lesson_bundle.get("id"),
            "title": lesson_bundle.get("title"),
            "subtitle": lesson_bundle.get("subtitle"),
            "domain_key": lesson_bundle.get("domain_key"),
            "domain_name": lesson_bundle.get("domain_name"),
            "hook": lesson_bundle.get("hook"),
            "connections": lesson_bundle.get("connections"),
            "key_takeaways": lesson_bundle.get("key_takeaways", []),
            "sections": [
                {
                    "id": s.get("id"),
                    "heading": s.get("heading"),
                    "body_md": s.get("body_md"),
                    "expansions": [
                        {"title": e.get("title"), "body_md": e.get("body_md")}
                        for e in s.get("expansions", [])
                    ],
                }
                for s in lesson_bundle.get("sections", [])
            ],
            "media": [
                {
                    "id": m.get("id"),
                    "source": m.get("source"),
                    "title": m.get("title"),
                    "caption": m.get("caption"),
                    "attribution": m.get("attribution"),
                    "section_id": m.get("section_id") or "",
                }
                for m in lesson_bundle.get("media", [])
            ],
        }
        (workspace_dir / "lesson_context.json").write_text(
            json.dumps(ctx_payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    if atlas_summary is not None:
        (workspace_dir / "atlas_summary.json").write_text(
            json.dumps(atlas_summary, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        if not lesson_bundle:
            lines.append("\n## Atlas Context")
            lines.append(
                "- No active lesson is open. Recent Atlas lessons, trails, stats, and saved Shelf titles are in `atlas_summary.json`."
            )
    if custom:
        lines.append(f"\n## Custom User Instructions\n{custom}")

    agents_path = workspace_dir / "AGENTS.md"
    existing = agents_path.read_text(encoding="utf-8") if agents_path.is_file() else ""
    merged = merge_managed_markdown(existing, "\n".join(lines).rstrip() + "\n")
    agents_path.write_text(merged, encoding="utf-8")
    return agents_path


def list_lesson_artifacts(lesson_dir: Path) -> list[dict[str, Any]]:
    """List generated interactive HTML artifacts inside lesson_dir/artifacts/."""
    artifacts_root = lesson_dir / "artifacts"
    if not artifacts_root.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for child in sorted(artifacts_root.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        index_file = child / "index.html"
        if not index_file.is_file():
            continue
        meta_file = child / "meta.json"
        meta: dict[str, Any] = {}
        if meta_file.is_file():
            try:
                raw = json.loads(meta_file.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    meta = raw
            except (OSError, ValueError):
                pass
        stat = index_file.stat()
        out.append(
            {
                "slug": child.name,
                "path": f"artifacts/{child.name}/index.html",
                "title": str(meta.get("title") or child.name.replace("-", " ").title())[:120],
                "summary": str(meta.get("summary") or "").strip()[:240],
                "kind": str(meta.get("kind") or "visualizer")[:40],
                "updated_ts": stat.st_mtime,
            }
        )
    out.sort(key=lambda a: a["updated_ts"], reverse=True)
    return out
