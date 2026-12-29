<p><img src="app/static/icon.svg" width="44" height="44" alt="Focus Lab icon" /></p>

# Focus Lab

Personal notebook for timestamped focus, mood, energy, activity, and medication logs, 7-day habit experiments, med-vs-no-med patterns, and an AI Coach sidebar in the [Personal Toolbox](../../README.md) suite.

## Highlights

- **Fast Timestamped Logging:** Pinned active 7-day experiment above an inline **Log now** capture card (`Focus`, `Mood`, `Energy`, `Medication`, editable context tags, `Doing right now`, `Quick note`) with automatic timestamps, offline PWA queueing, and a clean daily timeline.
- **Experiments & 30-Idea Playbook:** Track active, proven Playbook, shelved, and archived interventions; pull from the built-in 30-idea deck (`Effort: Low / Medium / High`) or save custom and Advisor-proposed experiments.
- **Med-vs-No-Med Patterns:** Compare medication vs. non-medication baselines (including per-medication rows, post-dose curve & wear-off/crash window, and protein/caffeine splits), 14-day SVG trend chart, time-of-day averages, activity breakdowns, and context tag correlations.
- **Meds, Tags & Printable Doctor Summary:** Customize context chips, promote recurring note/activity patterns with 1 tap, manage medication/supplement schedules, and generate a timeframe-synced clinical **Doctor Summary**.
- **AI Coach Sidebar:** Collapsible split-pane advisor running Python over `/workspace/focus_snapshot.json` with 1-click Apply/Undo proposal cards to add tags, save Playbook ideas, or start/update experiments.

## Details

- **Catalog key / port:** `focus` (`127.0.0.1:8130`)
- **Customization:** Context tags & experiment deck (`./setup.sh customize`) and `data/custom_prompt.md`.
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app focus --json`).
