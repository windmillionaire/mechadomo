<p><img src="app/static/icon.svg" width="44" height="44" alt="Decisions icon" /></p>

# Decisions

Low-cognitive-load decision workbench designed to break mental loops and ease working-memory overload in the [Personal Toolbox](../../README.md) suite.

## Highlights

- **6-Step AI-Led Guided Mode (Default) + Manual Quick & Deep Flows:** Start with the default **Guided** 6-step flow (`Frame → Options → Priorities → Rank → Compare → Decide`) featuring tap-to-answer clarifying questions and head-to-head decisive calls, or switch to manual **Quick (3-step)** and **Deep (5-step)** boards matched to 3-tier reversibility (`Easy / Costly / Hard to undo`), with one-click upgrade from Quick to Deep.
- **Brain Dump, Multimodal Autofill & 6 Starter Templates:** Unload circling thoughts in text, paste emails/offers/screenshots/PDFs into **Autofill**, or start from 6 built-in templates — letting the AI Adviser draft options, priorities, and per-option `+ Upside` and `+ Downside / worry` chips via 1-click Apply/Undo proposal cards.
- **One Focused Step at a Time:** Clean step rail presenting a single cognitive task beneath a pinned 1-line decision question.
- **Pairwise Priority Check, One-Criterion Scoring & Stress-Tests:** Compare priorities two at a time to derive clean `1–5` weights without inventing percentages, then score shortlisted options one criterion at a time with dealbreaker flags, key-driver hints, **Gut-Check Flip**, and collapsible Deep-mode **Optional Stress-Tests** (`Premortem`, `10/10/10`, `15-min Info Check`).
- **Commit Memo & Calibration Journal:** Commit with a 1–2 sentence Future-Me Memo, one tiny first step, and optional pivot trigger, then log 30-second follow-up check-ins asking *"Did your main worry actually happen?"* to track calibration over time.

## Details

- **Catalog key / port:** `decisions` (`127.0.0.1:8170`)
- **Customization:** 6 built-in decision templates, plus `data/custom_prompt.md`.
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app decisions --json`).
