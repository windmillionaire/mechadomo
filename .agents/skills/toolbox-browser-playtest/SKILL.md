---
name: toolbox-browser-playtest
description: >-
  Interactive local browser-use playtest for any Mechadomo app (or multi-app
  sweep) on isolated ephemeral sample workspaces using Antigravity's native
  browser subagent (built-in browser or /browser) rather than Playwright. Use
  whenever the user asks to click around, playtest, browse, visually review, or
  spot ugliness, inconsistencies, and UX bugs across desktop and mobile
  surfaces and deliver a screenshot-backed issue report artifact.
---

# Mechadomo — Local Browser-Use Playtest & Visual Issue Report

Drives one or more Mechadomo apps interactively on isolated `--ephemeral --sample` instances using **Antigravity's native browser use** (the Antigravity App built-in browser, or `/browser` via Chrome DevTools MCP in local CLI/IDE) — **not Playwright**. Exercises most user-facing surfaces on both **Desktop** and **Mobile**, spots visual ugliness, cross-surface inconsistencies, and clunky or broken interactions, and produces a concise screenshot-backed Markdown **Issue Report artifact** (no HTML/CSS mockups or Review Board).

Pair with [`.agents/skills/toolbox-ux/SKILL.md`](../toolbox-ux/SKILL.md) to evaluate consistency against Mechadomo's Editorial Jewel design system.

## When to Use This Skill vs. `toolbox-ux-audit`

- **Use `toolbox-browser-playtest`** (this skill) when running locally with browser use and the user wants you to click through real surfaces on desktop + mobile, call out ugliness/inconsistencies/bugs, and write a visual issue report artifact (with optional brief suggestions).
- **Use `toolbox-ux-audit`** on headless servers without a browser or when the user specifically wants batch Playwright telemetry, rendered Editorial Jewel HTML/CSS before/after mockups, and an interactive `file://` Review Board.

## Hard Rules

1. **Native browser use only — never Playwright:** Interact with the app through Antigravity's built-in browser or `/browser`. If running on a headless/SSH machine with no browser backend available, tell the user plainly instead of silently switching to Playwright.
2. **Playtest pass touches zero tracked repo files:** Write screenshots and the report artifact strictly inside `<appDataDir>/brain/<conversation-id>/`. Do not edit repo code or `apps/*/data/` during the playtest pass unless the user later asks you to fix findings.
3. **Zero external LLM/API spend:** Boot with `./setup.sh dev <app> --ephemeral --sample --port <port>`. Inspect the AI Advisor drawer in its idle/starter state (open, resize, check starter chips/input/layout, close) — never submit live AI prompts.
4. **Always stop background dev servers:** Kill every ephemeral server task before finishing your reply.
5. **Localhost allowlist note:** If browser actuation pauses for approval on `127.0.0.1` / `localhost`, let the user approve it (and remind them once that adding bare `localhost` and `127.0.0.1` under **Settings → Browser → Browser Actuation Rules → Execute URLs** avoids per-port prompts).

## Playtest Workflow

### 1. Quick Surface Inventory
Before opening the browser, briefly scan `apps/<app-dir>/app/static/index.html` (and route/tab definitions in `app.js` / `js/` plus scenarios in `sample_data.py`) so you know what surfaces exist and don't miss secondary tabs, sub-views, or dialogs:
- Primary tabs / navigation sections and sub-tabs
- Filter bars, search inputs, sort controls, and view toggles
- Detail drawers, item cards, row overflow menus, and drill-down views
- Create / edit forms and modals (safe to submit/cancel against the ephemeral DB)
- Shared chassis surfaces: Suite Switcher (`⊞`), Unified Settings (`⊞ → Settings`), Sample Workspace banner (`<tb-sample-banner>`), and AI Advisor drawer (idle state)
- Empty state (via the Sample Workspace banner scenario picker)

### 2. Launch Ephemeral Sample Server
Pick a free loopback port (e.g., `8199` or any unused port in `8190–8290`) and start the app in the background (`IsDaemon: true`):

```bash
./setup.sh dev <app> --ephemeral --sample --port 8199
```

- `--ephemeral` isolates storage in a temporary directory and never touches production `data/` or `.env`.
- `--sample` auto-provisions the virtual `+sample` user and seeds the app's default sample scenario on the very first browser request — zero login or setup clicks required (works across all apps with `SampleWorkspaceProvider`; pass `--sample-role admin` if you also want to inspect admin-only panels).
- Missing `apps/<app-dir>/.venv` environments are bootstrapped automatically on fresh clones.
- Wait until `http://127.0.0.1:8199/healthz` responds with `200 OK` before opening the browser.

### 3. Click Through Surfaces on Both Desktop & Mobile

Work through **most surfaces** from your inventory across both viewports — don't stop at the landing tab:

1. **Desktop pass (`~1440×900`):**
   - Open `http://127.0.0.1:<port>` and confirm the app lands in Sample Workspace (`<tb-sample-banner>` visible, populated data loaded).
   - Visit each primary tab and sub-view, open representative detail panels/cards, trigger filters/sorting/search, open 2–3 create/edit forms (try actually adding/editing an item in the ephemeral DB to check live feedback, toasts, and state updates), inspect the Advisor drawer (idle), Suite Switcher (`⊞`), and Unified Settings.
   - Optionally switch the Sample Workspace banner to **Empty state** (or an alternate scenario if the app offers one) on 1–2 views to inspect empty-state polish, then switch back.
2. **Mobile pass (`~390×844`):**
   - Resize to mobile width and revisit the primary tabs, topbar/navigation, dense tables/charts/cards, forms, modals, Suite Switcher, Unified Settings, and Advisor drawer.
   - Scroll horizontally and vertically to catch hidden overflow, clipped labels, awkward wrapping, cramped tap targets, overlapping header elements, and modals/popovers that clip off-screen or feel awkward to dismiss.
3. **Dark mode spot-check (quick):**
   - Open **Unified Settings (`⊞ → Settings`) → Appearance → Dark** and spot-check 2–3 key/dense views on mobile and desktop for low-contrast text, harsh borders, unstyled native controls, or jarring colors (then switch back to Light/System if desired).
4. **Multi-app playtests:**
   - In **Antigravity App** (built-in browser), you may start 2–3 ephemeral apps on distinct ports and delegate parallel browser subagents (each gets its own isolated tab).
   - In local **CLI / IDE** (`/browser`), test one app at a time since Chrome DevTools MCP shares a single Chrome connection.

#### What to Look For (Be Candid)
Act like a sharp, opinionated product designer and real user — skip trivial nitpicks, but call out anything genuinely ugly, inconsistent, or broken:
- **Ugliness & visual friction:** awkward alignment or spacing, cramped or oddly stretched cards, cluttered toolbars, ugly line breaks / premature truncation, awkward dead whitespace, raw unstyled inputs/scrollbars, dense/unreadable tables or charts, washed-out contrast or jarring visual weight.
- **Inconsistencies:** visual or behavioral drift between tabs/cards/modals within the same app, awkward desktop-vs-mobile parity gaps, or violations of [`toolbox-ux`](../toolbox-ux/SKILL.md) (topbar rhythm, button hierarchy, dialog chrome, chip/badge treatments, `<tb-icon>` consistency).
- **Broken or clunky UX & runtime errors:** unresponsive controls, double-click quirks, confusing empty/loading states, stuck modals/focus, console errors, and failed network requests (`4xx`/`5xx`).

#### Capturing Evidence
- Capture a clear screenshot for every real finding you plan to report.
- Save or copy every screenshot file into `<appDataDir>/brain/<conversation-id>/` (for example `<appDataDir>/brain/<conversation-id>/playtest_<app>_<slug>.png`) so it embeds cleanly in the Markdown artifact.
- When an issue is clearest in comparison (e.g., Desktop vs. Mobile, or Light vs. Dark, or before/after clicking a control), capture both frames and pair them in a ````carousel`.

### 4. Clean Up & Write the Issue Report Artifact

1. **Stop the background dev server task(s)** via `manage_task` (`kill`).
2. **Write a user-facing artifact** at `<appDataDir>/brain/<conversation-id>/playtest_<slug>_report.md`:
   - **Header & Summary:** app(s) tested, desktop + mobile viewports checked, dark mode check, console/network error count, and a candid 2–3 sentence overall impression.
   - **Findings grouped by impact** (omit any empty group; number findings `1..N` for easy follow-up):
     - **Broken / Blocking** — broken flows, dead controls, unreadable overlays, console/5xx errors
     - **Ugly / Visually Awkward** — layout awkwardness, visual clutter, spacing/alignment eyesores, poor dark-mode contrast
     - **Inconsistent** — cross-tab, desktop-vs-mobile, or design-system mismatches
     - **Minor Polish** — small rough edges worth tidying up (keep brief)
   - **Each finding includes:**
     - **Where:** exact tab/view/modal + viewport (`Mobile 390px`, `Desktop 1440px`, or `Both`) + theme if dark-only
     - **Embedded screenshot** showing the exact issue (or a ````carousel` for paired views)
     - **What's wrong:** plain, concrete explanation of what looks ugly, inconsistent, or broken
     - **Suggestion *(optional, 1–2 sentences)*:** a short directional idea — **do not** build HTML/CSS mockups, Review Boards, or code patches during the playtest pass
   - **Surfaces Visited & Runtime Health:** compact checklist of tabs/modals/states checked on Desktop and Mobile, plus any console errors or failed HTTP requests observed.
3. **Final chat reply:** Point the user directly to the artifact (do not re-summarize every finding in chat) and ask which numbered items—if any—they want you to tackle next.

## Follow-Up Fixes (Only When Asked)

If the user asks to fix specific findings from the report:
1. Implement the requested fixes following [`toolbox-ux`](../toolbox-ux/SKILL.md) and `modern-web-guidance`.
2. Run `./setup.sh test --app <key> --json` (and `packages/toolbox-core` tests if shared UI changed).
3. Optionally spin up `./setup.sh dev <app> --ephemeral --sample --port <port>` briefly to re-verify the fixed screens in the browser, stop the dev server, and report back.
