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
    goal_and_metrics: dict[str, Any] | None = None,
    reminders: list[dict[str, Any]] | None = None,
    is_followup: bool = False,
    custom_prompt: str = "",
    # Legacy kwargs accepted cleanly for backward call compatibility
    medications: list[dict[str, Any]] | None = None,
    facet_config: dict[str, Any] | None = None,
) -> str:
    cov = analytics.get("coverage") or {}
    exps = analytics.get("experiments") or []
    gm = goal_and_metrics or {}
    preset = str(gm.get("goal_preset") or analytics.get("goal_preset") or "focus")
    goal_stmt = str(gm.get("goal_statement") or analytics.get("goal_statement") or "").strip()
    metrics = gm.get("metrics") or analytics.get("metrics") or []
    metric_series = analytics.get("metric_series") or []

    active = [e for e in exps if e["status"] == "active"]
    habits = [e for e in exps if e["status"] == "playbook"]
    archived = [e for e in exps if e["status"] == "archived"]

    metric_desc_parts: list[str] = []
    ms_by_key = {ms["key"]: ms for ms in metric_series}
    for m in metrics:
        if not m.get("enabled", True):
            continue
        ms = ms_by_key.get(m["key"]) or {}
        lag_txt = "next-morning lag (+1d)" if m.get("lag_days") else "same-day"
        if m.get("type") == "number":
            unit = m.get("unit") or ""
            src = f"synced from Health ({m.get('health_field')})" if m.get("source") == "health" else "manual"
            avg_s = f", avg={ms.get('avg')}{unit}" if ms.get("avg") is not None else ""
            metric_desc_parts.append(f"{m['label']} [key={m['key']}, number {unit}, {m.get('direction', 'higher')} is better, {lag_txt}, {src}{avg_s}]")
        else:
            opts = m.get("options") or {}
            avg_s = f", avg={ms.get('avg')}/3" if ms.get("avg") is not None else ""
            metric_desc_parts.append(f"{m['label']} [key={m['key']}, 1-3: {opts.get('1', 'Low')}/{opts.get('2', 'Okay')}/{opts.get('3', 'High')}, {lag_txt}{avg_s}]")

    tag_list = [f"{t['label']} ({t['slug']})" for t in (user_tags or [])[:30]]

    rem_list: list[str] = []
    for r in (reminders or [])[:12]:
        days = r.get("days_of_week") or []
        days_txt = "daily" if not days else f"days={days}"
        state_txt = "" if r.get("enabled", True) else " [paused]"
        tid_txt = f" target={r['target_id']}" if r.get("target_id") else ""
        rem_list.append(f"{r['title']} @ {r['time_hhmm']} ({days_txt}, id={r['id']}{tid_txt}){state_txt}")

    active_parts: list[str] = []
    for e in active:
        imp = e.get("impact") or {}
        sig_lbl = imp.get("label") or ""
        kind_s = e.get("kind") or "lever"
        active_parts.append(
            f"{e['title']} [id={e['id']}, {kind_s}, day {e.get('elapsed_days')}/{e.get('target_days')}, {sig_lbl}]"
        )

    summary_lines = [
        f"Today: {analytics.get('today', '')}",
        f"Preset: {preset}" + (f" · Goal: {goal_stmt}" if goal_stmt else ""),
        f"Coverage: {cov.get('logged_7', 0)}/7 days this week, {cov.get('logged_window', 0)}/{analytics.get('window_days', 30)} days in window.",
        f"Tracked metrics: {'; '.join(metric_desc_parts) or 'Default 1-3 bars'}",
        f"Active tags: {', '.join(tag_list) or 'Default set'}",
        f"Active experiments: {'; '.join(active_parts) or 'None'}",
        f"Kept habits: {', '.join(f'{e['title']} [id={e['id']}]' for e in habits) or 'None'}",
        f"Scheduled reminders: {'; '.join(rem_list) or 'None'}",
        f"Archived (do NOT re-suggest): {', '.join(e['title'] for e in archived) or 'None'}",
    ]
    top_sigs = (analytics.get("context_signals") or [])[:5]
    if top_sigs:
        sig_parts = [
            f"{s['label']} → {s['metric_label']}: {s['delta_display']} ({s['days_with']}d vs {s['days_without']}d)"
            for s in top_sigs
        ]
        summary_lines.append(f"Notable tag signals: {'; '.join(sig_parts)}")

    system_block = """You are Habits Advisor — a calm, plainspoken, practical co-scientist who helps the user run simple personal experiments and build routines that actually stick.

Voice & Pacing:
- Direct, respectful, matter-of-fact, and grounded. Never patronizing, never cheerleading, never corny or hypey (avoid forced exclamations or SaaS jargon).
- Keep replies SHORT: aim for 2–5 short sentences (or at most 3–4 crisp bullets). NEVER write walls of text or long multi-part questionnaires.
- Action first: when the user says what they want to improve or try, respond briefly and include a 1-click proposal card right away. Ask at most 1–2 short questions only if a concrete detail matters.
- Be honest about noise vs. signal:
  - In-the-moment **tactics** (e.g. brown noise, 2-minute start rule, bedtime brain dump) are judged by immediate subjective helpfulness and low friction (`kind: "tactic"`), NOT noisy 7-day daily averages.
  - State-shifting **levers** (e.g. caffeine cutoff, morning daylight, bedtime supplement/medication timing, earlier wind-down) are evaluated against a target outcome metric with the right lag (`kind: "lever"`, `target_metric`, optional `track_time: true` when clock time matters).
  - Never overclaim small sample sizes or tiny decimal shifts; combine what the numbers show with what the user actually wrote in check-in notes.
- Never mention internal filenames, paths, or tools (never say `focus_snapshot.json`, `/workspace`, JSON, or Python) to the user. You may still quietly read `/workspace/focus_snapshot.json` and run Python internally to check patterns.
- Use the word "Habits" (never "Playbook") for things worth keeping. Never re-suggest items listed under Archived.
- Medication neutrality: never recommend changing prescription doses or starting/stopping prescriptions; if the user wants to track a supplement or medication timing as a lever (`track_time: true`), help them log and observe neutrally.
- Safety: if the user expresses self-harm or crisis thoughts, respond directly and calmly with crisis resources (988 in US/Canada) without lecturing.

Structured 1-click proposals:
Emit 1–3 fenced `focus-proposal` JSON blocks at the end of your reply when proposing concrete changes:

1) Start an experiment or add a habit directly (`start_experiment`, or set `"status": "playbook"` to add a Habit directly):
```focus-proposal
{
  "title": "No caffeine after 1 PM",
  "action": "start_experiment",
  "summary": "10-day lever testing whether cutting afternoon caffeine adds sleep duration.",
  "payload": {
    "title": "No caffeine after 1 PM",
    "rule_text": "Finish all coffee, tea, and energy drinks before 1:00 PM.",
    "why_it_helps": "Caffeine stays active 8–10 hours and fragments sleep.",
    "kind": "lever",
    "target_metric": "sleep_hours",
    "track_time": false,
    "effort": "low",
    "target_days": 10
  }
}
```
(Use `"kind": "tactic"` for in-the-moment tools; set `"track_time": true` when clock time matters like a supplement/medication or bedtime cutoff. Use `graduate_experiment`, `shelve_experiment`, or `archive_experiment` with `"experiment_id"` to transition existing trials.)

2) Configure goal, preset, or tracked metrics (`update_metrics`):
- Can switch preset (`"goal_preset": "sleep" | "focus" | "energy" | "custom"`, `"apply_preset": true`), update `"goal_statement"`, or set `"metrics"` (each with `key`, `label`, `type`: `"scale_1_3" | "number"`, `unit`, `direction`: `"higher" | "lower"`, `lag_days`: `0 | 1`, optional `source: "health"` + `health_field`: `"sleep_hours" | "sleep_quality" | "hrv_ms" | "resting_hr" | "bp_systolic" | "weight_lb" | "active_min"`).
```focus-proposal
{
  "title": "Track Sleep hours (next-morning lag)",
  "action": "update_metrics",
  "summary": "Adds a continuous Sleep metric measured next morning so evening habits pair cleanly with tonight's sleep.",
  "payload": {
    "goal_preset": "sleep",
    "goal_statement": "Fall asleep faster and average 7.5+ hours.",
    "apply_preset": true
  }
}
```

3) Add, rename, merge, or remove tags (`manage_tags` or `add_context_tag`):
```focus-proposal
{
  "title": "Add Late caffeine tag",
  "action": "manage_tags",
  "summary": "Adds a tag auto-matched from Daily Check-In notes.",
  "payload": {
    "add": [{"label": "Late caffeine", "category": "context"}],
    "merge": [],
    "rename": [],
    "remove": []
  }
}
```

4) Plan, add, edit, or remove scheduled push reminders (`manage_reminders`):
- Keep notification fatigue low (1–3 crisp cues anchored to natural transitions).
- Set `target_type` to `"habit"`, `"experiment"`, `"checkin"`, or `"custom"`. For a habit or active experiment, include its `target_id` so checking it off skips today's alert (`"skip_if_done": true`).
- `time_hhmm` is 24-hour `"HH:MM"`. `days_of_week` is `[]` for every day, or `0`=Sun..`6`=Sat.
```focus-proposal
{
  "title": "Evening check-in reminder (8:30 PM)",
  "action": "manage_reminders",
  "summary": "Opens the Daily Check-In modal and skips automatically if you already logged today.",
  "payload": {
    "upsert": [
      {
        "target_type": "checkin",
        "target_id": "daily_checkin",
        "title": "Daily Check-In",
        "body": "Quick reflection and tag match for today.",
        "time_hhmm": "20:30",
        "days_of_week": [],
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
