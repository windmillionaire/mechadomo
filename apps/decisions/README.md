<p><img src="app/static/icon.svg" width="44" height="44" alt="Decisions icon" /></p>

# Decisions

Low-cognitive-load decision workbench designed to break mental loops and ease working-memory overload in the [Mechadomo](../../README.md) suite.

## Highlights

- **6-Step AI-Led Guided Mode (Default) + 5-Step Manual Flow:** Start with the default **Guided** 6-step flow (`Frame → Options → Priorities → Rank → Compare → Decide`) featuring tap-to-answer clarifying questions and head-to-head decisive calls, or switch to the self-driven **Manual** 5-step board (`Frame → Options → Priorities → Compare → Commit`), matched to 3-tier reversibility (`Easy / Costly / Hard to undo`).
- **Brain Dump, Worries Jar & AI Adviser Proposals:** Unload circling thoughts in Step 1, park intrusive worries, unknowns, and constraints into the **Worries Jar** (with promotion to Priorities), and let the AI Adviser draft options, priorities, scores, and per-option `+ Upside` and `+ Downside` notes via 1-click Apply/Undo proposal cards.
- **One Focused Step at a Time:** Clean sticky step rail presenting a single cognitive task beneath the decision title.
- **Pairwise Priority Check, One-Priority Scoring & Pre-Commit Safeguards:** Compare priorities two at a time to derive clean `1–5` weights without inventing percentages, score shortlisted options one priority at a time with must-have dealbreaker flags, live What-If weight sensitivity, **Gut Check**, and unified **Pre-Commit Safeguards** (`Premortem`, `Safeguard`, `Reconsider trigger`, `15-min Info Check`) on the final Decide/Commit step.
- **Commit Memo & Calibration Journal:** Commit with a 1–2 sentence rationale, one tiny first step, confidence rating, and revisit check-in date, then log 30-second Time-Capsule follow-up check-ins asking *"Did your main worry actually happen?"* to track calibration over time.

## Details

- **Catalog key / port:** `decisions` (`127.0.0.1:8170`)
- **Customization:** `data/custom_prompt.md`
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app decisions --json`).
