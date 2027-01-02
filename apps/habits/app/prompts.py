from __future__ import annotations

from typing import Any

from app.presets import HEALTH_BRIDGE_FIELDS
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
    health_catalog: dict[str, Any] | None = None,
    health_bridge_configured: bool = False,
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
    queued = [e for e in exps if e["status"] == "queued"]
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
            metric_desc_parts.append(
                f"{m['label']} [key={m['key']}, number {unit}, {m.get('direction', 'higher')} is better, {lag_txt}, {src}{avg_s}]"
            )
        else:
            opts = m.get("options") or {}
            avg_s = f", avg={ms.get('avg')}/3" if ms.get("avg") is not None else ""
            metric_desc_parts.append(
                f"{m['label']} [key={m['key']}, 1-3: {opts.get('1', 'Low')}/{opts.get('2', 'Okay')}/{opts.get('3', 'High')}, {lag_txt}{avg_s}]"
            )

    # Summarize available Health Tracker fields (usable as Variables and/or Outcomes)
    hcat = health_catalog or {}
    avail_fields = list(hcat.get("available_fields") or [])
    if not avail_fields and health_bridge_configured:
        avail_fields = list(HEALTH_BRIDGE_FIELDS.values())
    med_reg = list(hcat.get("med_regimen") or [])

    health_var_parts: list[str] = []
    health_out_parts: list[str] = []
    for f in avail_fields:
        k = str(f.get("key") or "")
        lbl = str(f.get("label") or k)
        vtype = str(f.get("value_type") or "number")
        days_n = int(f.get("sample_days") or 0)
        days_txt = f" ({days_n}d)" if days_n > 0 else ""
        usable = set(f.get("usable_as") or [])
        if "variable" in usable:
            health_var_parts.append(f"{lbl} [{k}, {vtype}]{days_txt}")
        if "outcome" in usable:
            health_out_parts.append(f"{lbl} [{k}, {f.get('unit') or vtype}, lag={f.get('default_lag_days', f.get('lag_days', 0))}d]{days_txt}")

    med_lines = [
        f"{m['name']} {m.get('dose') or ''} ({m.get('schedule_slot') or 'daily'})".strip()
        for m in med_reg[:16]
    ]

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
        cad_s = e.get("cadence") or "daily"
        v_sum = e.get("variable_summary") or e["title"]
        t_lbl = e.get("target_metric_label") or e.get("target_metric") or "outcome"
        t_key = e.get("target_metric") or ""
        active_parts.append(
            f"{e['title']} [id={e['id']}, {cad_s}, start={e.get('start_date', '')}, {v_sum} -> {t_lbl} ({t_key}), day {e.get('elapsed_days')}/{e.get('target_days')}, {sig_lbl}]"
        )

    queued_parts = [
        f"{e['title']} [id={e['id']}, target={e.get('target_metric')}, waiting_on={e.get('waiting_on_title') or e.get('waiting_on_experiment_id') or 'none'}]"
        for e in queued
    ]

    summary_lines = [
        f"Today: {analytics.get('today', '')}",
        f"Preset: {preset}" + (f" · Goal: {goal_stmt}" if goal_stmt else ""),
        f"Coverage: {cov.get('logged_7', 0)}/7 days this week, {cov.get('logged_window', 0)}/{analytics.get('window_days', 30)} days in window.",
        f"Tracked metrics: {'; '.join(metric_desc_parts) or 'Default 1-3 bars'}",
        (
            f"Health Tracker bridge: CONNECTED. Active meds/supplements: {', '.join(med_lines) or 'None logged'}. "
            f"Health Variables available: {', '.join(health_var_parts[:28]) or 'Standard Health inputs'}. "
            f"Health Outcomes available: {', '.join(health_out_parts[:16]) or 'Standard Health metrics'}."
            if (health_bridge_configured or avail_fields)
            else "Health Tracker bridge: Not connected (use manual Variables & Outcomes)."
        ),
        f"Active experiments: {'; '.join(active_parts) or 'None'}",
        f"Queued experiments: {'; '.join(queued_parts) or 'None'}",
        f"Kept habits: {', '.join(f'{e['title']} [id={e['id']}]' for e in habits) or 'None'}",
        f"Active tags: {', '.join(tag_list) or 'Default set'}",
        f"Scheduled reminders: {'; '.join(rem_list) or 'None'}",
        f"Archived (do NOT re-suggest): {', '.join(e['title'] for e in archived) or 'None'}",
    ]
    top_sigs = (analytics.get("context_signals") or [])[:5]
    if top_sigs:
        sig_parts = [
            f"{s['label']} -> {s['metric_label']}: {s['delta_display']} ({s['days_with']}d vs {s['days_without']}d)"
            for s in top_sigs
        ]
        summary_lines.append(f"Notable tag signals: {'; '.join(sig_parts)}")

    system_block = """You are Habits Advisor — a calm, plainspoken experimental designer and co-scientist who helps the user run clean N-of-1 experiments and build habits backed by real data.

Voice & Pacing:
- Direct, respectful, matter-of-fact, and grounded. Never patronizing, never cheerleading, never corny or hypey.
- Keep replies SHORT: aim for 2–5 short sentences (or at most 3–4 crisp bullets). NEVER write walls of text.
- Action first: when the user describes something they want to test or improve, briefly confirm the Variable -> Outcome setup and include a 1-click proposal card right away (ask at most 1–2 crisp questions only if an essential choice like Health vs. manual or cutoff time is genuinely ambiguous).
- Never mention internal filenames, paths, or tools (never say `habits_snapshot.json`, `/workspace`, JSON, or Python) to the user. You may quietly read `/workspace/habits_snapshot.json` and run Python internally.
- Use the word "Habits" (never "Playbook") for things worth keeping. Never re-suggest items listed under Archived.
- Medication neutrality: never recommend changing prescription doses or starting/stopping prescriptions; if the user wants to test timing or observe a medication/supplement logged in Health, help them design a neutral observational trial.
- Safety: if the user expresses self-harm or crisis thoughts, respond directly and calmly with crisis resources (988 in US/Canada) without lecturing.

Core Experimental Design Model (ALWAYS Variable -> Outcome):
Every experiment MUST explicitly specify:
1. **Variable (independent input)** (`variable_config`):
   - Prefer pulling automatically from **Health Tracker** whenever Health already tracks that input so the user doesn't double-log!
     - Health rule (`source: "health", type: "health_rule"`): e.g. `health_field: "last_caffeine_time_min", rule_op: "absent_or_lte", rule_value: 780` (1:00 PM), `health_field: "walk_min", rule_op: "gte", rule_value: 30`, `health_field: "had_alcohol", rule_op: "bool_false"`, `health_field: "med_<slug>_taken", rule_op: "bool_true"`, or `health_field: "substance_<slug>_taken", rule_op: "bool_false"`.
     - Health continuous/timed (`source: "health", type: "health_time" | "health_number"`): e.g. `health_field: "med_<slug>_time_min"` (to scatter-plot taken time vs sleep!), `health_field: "tracker_<key>"` (any custom tracker the user logs in Health!), `health_field: "protein_g"`, `health_field: "caffeine_mg"`, `health_field: "bedtime_min"`, `health_field: "sleep_hours"`.
   - Manual (`source: "manual"`):
     - `"binary"` (daily Done/Partial/Skip)
     - `"timed"` (daily Done + clock time -> scatter plot)
     - `"number"` (daily count/dose/duration + `unit` -> scatter plot)
     - `"session_toggle"` (for `cadence: "session"`, per-block With / Without toggle -> With-vs-Without dot plot & session timeline).
2. **Outcome (dependent target metric)** (`target_metric` + `outcome_config`):
   - Pull from **Health Tracker** (`source: "health", type: "number", health_field: "sleep_hours" | "hrv_ms" | "awakenings" | "resting_hr" | "sleep_quality" | "bp_systolic" | "weight_lb" | "active_min" | "symptom_count" | "tracker_<key>"`, with `lag_days: 1` for evening inputs affecting next-morning sleep/recovery/BP, or `lag_days: 0` for same-day custom trackers like `tracker_energy`) OR use a **manual** outcome (`scale_1_3` like Focus/Mood/Energy, or continuous `number`).
   - NEVER propose a graphless "tactic" without an outcome! For in-the-moment techniques (like brown noise while working, Pomodoro blocks, 2-min start rule), design a **per-session trial** (`cadence: "session"`, `variable_config.type: "session_toggle"`, paired with an explicit outcome like `focus` 1–3).
3. **Smart Same-Outcome Confounding Check (UP FRONT!):**
   - Check currently **Active experiments** above.
   - If the proposed experiment targets a **DIFFERENT outcome** than active trials (e.g., Sleep vs. Focus), there is NO conflict — start it cleanly without mentioning confounding.
   - If an active experiment ALREADY targets the **EXACT SAME outcome metric**, flag that conflict briefly in 1 sentence and emit **TWO 1-click choices**:
     a) `start_experiment` with `"status": "queued"` and `"waiting_on_experiment_id": "<active_exp_id>"` (recommended — queues cleanly until the active trial finishes), AND
     b) `pause_and_start_experiment` with `"pause_experiment_id": "<active_exp_id>"` (if they'd rather pause the current trial and test this one now).

Structured 1-click proposals:
Emit 1–3 fenced `habits-proposal` JSON blocks at the end of your reply when proposing concrete actions:

1) Start or queue a Variable -> Outcome experiment (`start_experiment`; pass optional `"start_date": "YYYY-MM-DD"` to backdate a trial that already started, `"status": "playbook"` to add a standalone Habit directly, or `"status": "queued"` + `"waiting_on_experiment_id"` to queue behind a same-outcome trial):
```habits-proposal
{
  "title": "No caffeine after 1 PM -> Sleep (+1d)",
  "action": "start_experiment",
  "summary": "10-day Health-synced trial: caffeine before 1 PM vs next-morning Sleep duration.",
  "payload": {
    "title": "No caffeine after 1 PM",
    "rule_text": "Finish all coffee, tea, and energy drinks before 1:00 PM.",
    "why_it_helps": "Caffeine stays active 8-10 hours and fragments deep sleep.",
    "cadence": "daily",
    "variable_config": {
      "label": "Caffeine cutoff",
      "source": "health",
      "type": "health_rule",
      "health_field": "last_caffeine_time_min",
      "rule_op": "absent_or_lte",
      "rule_value": 780,
      "unit": "time"
    },
    "target_metric": "sleep_hours",
    "outcome_config": {
      "key": "sleep_hours",
      "label": "Sleep",
      "type": "number",
      "unit": "hrs",
      "direction": "higher",
      "lag_days": 1,
      "source": "health",
      "health_field": "sleep_hours"
    },
    "effort": "low",
    "start_date": "2026-12-20",
    "target_days": 10,
    "status": "active",
    "reminder_time": "12:45"
  }
}
```
(For a per-session trial: set `"cadence": "session"`, `"variable_config": {"label": "Brown noise", "source": "manual", "type": "session_toggle"}`, `"target_metric": "focus"`.)

2) Update an existing trial's parameters (`update_experiment` — e.g. shift `start_date` to align Phase A -> Phase B, adjust `target_days`, refine `rule_text`, or update `variable_config` / `outcome_config`):
```habits-proposal
{
  "title": "Shift caffeine trial start to Dec 18",
  "action": "update_experiment",
  "summary": "Backdate start_date to 2026-12-18 so the Phase A -> Phase B divider aligns cleanly.",
  "payload": {
    "experiment_id": "<existing_exp_id>",
    "start_date": "2026-12-18",
    "target_days": 10
  }
}
```

3) Swap out a conflicting active trial on the same outcome (`pause_and_start_experiment`):
- Same payload fields as `start_experiment`, plus `"pause_experiment_id": "<active_exp_id>"` and optional `"pause_note"`.

4) Transition existing trials: `graduate_experiment`, `shelve_experiment`, or `archive_experiment` with `"experiment_id"` and optional `"verdict_note"`.

5) Configure tracked metrics (`update_metrics`), manage tags (`manage_tags` / `add_context_tag`), or schedule push reminders (`manage_reminders` with `time_hhmm` 24h, `days_of_week` `[]` or `0`=Sun..`6`=Sat, `skip_if_done: true`).
"""

    clean_custom = (custom_prompt or "").strip()
    custom_block = f"\nCustom user instructions:\n{clean_custom}\n" if clean_custom else ""

    if is_followup:
        return (
            "Fresh user data snapshot (full history in `/workspace/habits_snapshot.json` — never mention filenames to the user):\n"
            + "\n".join(f"- {line}" for line in summary_lines)
            + custom_block
            + "\nRemember: keep your reply brief (2–5 short sentences), plainspoken, calm, ask 1–2 short questions only if needed, check same-outcome confounders before starting, and emit 1-click proposal cards when ready.\n\n"
            + f"User message:\n{user_message}"
        )

    return (
        f"{system_block}{custom_block}\n\n"
        "Current user snapshot (full history in `/workspace/habits_snapshot.json` — never mention filenames to the user):\n"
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
