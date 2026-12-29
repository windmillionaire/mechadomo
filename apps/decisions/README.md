<p><img src="app/static/icon.svg" width="44" height="44" alt="Decisions icon" /></p>

# Decisions

Low-cognitive-load decision workbench designed to break mental loops and ease working-memory overload in the [Personal Toolbox](../../README.md) suite.

## Highlights

- **Brain Dump → Structured Draft:** Unload circling thoughts in one box and let the AI Adviser untangle them into options, criteria, and parked worries via 1-click Apply/Undo proposal cards.
- **Quick Mode (3 steps) & Deep Mode (5 steps):** Match effort to reversibility (Two-Way Door vs. One-Way Door), with guided mode as default and one-click promotion from Quick to Deep.
- **One Focused Step at a Time:** Clean step rail presenting a single cognitive task beneath a pinned 1-line decision question.
- **Pairwise Priority Check & One-Criterion Scoring:** Compare criteria two at a time ("Which matters more right now?") to derive clean `1–5` weights without inventing percentages, then score shortlisted options along one dimension at a time with dealbreaker flags, sensitivity drivers, and gut-check flips.
- **Worries Jar & Calibration Journal:** Park recurring "what ifs" out of working memory, commit with a 1-sentence reason, first small action, and pivot trigger, and track over time how often predicted worries actually materialize.

## Details

- **Catalog key / port:** `decisions` (`127.0.0.1:8170`)
- **Customization:** Decision templates (`./setup.sh customize`) and `data/custom_prompt.md`.
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app decisions --json`).
