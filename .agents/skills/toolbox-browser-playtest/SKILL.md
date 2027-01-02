---
name: toolbox-browser-playtest
description: >-
  Deep interactive local browser-use playtest for any Mechadomo app or full
  suite sweep on isolated ephemeral sample workspaces using Antigravity's native
  browser subagent (built-in browser or /browser) rather than Playwright. Dark
  mode first (with Light mode spot-checks), depth over speed, staged waves for
  full-suite cross-app inconsistency detection, and a screenshot-backed visual
  issue report artifact.
---

# Mechadomo — Local Browser-Use Playtest & Visual Issue Report

Drives one or more Mechadomo apps — up to the entire suite — interactively on isolated `--ephemeral --sample` instances using **Antigravity's native browser use** (the Antigravity App built-in browser, or `/browser` via Chrome DevTools MCP in local CLI/IDE) — **not Playwright**. Prioritizes **depth over speed** in **Dark mode first** (with Light mode spot-checks) across both **Desktop** and **Mobile**, actively uses real forms/filters/menus, catches cross-app inconsistencies and general visual ugliness, and delivers a screenshot-backed Markdown **Issue Report artifact** (no HTML/CSS mockups or Review Board).

Pair with [`.agents/skills/toolbox-ux/SKILL.md`](../toolbox-ux/SKILL.md) to evaluate consistency against Mechadomo's Editorial Jewel design system.

## When to Use This Skill vs. `toolbox-ux-audit`

- **Use `toolbox-browser-playtest`** (this skill) when running locally with browser use and the user wants deep interactive clicking across desktop + mobile (Dark mode primary, Light spot-checks), cross-app inconsistency detection, and a candid screenshot-backed issue report artifact (with optional brief suggestions).
- **Use `toolbox-ux-audit`** on headless servers without a browser or when the user specifically wants batch Playwright telemetry, rendered Editorial Jewel HTML/CSS before/after mockups, and an interactive `file://` Review Board.

## Hard Rules

1. **Native browser use only — never Playwright:** Interact with apps through Antigravity's built-in browser or `/browser`. If running on a headless/SSH machine with no browser backend available, tell the user plainly instead of silently switching to Playwright.
2. **Playtest pass touches zero tracked repo files:** Write scratch notes, screenshots, and the final report artifact strictly inside `<appDataDir>/brain/<conversation-id>/`. Do not edit repo code or `apps/*/data/` during the playtest pass unless the user later asks you to fix findings.
3. **Zero external LLM/API spend:** Boot every app with `./setup.sh dev <app> --ephemeral --sample --port <port>`. Inspect the AI Advisor drawer in its idle/starter state (open, resize split pane on desktop, open/close mobile sheet, inspect starter chips/input/buttons, close) — never submit live AI prompts.
4. **Always stop background dev servers:** Kill every wave's ephemeral dev server task(s) before starting the next wave and before finishing your reply.
5. **Theme behavior:** Mechadomo apps follow CSS `prefers-color-scheme` + `light-dark(...)` (there is no in-app Appearance toggle in Unified Settings). Run the full pass in **Dark mode** (inheriting OS/App Dark mode, or emulating `prefers-color-scheme: dark` when the browser tool supports it). Spot-check **Light mode** on 2–3 key views when color-scheme emulation is available; if the active browser backend cannot emulate `prefers-color-scheme: light`, note that clearly in the report rather than stalling the run.
6. **Localhost allowlist note:** If browser actuation pauses for approval on `127.0.0.1` / `localhost`, let the user approve it (and remind them once that adding bare `localhost` and `127.0.0.1` under **Settings → Browser → Browser Actuation Rules → Execute URLs** avoids per-port prompts).

## Single-App vs. Full-Suite Orchestration

- **1 app:** Launch `./setup.sh dev <app> --ephemeral --sample --port 8191`, run the deep Desktop Dark + Mobile Dark + Light spot-check pass, stop the server, and write `playtest_<app>_report.md`.
- **Multiple apps or full-suite sweep (recommended: waves of 2–3 apps):**
  - **Do not** launch all 14 apps simultaneously (wastes RAM/ports and crowds browser tabs).
  - Read `catalog.json` (plus optional `catalog.local.json`) and partition the target apps into **waves of 2–3 apps** on Antigravity App's built-in browser (or **1 app at a time** in local CLI/IDE `/browser`, since Chrome DevTools MCP shares a single Chrome connection).
  - Group waves so apps with similar interaction patterns are easy to cross-check (or simply walk catalog order):
    - Example thematic grouping for a full sweep:
      1. *Daily & Tracking:* `spending`, `habits`, `health`
      2. *Planning & Wealth:* `portfolio`, `giving`, `decisions`
      3. *Scheduling & Logistics:* `schedule`, `travel`, `radar`
      4. *Learning & Knowledge:* `study`, `learn`, `language`
      5. *Collections & Recall (+ any `apps-local/`):* `picks`, `memory` *(+ local apps)*
  - For each wave:
    1. Start 2–3 ephemeral `--sample` servers on distinct loopback ports (e.g., `8191`, `8192`, `8193`) and verify `/healthz` → `200` for each.
    2. Spawn one `browser` subagent per app in the wave with the full deep checklist below, writing structured findings and screenshot paths to `<appDataDir>/brain/<conversation-id>/scratch/playtest/<app>/findings.md` (and saving screenshots into `<appDataDir>/brain/<conversation-id>/playtest_<app>_*.png` so they embed directly in the final artifact).
    3. Kill all dev server tasks from that wave before launching the next wave.
  - **Resumability:** Before starting a wave, check whether `scratch/playtest/<app>/findings.md` already exists so an interrupted full-suite sweep can resume cleanly without redoing finished apps.
  - **Cross-App Synthesis Pass (after all waves complete):** Visually inspect the standardized anchor screenshots **side by side across apps** (using `read_file` with `ImageOptions: {"MediaResolution": "high"}`) and synthesize a dedicated **Cross-App Inconsistencies** section at the top of one combined artifact (`playtest_suite_report.md`).

## Per-App Deep Playtest Workflow (Depth Over Speed)

### 1. Surface Inventory
Briefly scan `apps/<app-dir>/app/static/index.html` (and tab/view definitions in `app.js` / `js/` plus scenarios in `sample_data.py`) to build a concrete checklist of every surface so nothing gets skipped:
- Every primary tab, secondary sub-tab, and view mode toggle
- Filter bars, search inputs, sort headers, date/range pickers, and chip rails
- Item cards, dense tables/charts, inline drawers, detail modals, and `...` overflow menus
- Create / edit / archive / delete flows (safe to execute against the ephemeral DB!)
- Shared chassis surfaces: Topbar, Suite Switcher (`⊞`), Unified Settings (`⊞ → Settings`), Keyboard Shortcuts (`?`), Sample Workspace banner (`<tb-sample-banner>`), and AI Advisor drawer (idle state)
- Empty state (and alternate sample scenarios or `member` vs. `admin` role views via `<tb-sample-banner>`)

### 2. Launch Ephemeral Sample Server
Start the app in the background (`IsDaemon: true`):

```bash
./setup.sh dev <app> --ephemeral --sample --port <port>
```

- `--ephemeral` isolates storage in a temp directory (zero impact on prod `data/` or `.env`).
- `--sample` auto-provisions `dev+sample@example.com` and seeds the default sample scenario on the very first browser request — zero login clicks required.
- Missing `apps/<app-dir>/.venv` environments are bootstrapped automatically on fresh clones.
- Wait until `GET http://127.0.0.1:<port>/healthz` returns `200`.

### 3. Deep Interactive Pass — Dark Mode Primary, Light Spot-Check

Take your time and genuinely **use** the app rather than skimming screenshots:

1. **Desktop Dark (`~1440×900`, primary):**
   - Open `http://127.0.0.1:<port>` and verify Dark mode + Sample Workspace banner + populated data.
   - Walk **every** primary tab and sub-view in your inventory.
   - Actively interact: trigger filters/search/sorting, open item detail views/inline drawers, open `...` overflow menus, open and **submit** at least 1–2 create/edit forms (and test cancel/validation/toasts/live list refresh/undo), open `?` Keyboard Shortcuts, open Suite Switcher (`⊞`), open Unified Settings (`⊞ → Settings`), and open/resize/close the AI Advisor drawer (idle state only — no live AI turns).
   - Use `<tb-sample-banner>` to switch to **Empty state** on 1–2 main views (and any alternate scenario like `student`, plus toggle **Admin** role if the app exposes admin controls), then switch back to the default scenario (`rich`).
2. **Mobile Dark (`~390×844`, primary):**
   - Resize to mobile width and revisit **all** primary tabs, topbar/navigation, dense tables/charts/cards, filter rails, overflow menus, create/edit forms, Suite Switcher, Unified Settings, Sample Workspace banner, and Advisor drawer sheet.
   - Scroll horizontally and vertically on every view to catch hidden horizontal overflow, clipped labels, cramped or overlapping tap targets, awkward chip/button wrapping, and modals or popovers that clip off-screen or feel awkward to dismiss.
3. **Light Mode Spot-Check:**
   - When the browser backend supports emulating `prefers-color-scheme: light`, spot-check 2–3 dense/hero surfaces on Desktop and Mobile for washed-out accents, faint borders, invisible hover states, or mismatched surface contrast (then return to Dark mode).
   - If the active browser backend cannot emulate Light mode, record `Light mode spot-check: not emulated (built-in browser follows OS Dark theme)` in the report instead of blocking.

#### What to Look For (Candid Visual & UX Eye)
Skip trivial nitpicks, but call out anything genuinely ugly, inconsistent, or broken:
- **Cross-app drift & inconsistencies:** topbar height/density, tab bar style, card padding/borders, `.tb-card-actions` footer alignment, `...` overflow menu behavior, button hierarchy, dialog chrome, chip/badge shapes, dark-mode surface elevation, mobile navigation patterns, and adherence to [`toolbox-ux`](../toolbox-ux/SKILL.md).
- **Ugliness & visual friction:** awkward spacing/alignment, cramped or weirdly stretched cards, cluttered toolbars, ugly line breaks or premature ellipsis, dead whitespace, raw unstyled inputs/scrollbars, unreadable charts/tables, low-contrast muted text or harsh borders in Dark mode.
- **Broken or clunky interactions & runtime errors:** dead/flaky controls, double-click quirks, broken validation/toasts, stuck modals/focus, empty-state neglect, console errors, and failed HTTP requests (`4xx`/`5xx`).

#### Required Screenshots (Save Directly into Artifact Dir)
Save every screenshot into `<appDataDir>/brain/<conversation-id>/` using predictable names so they embed cleanly and enable cross-app comparison:
- **Standardized anchor shots** (always capture for cross-app comparison, even if clean):
  - `playtest_<app>_desktop_dark_home.png`
  - `playtest_<app>_mobile_dark_home.png`
  - `playtest_<app>_desktop_dark_modal.png` (representative create/edit dialog or Unified Settings)
  - `playtest_<app>_desktop_dark_empty.png` (Empty state via Sample Workspace banner)
- **Issue-specific shots** (capture for every real finding you report):
  - `playtest_<app>_issue_<slug>.png` (pair Desktop vs. Mobile or Dark vs. Light in a ````carousel` when the comparison makes the issue obvious).

### 4. Clean Up & Write the Issue Report Artifact

1. **Ensure every background dev server task is killed** via `manage_task` (`kill`).
2. **For multi-app / full-suite sweeps, run the Cross-App Synthesis Pass:**
   - Visually compare the saved `playtest_*_desktop_dark_home.png`, `playtest_*_mobile_dark_home.png`, `playtest_*_desktop_dark_modal.png`, and `playtest_*_desktop_dark_empty.png` screenshots across apps using `read_file` (`MediaResolution: "high"`), alongside each app's `scratch/playtest/<app>/findings.md`.
   - Call out concrete cross-app inconsistencies backed by side-by-side ````carousel` slides!
3. **Write one user-facing artifact** (`playtest_<app>_report.md` for a single app, or `playtest_suite_report.md` for a multi-app / full-suite sweep) in `<appDataDir>/brain/<conversation-id>/`:
   - **Summary:** apps tested, primary Dark Desktop + Mobile coverage, Light spot-check status, total console/HTTP errors, and a candid 3–4 sentence take.
   - **Cross-App Inconsistencies *(for multi-app / full-suite sweeps)*:** numbered `X1..Xk`, grouped by shared UI surface, with ````carousel` screenshots comparing affected apps side by side, plain description of the mismatch, and an optional 1–2 sentence suggestion for standardizing.
   - **Findings (per app for sweeps, or flat for single app):** numbered `1..N`, grouped by impact (omit empty groups):
     - **Broken / Blocking** — broken flows, dead controls, unusable overlays, console/5xx errors
     - **Ugly / Visually Awkward** — layout awkwardness, visual clutter, dark-mode contrast/border eyesores, awkward spacing/wrapping
     - **Inconsistent** — cross-tab, desktop-vs-mobile, or `toolbox-ux` design-system drift
     - **Minor Polish** — small rough edges worth tidying up (keep brief)
     - Every finding shows: **Where** (surface + viewport + theme), **embedded screenshot(s)** showing the issue, **What's wrong** (candid plain language), and an **optional 1–2 sentence suggestion** — **no** HTML/CSS mockups, **no** Review Board, **no** code changes.
   - **Coverage Matrix & Runtime Health:** compact table of apps/surfaces visited on Desktop Dark, Mobile Dark, Empty state, interactive CRUD/forms, Light spot-check, plus every console error or failed network request observed.
4. **Final chat reply:** Point the user directly to the artifact without re-summarizing all findings, and ask which numbered items (or cross-app patterns) they want tackled first.

## Follow-Up Fixes (Only When Asked)

If the user asks to fix specific findings from the report:
1. Implement the requested fixes following [`toolbox-ux`](../toolbox-ux/SKILL.md) and `modern-web-guidance` (shared `packages/toolbox-core` fixes first for cross-app patterns).
2. Run `./setup.sh test --app <key> --json` (plus `toolbox-core` tests when shared UI changes).
3. Optionally boot `./setup.sh dev <app> --ephemeral --sample --port <port>` briefly to re-verify the fixed screens live in the browser, stop the dev server, and report back.
