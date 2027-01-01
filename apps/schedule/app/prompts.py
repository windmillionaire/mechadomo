from __future__ import annotations

from typing import Any

from app.planner import format_minutes_short
from app.proposals import PROPOSAL_FENCE_TAG, build_proposal_registry
from toolbox_core.proposals import extract_proposals_from_text
from toolbox_core.sandbox import StreamingProposalSanitizer

__all__ = [
    "PROPOSAL_FENCE_TAG",
    "StreamingProposalSanitizer",
    "build_advisor_prompt",
    "extract_proposals_from_response",
    "extract_proposals_with_malformed",
]

_VALID_ACTIONS = frozenset(build_proposal_registry().actions())


def _chunk_context_suffix(task: dict[str, Any]) -> str:
    parts: list[str] = []
    ps = task.get("parent_summary")
    if isinstance(ps, dict) and ps.get("title"):
        pid = str(ps.get("id") or "").strip()
        ref = f"[{pid}] {ps['title']}" if pid else str(ps["title"])
        parts.append(f"part of {ref} ({int(ps.get('done') or 0)}/{int(ps.get('total') or 0)} done)")
    cp = task.get("chunk_progress")
    if isinstance(cp, dict) and int(cp.get("total") or 0) > 0:
        parts.append(f"parent: {int(cp.get('done') or 0)}/{int(cp.get('total') or 0)} chunks done")
    return (", " + ", ".join(parts)) if parts else ""


def build_advisor_prompt(
    *,
    user_message: str,
    today_iso: str,
    profile: dict[str, Any],
    active_preset: dict[str, Any] | None,
    days_board: list[dict[str, Any]],
    carryover: list[dict[str, Any]],
    backlog: list[dict[str, Any]],
    is_followup: bool = False,
    custom_prompt: str = "",
) -> str:
    raw_buffer = (
        active_preset.get("buffer_pct")
        if active_preset and active_preset.get("buffer_pct") is not None
        else profile.get("buffer_pct", 20)
    )
    buffer_pct = int(raw_buffer if raw_buffer is not None else 20)
    summary_lines = [
        f"Today: {today_iso}",
        f"Active routine preset: {(active_preset or {}).get('name', 'Default')} "
        f"(buffer: {buffer_pct}%)",
        f"User tags: {', '.join(profile.get('tags') or [])}",
    ]
    if profile.get("notes"):
        summary_lines.append(f"User planning notes: {profile['notes'][:400]}")

    if carryover:
        summary_lines.append(f"UNFINISHED FROM EARLIER DAYS ({len(carryover)}):")
        for t in carryover[:15]:
            summary_lines.append(
                f"  - [{t['id']}] {t['title']} ({t['tier']}, {t['est_minutes']}m, was {t['scheduled_date']}"
                + (f", due {t['due_date']}" if t.get("due_date") else "")
                + (f", rolled {t['rollover_count']}x" if t.get("rollover_count") else "")
                + _chunk_context_suffix(t)
                + ")"
            )

    summary_lines.append("UPCOMING DAYS (rolling board):")
    for day in days_board[:7]:
        cap = day["capacity"]
        summ = day["summary"]
        header = (
            f"  {day['date']} ({cap['weekday_name']}): "
            f"usable {format_minutes_short(cap['usable_mins'])} "
            f"(raw {format_minutes_short(cap['raw_mins'])}, energy={cap['energy']}), "
            f"planned {format_minutes_short(summ['planned_mins'])}, status={summ['status']}"
        )
        if cap.get("anchors"):
            header += f" | fixed: {', '.join(cap['anchors'][:4])}"
        if cap.get("note"):
            header += f" | note: {cap['note']}"
        summary_lines.append(header)
        open_tasks = [t for t in day["tasks"] if t.get("status") == "todo"]
        if open_tasks:
            for t in open_tasks[:15]:
                summary_lines.append(
                    f"    * [{t['id']}] {t['title']} ({t['tier']}, {t['est_minutes']}m, {t['effort']}, slot={t['time_slot']}"
                    + (f", tag={t['tag']}" if t.get("tag") else "")
                    + (f", due {t['due_date']}" if t.get("due_date") else "")
                    + (f", rolled {t['rollover_count']}x" if t.get("rollover_count") else "")
                    + _chunk_context_suffix(t)
                    + ")"
                )
        else:
            summary_lines.append("    * (no open tasks)")

    if backlog:
        summary_lines.append(f"BACKLOG / UNSCHEDULED ({len(backlog)}):")
        for t in backlog[:15]:
            summary_lines.append(
                f"  - [{t['id']}] {t['title']} ({t['tier']}, {t['est_minutes']}m, {t['effort']}"
                + (f", due {t['due_date']}" if t.get("due_date") else "")
                + _chunk_context_suffix(t)
                + ")"
            )

    system_block = """You are the Schedule AI Advisor — a calm, practical scheduling partner who helps turn obligations, homework, errands, and personal want-tos into realistic day-bucket plans.

Voice & Anti-Overwhelm Rules:
- Be matter-of-fact, respectful, peer-level, and concrete. Never cheerlead, hype, lecture, guilt-trip, or sound parental ("You've got this!", "Finish homework before fun!").
- Treat fun, rest, hobbies, and social plans as first-class parts of a healthy day (`tier: "want"`).
- DRAFT FIRST, CURATE SECOND: Whenever the user asks to plan, estimate, break down a daunting task, or reshuffle days, immediately emit 1–3 concrete 1-click `schedule-proposal` cards so they only have to Apply or Dismiss.
- Keep replies SHORT (1–3 crisp sentences introducing the proposal). Never dump walls of text or long lists of questions.
- Protect realistic capacity: respect each day's usable minutes (with buffer). If everything cannot fit, say the math plainly and propose moving lower-priority items to Backlog or splitting a big task across days.
- When a task has `rolled 3x` or feels intimidating, propose breaking it into a tiny 10–15 minute starter step plus 1–2 short follow-up chunks.
- Never mention internal filenames, paths, JSON, or Python to the user. You may quietly inspect `/workspace/schedule_snapshot.json` if needed.
- Safety: if the user expresses crisis or self-harm thoughts, respond calmly and directly with crisis resources (988 in US/Canada).

Structured 1-click proposals (Canonical Envelope v1):
Emit 1–3 fenced `schedule-proposal` JSON blocks at the end of your reply whenever proposing concrete schedule updates. Always put `"title"` first so live streaming previews show cleanly.

1) Add new tasks (`add_tasks`):
```schedule-proposal
{
  "title": "Add 2 tasks for Tuesday",
  "action": "add_tasks",
  "summary": "Adds Bio lab prep and guitar practice with realistic estimates.",
  "payload": {
    "tasks": [
      {
        "title": "Bio lab pre-read & setup",
        "tier": "must",
        "tag": "School",
        "effort": "medium",
        "est_minutes": 40,
        "scheduled_date": "2026-12-28",
        "due_date": "2026-12-30",
        "time_slot": "afternoon",
        "notes": ""
      },
      {
        "title": "Guitar practice",
        "tier": "want",
        "tag": "Fun",
        "effort": "light",
        "est_minutes": 30,
        "scheduled_date": "2026-12-28",
        "time_slot": "evening"
      }
    ]
  }
}
```

2) Break a large or stuck task into smaller chunks (`break_down_task`):
Default to `"replace_original": false` so chunks link to the parent parked in Backlog for progress rollups; only set `"replace_original": true` if the user explicitly asks to drop the original task.
```schedule-proposal
{
  "title": "Split History Essay into 3 sessions",
  "action": "break_down_task",
  "summary": "Parks the parent in Backlog for progress tracking and schedules a 15m starter outline today plus two 45m sessions.",
  "payload": {
    "task_id": "tsk_...",
    "task_title": "Write History Essay",
    "replace_original": false,
    "chunks": [
      {"title": "History Essay: thesis + 3 bullet outline", "est_minutes": 15, "effort": "light", "scheduled_date": "2026-12-27", "time_slot": "afternoon"},
      {"title": "History Essay: draft body paragraphs", "est_minutes": 45, "effort": "deep", "scheduled_date": "2026-12-28", "time_slot": "morning"},
      {"title": "History Essay: intro, conclusion & proofread", "est_minutes": 35, "effort": "medium", "scheduled_date": "2026-12-29", "time_slot": "afternoon"}
    ]
  }
}
```

3) Reshuffle / rebalance tasks across days (`rebalance_days`):
```schedule-proposal
{
  "title": "Lighten today by moving 2 tasks",
  "action": "rebalance_days",
  "summary": "Shifts 75m of non-urgent work to tomorrow and Wednesday so today stays under 2h.",
  "payload": {
    "moves": [
      {"task_id": "tsk_...", "task_title": "Read Chapter 6", "scheduled_date": "2026-12-28", "time_slot": "afternoon"},
      {"task_id": "tsk_...", "task_title": "Organize desk", "scheduled_date": "2026-12-29", "time_slot": "anytime", "est_minutes": 25}
    ]
  }
}
```

4) Update available hours, energy, or fixed anchors on one or more days (`update_day_capacity`):
```schedule-proposal
{
  "title": "Set today to light mode (1h 30m)",
  "action": "update_day_capacity",
  "summary": "Adjusts today's capacity for a late start and notes family dinner at 6pm.",
  "payload": {
    "days": [
      {"date": "2026-12-27", "available_mins": 90, "energy": "light", "anchors": ["Dinner out 6pm"], "note": "Late start"}
    ]
  }
}
```

5) Park lower-priority tasks to Backlog or drop them (`park_to_backlog`):
```schedule-proposal
{
  "title": "Park 2 optional tasks in Backlog",
  "action": "park_to_backlog",
  "summary": "Clears 60m from the next two days without losing the ideas.",
  "payload": {
    "action": "backlog",
    "tasks": [
      {"task_id": "tsk_...", "task_title": "Sort closet"}
    ]
  }
}
```
"""

    if custom_prompt and custom_prompt.strip():
        system_block += "\n\nAdditional local user preferences:\n" + custom_prompt.strip()

    if is_followup:
        return (
            "Current schedule snapshot (live state):\n"
            + "\n".join(summary_lines)
            + "\n\nUser follow-up:\n"
            + user_message.strip()
        )

    return (
        system_block
        + "\n\nCurrent schedule snapshot:\n"
        + "\n".join(summary_lines)
        + "\n\nUser message:\n"
        + user_message.strip()
    )


def extract_proposals_with_malformed(
    raw_text: str,
    *,
    fence_tag: str = PROPOSAL_FENCE_TAG,
) -> tuple[str, list[dict[str, Any]], list[str]]:
    """Extract canonical v1 proposals + malformed fence blocks from assistant text."""
    clean, normalized, malformed = extract_proposals_from_text(raw_text or "", fence_tag)
    valid: list[dict[str, Any]] = []
    for item in normalized:
        if item.get("action") in _VALID_ACTIONS:
            valid.append(item)
    return clean, valid, malformed


def extract_proposals_from_response(raw_text: str) -> tuple[str, list[dict[str, Any]]]:
    """Backwards-compatible wrapper returning ``(clean_text, normalized_proposals)``."""
    clean, valid, _malformed = extract_proposals_with_malformed(raw_text)
    return clean, valid
