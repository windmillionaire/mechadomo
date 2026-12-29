<p><img src="app/static/icon.svg" width="44" height="44" alt="Focus Lab icon" /></p>

# Focus Lab

Personal notebook for timestamped focus, mood, energy, and medication logs, 7-day habit experiments, med-vs-no-med patterns, and an AI Advisor sidebar in the [Personal Toolbox](../../README.md) suite.

## Highlights

- **Fast Timestamped Logging & 1-Tap Routines:** Pinned active 7-day experiment above an inline **Log** card with customizable 1–3 button bars (`Focus`, `Mood`, `Energy`), per-medication event buttons (`No med / Took med / Wearing off / Crash` + `Took All`), 1-tap **Routines**, editable context tags, optional notes, offline PWA queueing, and a searchable daily timeline.
- **Experiments, Habits & 30-Idea Lab Deck:** Track active experiments, proven **Habits**, **Paused**, and archived interventions; pull from the built-in 30-idea Lab deck (`Effort: Low / Medium / High`) or add custom and Advisor-proposed experiments (with multimodal **Autofill** for medications and experiments).
- **Med-vs-No-Med Patterns:** Compare medication vs. non-medication baselines (including per-medication rows, post-dose curve & wear-off/crash window, and protein/caffeine splits), a configurable `14/30/60/90`-day SVG trend chart (default 30), time-of-day averages, and context tag correlations.
- **Meds, Tags & Printable Doctor Summary:** Customize context chips, promote recurring patterns from **Suggested from recent notes** with 1 tap, manage your medication/supplement list, and generate a timeframe-synced clinical **Doctor Summary**.
- **AI Advisor Sidebar:** Collapsible split-pane advisor running Python over `/workspace/focus_snapshot.json` with 1-click Apply/Undo proposal cards to manage tags, customize button bars, save Lab deck ideas, or start/update experiments.

## Details

- **Catalog key / port:** `focus` (`127.0.0.1:8130`)
- **Customization:** Profile, tags, Lab deck ideas, and medications (`./setup.sh customize apply-config`), plus `data/custom_prompt.md`.
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app focus --json`).
