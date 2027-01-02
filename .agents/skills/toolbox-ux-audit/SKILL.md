---
name: toolbox-ux-audit
description: >-
  End-to-end Playwright visual UX audit, HTML/CSS Editorial Jewel solution mockup
  renderer, and standalone interactive Review Board workflow for any Mechadomo
  app (single app or multi-app suite). Use whenever the user asks to audit an
  app's mobile/desktop UI/UX, inspect screens with sample data, generate visual
  before/after redesign options, build a review board to pick options/tweaks, or
  implement an exported UX audit spec.
---

# Mechadomo — Playwright Visual UX Audit & Review Board

Audits one or more Mechadomo apps on isolated `--ephemeral` sample instances across Mobile (`390×844`, 2x DPR, touch), Desktop (`1440×900`), and Mobile Dark Mode, then renders pixel-honest Editorial Jewel HTML/CSS solution mockups in headless Chromium and packages them into a standalone `file://` interactive Review Board that exports a Wave 1 / Wave 2 Markdown implementation spec.

Always pair with [`.agents/skills/toolbox-ux/SKILL.md`](../toolbox-ux/SKILL.md) (design contract) and `modern-web-guidance` when proposing or implementing fixes.

## Hard Rules

1. **Audit pass touches zero tracked repo files:** Write all captures, screenshots, mockups, JSON files, and the Review Board strictly inside the conversation's scratch directory (e.g. `<appDataDir>/brain/<conversation-id>/scratch/ux-audit/`). Never modify `apps/*/data/` or tracked files during the audit pass.
2. **Real HTML/CSS mockups, never AI image generation:** Render every solution option in headless Chromium via [`scripts/render_mockups.py`](./scripts/render_mockups.py) using real `/_toolbox/ui/*` CSS tokens, `<tb-icon>` glyphs, and the app's Editorial Jewel accent so mobile `390px` fit and `>=44px` tap targets are provably honest.
3. **Zero external LLM/API spend during capture:** Use each app's built-in `sample_workspace` (`"rich"` scenario) via `./setup.sh dev <app> --ephemeral`. Capture AI Advisor drawers in their starter/idle state (or with deterministic fixtures) rather than sending live model turns.
4. **Never ask the user to run `./setup.sh dev`:** Ephemeral dev servers are strictly for headless Playwright automation inside this workflow.

## Prerequisites: Scratch Playwright Environment

Check for a working Playwright Python environment (or create one once in `<SCRATCH>/.venv` — never inside tracked repo dirs):

```bash
SCRATCH="<conversation-scratch-dir>/ux-audit"
SKILL_SCRIPTS=".agents/skills/toolbox-ux-audit/scripts"
mkdir -p "$SCRATCH"

# Create lightweight Playwright venv if needed (reuses cached ~/.cache/ms-playwright Chromium)
if [ ! -x "$SCRATCH/.venv/bin/python" ]; then
  uv venv --python 3.12 "$SCRATCH/.venv"
  uv pip install --python "$SCRATCH/.venv/bin/python" playwright
fi
# Only install Chromium if none is cached under ~/.cache/ms-playwright
if ! ls "$HOME"/.cache/ms-playwright/chromium-*/chrome-linux*/chrome >/dev/null 2>&1; then
  "$SCRATCH/.venv/bin/playwright" install chromium
fi
```

`scripts/harness.py` automatically resolves the repo root (`catalog.json`) and prefers the newest cached Chromium under `~/.cache/ms-playwright` (override with `PLAYWRIGHT_CHROMIUM_EXECUTABLE` if needed).

## Orchestration Strategy

- **1 app:** Delegate to a single `self` subagent (`invoke_subagent`) to run Stages 1–4 end-to-end, then write a concise visual summary artifact with before/after carousels and a clickable link to `board/review-board.html`.
- **Multiple apps:** Use `run_workflow` with `asyncio.Semaphore(4)` to cap concurrent Chromium + ephemeral uvicorn servers, running Stages 1–3 per app in parallel, followed by a synthesis agent that identifies shared `packages/toolbox-core` patterns (`shared_patterns.json`) and builds one combined Review Board in Stage 4.

## 4-Stage Audit Pipeline

### Stage 1: Code-Aware Reconnaissance & Playwright Capture
1. Inspect `apps/<app>/app/static/{index.html,styles.css,app.js,js/**}` and `sample_data.py` to enumerate all tabs, detail views, dense tables/charts/boards, advisor drawers, and key modals.
2. Write `$SCRATCH/capture_<key>.py` importing `CaptureSession, run_app_capture` from `harness` (see [references/proposal_schema.md](./references/proposal_schema.md) for the exact template).
   - Use `s.click_safe(locator, label)` so click interceptions are logged in `notes` instead of aborting the capture.
   - Capture every major tab, dense workbench/drill-down, open Advisor drawer, 2–3 key modals (including Unified Settings via `#suite-menu`), plus a `dark_fn` mobile dark-mode pass on 2–4 key views.
3. Execute:
   ```bash
   PYTHONPATH="$SKILL_SCRIPTS:$SCRATCH" "$SCRATCH/.venv/bin/python" "$SCRATCH/capture_<key>.py"
   ```
4. Inspect `$SCRATCH/capture_<key>.json`: confirm all screens rendered with rich sample data (`notes=""` / zero missed selectors) and record any runtime HTTP 500s or console errors. Fix broken selectors and re-run once if needed.

### Stage 2: Multimodal Visual Critique & Proposal Design
1. Read `$SCRATCH/capture_<key>.json` DOM telemetry (`docOverflowX`, `protrudingCount`, `smallTouchTargetCount`, `smallFontInputs`, `clippedCount`, `topbar.overlaps`, `openDialog`, `hScrollContainers`, `console_errors`, `failed_requests`).
2. Visually inspect captured PNGs in `$SCRATCH/screenshots/<key>/` with `read_file` (`ImageOptions: {"MediaResolution": "high"}` for mobile and dense views; compare light, dark, and desktop).
3. Select the **4–6 highest-leverage findings** (`P0` broken/clipped/unclickable → `P1` cramped/sub-44px/hierarchy → `P2` polish). Skip trivial nitpicks.
4. Apply the layout preference ladder:
   - **Preferred (`mobile-redesign`):** Clean thumb-friendly mobile layout (segmented sub-views, stacked cards, `44px` tap targets, horizontal scroll rails, bottom-sheet disclosures).
   - **Middle ground (`summary-plus-desktop`):** Clean mobile read/quick-action brief + desktop handoff cue for heavy multi-column editing.
   - **Last resort (`desktop-only`):** Calm Editorial Jewel desktop-recommended notice only when a dense workbench genuinely cannot fit `390px`.
5. For every finding, author **2 distinct Options (`A` recommended, `B` alternative)** and write `$SCRATCH/proposals_<key>.json` following [references/proposal_schema.md](./references/proposal_schema.md).

### Stage 3: Render & Self-Verify Solution Mockups
1. Render all HTML/CSS mockups in headless Chromium with real Mechadomo tokens and app CSS:
   ```bash
   PYTHONPATH="$SKILL_SCRIPTS" "$SCRATCH/.venv/bin/python" "$SKILL_SCRIPTS/render_mockups.py" \
     --out-dir "$SCRATCH" "$SCRATCH/proposals_<key>.json"
   ```
2. Inspect `mockup_telemetry` in `$SCRATCH/proposals_<key>.rendered.json` AND visually inspect the rendered PNGs via `read_file`.
3. Every mockup MUST achieve `docOverflowX == 0`, `protrudingCount == 0`, `smallTouchTargetCount == 0`, and `clippedCount == 0`. Repair any failing mockup in `proposals_<key>.json` and re-run `render_mockups.py` (up to 2 repair passes) until 100% clean.

### Stage 4: Build & Verify Interactive Review Board
1. Write `$SCRATCH/shared_patterns.json` as a JSON array of `{"title": "...", "detail": "..."}` objects for any shared `packages/toolbox-core` root causes (or `[]` if none).
2. Compile the standalone `file://` Review Board:
   ```bash
   "$SCRATCH/.venv/bin/python" "$SKILL_SCRIPTS/build_board.py" \
     --scratch-dir "$SCRATCH" \
     --apps <key1> [key2 ...] \
     --board-subdir board \
     --storage-key "mechadomo-ux-audit-<slug>-v1" \
     --title "Mechadomo UX Audit — <Title>" \
     --shared-file shared_patterns.json
   ```
3. Verify `$SCRATCH/board/review-board.html` in headless Chromium over `file://`:
   - Scroll through so all images load; confirm `broken == 0` and `console_errors == 0`.
   - Test selecting an option, entering a tweak note, and clicking **Preview Spec** to verify Markdown export; reset choices and save `$SCRATCH/board_preview.png`.
4. Create a user-facing summary artifact (`ux_audit_<slug>_summary.md`) with a link to `board/review-board.html`, embedded `board_preview.png`, before/after ````carousel` comparisons, finding table, and any backend/runtime bugs uncovered during capture.

## Implementing an Approved Spec (Wave 1 / Wave 2 Handoff)

When the user returns their exported Markdown spec from the Review Board:
1. **Wave 1 (`packages/toolbox-core` first):** Implement all approved `toolbox-core` findings and run `./setup.sh test --skip-root --json` (plus `tsc`).
2. **Wave 2 (per-app changes):** Implement each app's approved options + user tweak notes (in parallel workers when touching multiple apps), run `./setup.sh test --app <key> --json` and `tsc`, and re-run `capture_<key>.py` with `UX_AUDIT_OUT_DIR="$SCRATCH/after-captures"` to verify real before vs. after screenshots and zero telemetry regressions.
3. Ask briefly if the user wants the affected live service(s) reloaded via `./setup.sh reload --app <key> --json`.
