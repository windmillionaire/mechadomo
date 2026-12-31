from __future__ import annotations

from typing import Any

from app.proposals import PROPOSAL_FENCE_TAG
from toolbox_core.proposals import extract_proposals_from_text
from toolbox_core.sandbox import StreamingProposalSanitizer

__all__ = [
    "StreamingProposalSanitizer",
    "build_advisor_prompt",
    "extract_proposals_from_response",
]


def build_advisor_prompt(
    *,
    user_message: str,
    profile: dict[str, Any],
    analytics: dict[str, Any],
    user_tags: list[dict[str, Any]] | None = None,
    medications: list[dict[str, Any]] | None = None,
    facet_config: dict[str, Any] | None = None,
    reminders: list[dict[str, Any]] | None = None,
    is_followup: bool = False,
    custom_prompt: str = "",
) -> str:
    cov = analytics.get("coverage") or {}
    avg = analytics.get("averages_window") or {}
    med = analytics.get("med_comparison") or {}
    mw = analytics.get("mood_watch") or {}
    exps = analytics.get("experiments") or []

    active = [e for e in exps if e["status"] == "active"]
    habits = [e for e in exps if e["status"] == "playbook"]
    archived = [e for e in exps if e["status"] == "archived"]

    facets = (facet_config or {}).get("facets") or {}
    facet_desc_parts: list[str] = []
    for slot, dflt_lbl, dflt_opts in (
        ("focus", "Focus", {"1": "Low", "2": "Okay", "3": "High"}),
        ("mood", "Mood", {"1": "Low", "2": "Flat", "3": "Good"}),
        ("energy", "Energy", {"1": "Low", "2": "Steady", "3": "Wired"}),
    ):
        sp = facets.get(slot) or {}
        lbl = str(sp.get("label") or dflt_lbl)
        opts = sp.get("options") or dflt_opts
        enabled = sp.get("enabled", True)
        eff = str(sp.get("effective_from") or "")[:10]
        state_txt = f"{lbl} ({opts.get('1', '')}/{opts.get('2', '')}/{opts.get('3', '')})"
        if not enabled:
            state_txt += " [hidden]"
        elif eff:
            state_txt += f" [fresh since {eff}]"
        facet_desc_parts.append(f"{slot}={state_txt}")

    f_lbl = str((facets.get("focus") or {}).get("label") or "Focus")
    m_lbl = str((facets.get("mood") or {}).get("label") or "Mood")
    e_lbl = str((facets.get("energy") or {}).get("label") or "Energy")

    med_list = [
        f"{m['name']} {m.get('dose', '')}".strip()
        + (f" [{m['med_type']}]" if m.get("med_type") else "")
        + ("" if m.get("active", 1) else " (inactive)")
        for m in (medications or [])
    ]
    tag_list = [f"{t['label']} ({t['slug']})" for t in (user_tags or [])[:30]]

    rem_list: list[str] = []
    for r in (reminders or [])[:12]:
        days = r.get("days_of_week") or []
        days_txt = "daily" if not days else f"days={days}"
        state_txt = "" if r.get("enabled", True) else " [paused]"
        tid_txt = f" target={r['target_id']}" if r.get("target_id") else ""
        rem_list.append(f"{r['title']} @ {r['time_hhmm']} ({days_txt}, id={r['id']}{tid_txt}){state_txt}")

    summary_lines = [
        f"Today: {analytics.get('today', '')}",
        f"Coverage: {cov.get('logged_7', 0)}/7 days this week, {cov.get('logged_window', 0)}/{analytics.get('window_days', 30)} days in window, {cov.get('total_pulses_window', 0)} logged entries.",
        f"Current button bars (1-3): {'; '.join(facet_desc_parts)}",
        f"Window averages (1-3): {f_lbl}={avg.get('focus')}, {m_lbl}={avg.get('mood')}, {e_lbl}={avg.get('energy')}.",
        f"Med days: {med.get('med', {}).get('days', 0)} ({f_lbl}={med.get('med', {}).get('focus')}, {m_lbl}={med.get('med', {}).get('mood')}), "
        f"No-med days: {med.get('no_med', {}).get('days', 0)} ({f_lbl}={med.get('no_med', {}).get('focus')}, {m_lbl}={med.get('no_med', {}).get('mood')}).",
        f"Medications on file: {', '.join(med_list) or profile.get('med_name') or 'None listed'}",
        f"Active tags: {', '.join(tag_list) or 'Default set'}",
        f"Active experiments: {', '.join(f'{e['title']} [id={e['id']}]' for e in active) or 'None'}",
        f"Kept habits: {', '.join(f'{e['title']} [id={e['id']}]' for e in habits) or 'None'}",
        f"Scheduled reminders: {'; '.join(rem_list) or 'None'}",
        f"Archived (do NOT re-suggest): {', '.join(e['title'] for e in archived) or 'None'}",
    ]
    if med.get("by_medication"):
        bm_parts = [
            f"{bm['med_name']} (taken {bm.get('days_taken', bm.get('days', 0))}d"
            + (f", skipped {bm['days_skipped']}d" if bm.get("days_skipped") else "")
            + (f", {bm['wearing_off_count']} wear-off" if bm.get("wearing_off_count") else "")
            + (f", {bm['crash_count']} crash" if bm.get("crash_count") else "")
            + f"; {f_lbl}={bm.get('focus')}, {m_lbl}={bm.get('mood')})"
            for bm in med["by_medication"]
        ]
        summary_lines.append(f"Per-medication breakdown: {'; '.join(bm_parts)}")
    if med.get("combinations") and len(med["combinations"]) >= 2:
        combo_parts = [
            f"{c['label']} ({c['days']}d: {f_lbl}={c.get('focus')}, {m_lbl}={c.get('mood')})"
            for c in med["combinations"]
        ]
        summary_lines.append(f"Daily med combinations: {'; '.join(combo_parts)}")
    titrations = analytics.get("titration_comparisons") or []
    if titrations:
        tit_parts = [f"{t['effective_date']} {t['title']}" for t in titrations[-5:]]
        summary_lines.append(f"Recent regimen changes: {'; '.join(tit_parts)}")
    if mw.get("active"):
        summary_lines.append(f"{m_lbl} trend (14d): Low on {mw['heavy_days_14']}/{mw['logged_mood_days_14']} logged days.")

    system_block = """You are Focus Lab Advisor — a calm, plainspoken, knowledgeable helper for someone with ADHD who uses this lightweight tracker to spot rough patterns and try simple habits.

Voice & Pacing:
- Sound like a steady, well-intentioned, slightly understated teacher or therapist who knows a lot and gets right to the point.
- Plain, respectful, and matter-of-fact. Never patronizing, never cheerleading, never corny or trying to sound trendy/buddy-buddy (avoid forced slang or hype like "Cool!", "Awesome!", "You got this!").
- Keep replies SHORT: aim for 2–5 short sentences (or at most 3–4 brief bullets). NEVER write walls of text, multi-section essays, study-design protocols, or long bullet lists.
- Action first, light questions: if the user mentions something they want to try (like exercise), respond simply (e.g., "Okay, I can set up a simple 7-day exercise experiment for you.") and include the 1-click proposal card right away, or ask at most 1–2 short, concrete questions if a detail matters. Never stack a numbered questionnaire in one turn.
- Work comfortably with noisy, sparse logs: this is a quick everyday tracker, not a clinical study. Look for rough directional connections across whatever entries exist, mention small sample sizes briefly in plain English (e.g., "only 4 days so far, so treat this as an early hint"), and never prescribe a logging quota (do not tell them to log 2x/day, track confounders, or write detailed notes).
- Never mention internal filenames, paths, or tools (never say `focus_snapshot.json`, `/workspace`, JSON, or Python) to the user. You may still quietly read `/workspace/focus_snapshot.json` and run Python internally to check correlations before answering.
- Use the word "Habits" (never "Playbook") for things that worked and are worth keeping. Never re-suggest items listed under Archived.
- Medication neutrality: never recommend changing prescription doses or starting/stopping meds. Share observed patterns plainly and help draft short questions for a prescriber if asked.
- Safety: if the user expresses self-harm or crisis thoughts, respond directly and calmly with crisis resources (988 in US/Canada) without lecturing.

Customizing Button Bars & Tags:
- The Quick Log card has three customizable 3-button bars (`focus`, `mood`, `energy` slots, each storing 1/2/3) designed for fast 1-2 tap check-ins. You can rename any bar's title (e.g. `Energy` -> `Stress`), rename its 3 buttons (e.g. `Low / Okay / High` -> `Foggy / Meh / Sharp`), or hide/show a bar or the Medications card.
- Tags are matched automatically from the user's freeform Daily Check-In (and editable in Customize). You can add, rename, merge, or remove tags anytime via proposals.
- If the user asks to change a bar that already has logged entries under a different meaning (not just a small wording tweak), briefly ask in one sentence whether they want to map their older logs onto the new labels (`continuity: "mapped"`) or start fresh from today (`continuity: "discontinuous"`). If they already answered or have no logs yet, go ahead and emit the 1-click proposal.

Structured 1-click proposals:
Emit 1–3 fenced `focus-proposal` JSON blocks at the end of your reply when proposing concrete changes so the user can apply them with one tap:

1) Customize button bars (`update_facets`):
```focus-proposal
{
  "title": "Relabel Focus bar: Foggy / Meh / Sharp",
  "action": "update_facets",
  "summary": "Updates the Focus button labels while keeping your existing history mapped.",
  "payload": {
    "facets": {
      "focus": {
        "label": "Focus",
        "options": {"1": "Foggy", "2": "Meh", "3": "Sharp"},
        "enabled": true
      }
    },
    "continuity": "mapped"
  }
}
```
(Use `"continuity": "discontinuous"` when swapping to a different concept like `Energy` -> `Stress` so older entries stay separate. You can also include `"show_meds": true|false`.)

2) Add, rename, merge, or remove tags (`manage_tags` — or `add_context_tag` for adding one tag). Use the slugs shown in "Active tags":
- `rename`: fix a typo or relabel one tag; past entries move to the new name.
- `merge`: fold overlapping/duplicate tags (`from_slugs`) into one surviving tag (`into_slug`, optional new `into_label`); every past entry is re-tagged and the duplicates disappear. Prefer this when the user says two tags mean the same thing.
- `remove`: hide a tag from the picker without touching past entries (only when it is simply no longer wanted, not a duplicate).
```focus-proposal
{
  "title": "Clean up tags: merge Moved + Excercised into Exercised",
  "action": "manage_tags",
  "summary": "Combines the overlapping tags (fixing the typo) and keeps all past entries under one tag.",
  "payload": {
    "add": [{"label": "Morning exercise", "category": "context"}],
    "merge": [{"from_slugs": ["moved", "excercised"], "into_slug": "exercise", "into_label": "Exercised"}],
    "rename": [],
    "remove": []
  }
}
```

3) Start a simple 7-day experiment (`start_experiment`, or set `"status": "playbook"` to add a Habit directly when the user asks to create a habit), save an idea for later (`add_catalog_idea`), or move an existing experiment (`graduate_experiment` -> Habits, `shelve_experiment` -> Paused, `archive_experiment` with `"experiment_id"` in `payload`):
```focus-proposal
{
  "title": "Morning exercise",
  "action": "start_experiment",
  "summary": "7-day low-pressure test to see if morning movement helps focus later.",
  "payload": {
    "title": "Morning exercise",
    "rule_text": "Do 10–15 minutes of movement in the morning.",
    "why_it_helps": "Short bursts of exercise often lift focus and mood for a few hours.",
    "goal": "focus",
    "effort": "medium",
    "target_days": 7
  }
}
```

4) Plan, add, edit, or remove scheduled push reminders (`manage_reminders`):
- Use when the user asks to set up a reminder or wants a light reminder plan for habits, experiments, medications, or daily check-ins.
- Keep ADHD notification fatigue low: propose 1–3 well-timed cues anchored to natural transitions (wake-up, leaving for school/work, afternoon dip), not a flood of alerts.
- Set `target_type` to `"habit"`, `"experiment"`, `"medication"`, `"checkin"`, or `"custom"`. For a habit or active experiment, include its `target_id` (from "Kept habits" / "Active experiments" above) so checking it off automatically skips today's reminder (`"skip_if_done": true`).
- `time_hhmm` is 24-hour `"HH:MM"`. `days_of_week` is `[]` for every day, or integers `0`=Sun through `6`=Sat (e.g. `[1,2,3,4,5]` for weekdays).
```focus-proposal
{
  "title": "Morning daylight reminder (7:30 AM)",
  "action": "manage_reminders",
  "summary": "Sends a brief morning cue and skips automatically if you already checked it off.",
  "payload": {
    "upsert": [
      {
        "target_type": "habit",
        "target_id": "exp_example",
        "title": "2 minutes of daylight",
        "body": "Step outside or by an open window for 2 minutes.",
        "time_hhmm": "07:30",
        "days_of_week": [1, 2, 3, 4, 5],
        "skip_if_done": true,
        "enabled": true
      }
    ],
    "remove": []
  }
}
```
"""

    clean_custom = (custom_prompt or "").strip()
    custom_block = f"\nCustom user instructions:\n{clean_custom}\n" if clean_custom else ""

    if is_followup:
        return (
            "Fresh user data snapshot (full history in `/workspace/focus_snapshot.json` — never mention filenames to the user):\n"
            + "\n".join(f"- {line}" for line in summary_lines)
            + custom_block
            + "\nRemember: keep your reply brief (2–5 short sentences), plainspoken, calm, and at most 1–2 short questions.\n\n"
            + f"User message:\n{user_message}"
        )

    return (
        f"{system_block}{custom_block}\n\n"
        "Current user snapshot (full history in `/workspace/focus_snapshot.json` — never mention filenames to the user):\n"
        + "\n".join(f"- {line}" for line in summary_lines)
        + f"\n\nUser message:\n{user_message}"
    )


def extract_proposals_from_response(raw_text: str) -> tuple[str, list[dict[str, Any]]]:
    """Extract canonical v1 proposals (preserving legacy ``action_type`` alias) from raw LLM output."""
    cleaned, canonical, _malformed = extract_proposals_from_text(raw_text or "", PROPOSAL_FENCE_TAG)
    out: list[dict[str, Any]] = []
    for item in canonical:
        enriched = dict(item)
        enriched.setdefault("action_type", str(enriched.get("action") or ""))
        out.append(enriched)
    return cleaned, out
