# Archived Focus Lab Clinical Pharmacokinetics & Prescriber Features

Preserved on `main` at commit `ee8e1b8` prior to the `habits-redesign` refocus.

## Why these features were retired from Habits (formerly Focus Lab)

Focus Lab originally combined two distinct tools:
1. A **clinical stimulant pharmacokinetics & titration tracker** (post-dose curves, wear-off/crash markers, dose-era separation, and a one-page prescriber flowsheet).
2. A **lightweight self-experimentation and habit loop** ("pick something you want to improve, try small experiments, keep what works").

In practice, clinical medication management (regimens, dose history, vitals, labs, and Doctor Summaries) belongs in **Health Tracker**, while **Habits** works best as a calm, generalized N-of-1 experimentation workspace (Focus, Sleep, Energy, or custom goals) where a medication or supplement can simply be tracked as a timed lever without dedicated PK charts.

## Retired components (recoverable from `git show ee8e1b8:...`)

- **Today's Day-Arc & Personal Dose Ribbon** (`charts.js` `renderDayArcRibbon`, `log_timeline.js`): Waking-day 6 AM–10 PM SVG plotting intraday Focus/Mood/Energy, bottom-rail medication dots, observed post-dose peak band, typical wear-off/crash drop band, and click-to-backfill hour slots.
- **Post-Dose Response Curve & Crash-Window Fingerprint** (`analytics.py` `post_dose_curve`/`crash_fingerprint`, `charts.js` `renderPostDoseChart`): 2-hour post-dose buckets (`0–2h` through `10h+`) pairing timestamped ratings and `wearing_off`/`crash` events against prior `took_med` instants (including cross-midnight lookback).
- **Titration Milestones, Dose-Era Breakdown & Before/After ±7d/±14d** (`db/tags_meds.py`, `analytics.py` `dose_eras`/`titration_comparisons`): Preserved historical dose labels (e.g. `20mg` vs `30mg`) separately from adherence groupings, plotted milestone pins on the 30-day trend, and compared ±7d/±14d windows across ratings, drop counts, and average hours-to-drop.
- **Multi-Medication Filter, Daily Combinations & Adherence Strips** (`analytics.py` `filter_med_id`/`combinations`/`by_medication`, `patterns.js`): Scoped Patterns analytics per medication via `/api/dashboard?med_id=...` and rendered 30-day adherence strips.
- **One-Page Visual Clinical Flowsheet** (`charts.js` `renderClinicalSmallMultiples`/`renderCompactPostDoseChart`, `patterns.js` `renderClinicalFlowsheet`, `routes/reports.py`): Powsner-Tufte synchronized small-multiples SVG aligning daily ratings, medication/habit barcodes, titration markers, compact post-dose curve, comparison table, and printable visit questions.
- **Static 40-Item ADHD Experiment Deck** (`app/catalog.py`): Hardcoded ADHD-specific experiment cards, replaced by compact per-preset starter decks plus AI-generated experiment ideas persisted in `catalog_ideas`.
