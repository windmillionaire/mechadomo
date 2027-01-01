<p><img src="app/static/icon.svg" width="44" height="44" alt="Habits icon" /></p>

# Habits

Personal `Variable → Outcome` N-of-1 experiment workbench, daily & per-session tracking, Health Tracker bridge integration, linked habits, and an AI Experimental Designer in the [Mechadomo](../../README.md) suite.

## Highlights

- **Unified `Variable → Outcome` Experiments:** Test daily (`1×/day`) habits/cutoffs/timing or per-session (`multiple×/day`) With-vs-Without trials with real outcome graphs (Time-series, Scatter plot with Pearson `r` + median split, and With-vs-Without comparison).
- **Health Tracker Bridge Integration:** Pull both inputs/variables (medications/supplements & taken times, caffeine cutoff, alcohol, nutrition, walks/workouts) and outcomes (`sleep_hours`, `hrv_ms`, `awakenings`, `resting_hr`, etc.) automatically from Health Tracker with 1-tap manual override.
- **Habits ↔ Experiments Linkage:** Graduate proven experiments into Habits with clickable evidence pills and non-destructive **Re-test** trials, or add standalone habits with custom Web Push reminders.
- **Smart Same-Outcome Confounding & Queuing:** Quietly flags conflicts only when two active trials target the same outcome, with first-class `queued` trials that surface automatically when the blocking trial ends.
- **AI Experimental Designer Sidebar:** Collapsible split-pane advisor running Python over `/workspace/habits_snapshot.json` with 1-click Apply/Undo proposal cards (including `start_experiment`, `update_experiment`, `pause_and_start_experiment`, `update_metrics`, `manage_tags`, and `manage_reminders`).

## Details

- **Catalog key / port:** `habits` (`127.0.0.1:8130`)
- **Customization:** Profile and context tags (`./setup.sh customize apply-config --app habits`), plus `data/custom_prompt.md`.
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app habits --json`).
