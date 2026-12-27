# Decisions

A private, low-cognitive-load Personal Toolbox web app designed to break mental loops and ease working-memory overload when making decisions.

## Features

- **Brain Dump → Structured Draft:** Unload circling thoughts in one box and let the AI Adviser untangle them into options, criteria, and parked worries with 1-click proposals.
- **Quick Mode (3 steps) & Deep Mode (5 steps):** Match effort to reversibility (Two-Way Door vs. One-Way Door), with one-click promotion from Quick to Deep.
- **One Step at a Time:** Clean step rail showing one focused cognitive task at a time beneath a pinned 1-line decision question.
- **Pairwise Priority Helper:** Compare criteria two at a time ("Which matters more right now?") to compute clean `1–5` weights automatically without inventing arbitrary percentages.
- **One-Criterion-at-a-Time Scoring + Gut-Check Flip:** Score shortlisted options along one dimension at a time (or view the compact overview matrix), flag dealbreakers, see sensitivity drivers, and run quick intuition checks.
- **Worries Jar (Parking Lot):** Park recurring "what ifs" and unknowns so they stop hijacking working memory.
- **Commit & Calibration Journal:** Record a 1-sentence reason, first small action, pivot trigger, and revisit date — then track over time how often predicted worries actually materialize.

## Local Development

```bash
./setup.sh dev decisions --ephemeral
./setup.sh test --app decisions --json
```
