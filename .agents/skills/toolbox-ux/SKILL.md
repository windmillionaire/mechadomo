---
name: toolbox-ux
description: >-
  Canonical UI/UX, design token, split-pane, streaming, and accessibility
  contract for all Personal Toolbox web apps (registered in `catalog.json` +
  optional `catalog.local.json`, plus Wake Portal) and any future scaffolded
  Toolbox app. Use whenever creating, updating, styling, refactoring, or
  auditing any Toolbox app so theme tokens, the catalog-driven allowlist-aware
  suite switcher, AI advisor/studio drawers, zero-leak proposal streaming,
  dialogs/toasts, charts/tables, and global rules stay in sync.
---

# Personal Toolbox UI/UX Contract

Companion to `toolbox-hosting` (infrastructure/auth/allowlists). Always check modern web API best practices when writing HTML, CSS, or client-side JS.

## 1. Design Tokens, Theme Policy & Editorial Jewel Registry

**Theme policy:** **OS `prefers-color-scheme` ONLY.** Never add manual light/dark toggle buttons, `data-theme` selectors, or `localStorage` theme keys.

- **Mandatory `<head>` tags** (before stylesheets):
  ```html
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="color-scheme" content="light dark">
  <meta name="theme-color" content="#f8f7f4" media="(prefers-color-scheme: light)">
  <meta name="theme-color" content="#131518" media="(prefers-color-scheme: dark)">
  ```
- **`:root` cascade:** Declare `color-scheme: light dark` on `:root` (never `body`-only), set light defaults, override inside `@media (prefers-color-scheme: dark)`, then progressively enhance with `@supports (color: light-dark(white, black))`. Derive soft tints via `color-mix(in srgb, var(--<token>) 13%, transparent)` (`14%` for semantic tokens). Never animate `scrollbar-color` (WebKit flicker bug).

| Token | Light | Dark | Notes |
| :--- | :--- | :--- | :--- |
| `--bg` / `--surface` / `--surface-2` | `#f8f7f4` / `#ffffff` / `#f0eee9` | `#131518` / `#1b1e23` / `#232830` | Shared warm-paper / charcoal base |
| `--border` / `--scrollbar-thumb` | `#dedad1` / `#747b86` | `#303640` / `#7d8796` | Thumb ≥3:1 against bg & surface-2 |
| `--text` / `--muted` | `#1a1c1e` / `#5c626b` | `#eceff4` / `#9aa3b2` | Primary & secondary ink |
| `--ok` / `--ok-fg` | `#1b6e3c` / `#ffffff` | `#5fd08c` / `#062414` | Dedicated dark-mode ink `--*-fg` |
| `--warm` / `--warm-fg` | `#9e5210` / `#ffffff` | `#f0a95e` / `#291504` | Warning / caution |
| `--danger` / `--danger-fg` | `#a62626` / `#ffffff` | `#f08080` / `#2b0b0b` | Destructive actions / errors |

- **Typography, iOS anti-zoom, touch targets & pills:**
  ```css
  html { font-size: 100%; accent-color: var(--accent); scrollbar-color: var(--scrollbar-thumb) transparent; }
  body { font-size: 0.9375rem; line-height: 1.5; background: var(--bg); color: var(--text); } /* 15px; 1rem stays 16px */
  @media (pointer: coarse) { :root { --target-size: 44px; } } /* 24px fine-pointer default */
  :where(input:not([type="checkbox"]):not([type="radio"]):not([type="range"]), select, textarea) { font-size: max(1rem, 1em); }
  @media (pointer: fine) { :where(input:not([type="checkbox"]):not([type="radio"]):not([type="range"]), select, textarea) { font-size: 0.9375rem; } }
  ```
  - **Pitfall:** Never use `font: inherit` on inputs/textareas (resets `font-size` to `0.9375rem`) or set unconditional `<1rem` font sizes outside `@media (pointer: fine)` — both break iOS Safari `1rem` anti-zoom; use `font-family: inherit; line-height: inherit;` instead. Use `font-variant-numeric: tabular-nums` (`.num`) on figures and timers.
  - **Touch targets without visual bloat:** Never apply `min-block-size: var(--target-size)` (`44px`) directly to thin progress/allocation bars (`12–14px`) or compact inline chips — keep their sleek visual height and expand touch hit areas invisibly via `position: relative;` + `::after { content: ""; position: absolute; inset-block: -12px; inset-inline: -4px; }`.
  - **Square `.btn-icon` / close `✕` buttons:** Standardize icon/close buttons across all apps as quiet squares: `min-inline-size: max(30px, var(--target-size)); min-block-size: max(30px, var(--target-size)); padding: 0; display: inline-grid; place-items: center; line-height: 1; font-weight: 400; font-size: 0.9rem; color: var(--muted); background: transparent; border: 1px solid var(--border); border-radius: var(--radius-sm); text-box: normal; flex-shrink: 0;` (hover `color: var(--text); background: var(--surface-2);`). Never let `text-box: trim-both` or `.btn` `padding-block` rules stretch `.btn-icon` into a tall pill.
  - **`text-box: trim-both` & Chromium's anonymous-flex-item pitfall (Buttons, Chips & Badges):** `text-box-trim` is **not inherited** and does **not** propagate into anonymous flex/grid items created for direct text nodes inside `display: inline-flex` / `display: flex`. Putting `text-box: trim-both cap alphabetic` directly on a flex `<button class="btn">Label</button>` or `<span class="pill">Label</span>` is silently ignored in Chromium — leaving buttons both taller than expected (full untrimmed `line-height` + expanded `padding-block`) and vertically off-center! Always apply one of two patterns inside `@supports (text-box: trim-both cap alphabetic)`:
    1. **Text-only buttons/badges (`:not(:has(*))`):** Switch to `display: inline-block; align-content: center; text-align: center; vertical-align: middle; text-box: trim-both cap alphabetic;` so the element itself is a block container and trims directly.
    2. **Flex icon+text buttons/badges (`:has(*)`):** Keep `display: inline-flex; align-items: center;`, wrap **every** text segment in a child `<span>` (never mix a `<span>` with a bare sibling text node), and set `text-box: trim-both cap alphabetic` on `> span` (never on truncated `overflow: hidden` / `text-overflow: ellipsis` spans).
    3. **Specificity guard:** Pair `.btn:not(.btn-icon):not(.btn-sm)` with `.btn.btn-sm:not(.btn-icon)` inside `@supports` so `.btn:not(.btn-icon)` never out-specifies `.btn-sm` and inflates small buttons.
    4. **Zero Unicode UI arrows (always inline `.ui-icon` SVG):** Never use raw Unicode arrow or chevron glyphs (`←`, `→`, `↑`, `↓`, `↗`, `‹`, `›`, `&larr;`, `&rarr;`, `&darr;`, `&rsaquo;`) inside buttons, nav links, Suite Switcher rows, or badges — system fonts (especially Android Roboto) place those glyphs below cap-height center and `text-box-trim` makes them droop visibly. Always render a `14px` geometric `<svg class="ui-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">` (`.ui-icon { width: 14px; height: 14px; flex-shrink: 0; display: block; }`) paired with a `<span>` label inside a flex button/link. (Inline prose transitions like `CA → NYC` or `<option>` text remain plain text.)

### Editorial Badge & Pill Contract (`text-box: trim-both cap alphabetic`)

Never use bloated `border-radius: 999px` stadium ovals or oversized vertical padding (`0.36rem–0.42rem`) on status/tag badges. Every badge across all Toolbox apps uses one of **three consistent, compact types**, always paired with `text-box: trim-both cap alphabetic` (remember: `text-box` does **not** inherit, so apply it directly to the badge *and* any inner text `<span>` inside flex badges — never on body prose):

1. **Type A — Editorial Tag / Entity Badge** (`.badge`, `.pill`, `.tl-type-badge`, category/med/schedule/account/stage tags):
   - **Geometry:** Crisp **`border-radius: 6px`**, `font-size: 0.75rem`, `font-weight: 600`, `line-height: 1.2`, `padding: 0.2rem 0.5rem`, `min-height: auto`, `white-space: nowrap`, **Title Case** (`Normal`, `Activity`, `Morning`, `Taxable`, `Booked`, `Ready` — never mixed `UPPERCASE` vs `lowercase`).
   - **Optical trim:** Inside `@supports (text-box: trim-both cap alphabetic)`, set **`padding-block: 0.28rem`** (never `>= 0.36rem`) and `text-box: trim-both cap alphabetic` on the badge and its inner label `<span>`.
   - **Surface:** Quiet `var(--surface-2)` + `1px solid var(--border)` + `var(--text)` (with optional 6px semantic indicator dot `.badge-dot`).
2. **Type B — Semantic Status / Flag / Delta Badge** (`.pill-ok`, `.pill-warn`, `.pill-danger`, `.pill-accent`, `.flag-*`, `.test-status-pill`, `.drift-pill`, adherence/stage pills):
   - **Geometry:** Identical **`border-radius: 6px`** and compact **`0.2rem 0.5rem` (`0.28rem` trimmed)** sizing as Type A — never taller or rounder.
   - **Surface:** Restrained soft tint (`color-mix(in srgb, var(--<tok>) 12%, var(--surface))` bg, `color-mix(in srgb, var(--<tok>) 32%, var(--border))` border, `var(--<tok>)` ink). Reserve solid `--accent`/`--accent-fg` fills for active filter buttons or urgent alert counters.
3. **Type C — Compact Numeric Counter** (`.tab-badge`, `.count-pill` — strictly 1–3 digit counts on tabs/buttons):
   - **Geometry:** The **only** badge that uses `border-radius: 999px`: `font-size: 0.7rem`, `font-weight: 700`, `font-variant-numeric: tabular-nums`, `min-width: 1.25rem`, `padding: 0.12rem 0.4rem` (`padding-block: 0.22rem` with `text-box: trim-both cap alphabetic`).
- **When NOT to use a badge & descender safety:** Secondary descriptors or tag lists (e.g., `walking · cardio`, timestamps, metadata) belong in **quiet muted inline text** (`0.78rem`, `var(--muted)`, ` · ` separated), not wrapped in bordered capsules. Never pair `text-box: trim-both cap alphabetic` with `overflow: hidden` / `text-overflow: ellipsis` on truncated text spans (chops `g`/`y`/`p`/`q` descenders — keep `text-box: normal` there). Keep table row action cells `flex-wrap: nowrap; white-space: nowrap;` so buttons (`PDF`, `Edit`, `×`) never stack vertically.

### Editorial Jewel Accent Registry

Check root `catalog.json` + optional `catalog.local.json` (or run `./setup.sh catalog --json`) as the live source of truth for registered accents:

| Key | Name | Group | Hue | Light / `--accent-fg` | Dark / `--accent-fg` | Proposal Fence | Session API | `localStorage` |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `decisions` | Decisions | A (Advisor) | Cerulean Cyan | `#0e6478` / `#ffffff` | `#67d4ec` / `#042029` | `decisions-proposal` | `/api/auth/me` | `decisions.` |
| `focus` | Focus | A (Advisor) | Indigo | `#4a3b96` / `#ffffff` | `#a89cf2` / `#151033` | `focus-proposal` | `/api/auth/me` | `focus.` |
| `giving` | Giving | A (Advisor) | Olive Moss | `#4a6318` / `#ffffff` | `#add468` / `#142104` | `giving-proposal` | `/api/me` | `giving.` |
| `health` | Health | A (Advisor) | Pine Teal | `#11645c` / `#ffffff` | `#5cd3c5` / `#062421` | `health-proposal` | `/api/auth/me` | `health.` |
| `language` | Language | A (Advisor) | Ochre Bronze | `#8f510c` / `#ffffff` | `#f0b35c` / `#261504` | `language-proposal` | `/api/auth/me` | `language.` |
| `learn` | Learn | A (Advisor) | Deep Orchid | `#7c2d8f` / `#ffffff` | `#df9bf0` / `#26092e` | `learn-proposal` | `/api/auth/me` | `learn.` |
| `portfolio` | Portfolio | A (Advisor) | Forest | `#1e663b` / `#ffffff` | `#6ed494` / `#072413` | `portfolio-proposal` | `/api/me` | `portfolio.` |
| `schedule` | Schedule | A (Advisor) | Cobalt Sapphire | `#1d4ed8` / `#ffffff` | `#8ab4ff` / `#0a1938` | `schedule-proposal` | `/api/auth/me` | `schedule.` |
| `spending` | Spending | A (Advisor) | Plum | `#7d2e5c` / `#ffffff` | `#e38ec0` / `#290b1c` | `spending-proposal` | `/api/me` | `spending.` |
| `study` | Study | B (Studio) | Steel Navy | `#1e4e79` / `#ffffff` | `#6cb2eb` / `#0c1926` | — *(artifacts)* | `/api/me` | `study.` |
| `tax` | Tax | A (Advisor) | Garnet Crimson | `#96233a` / `#ffffff` | `#f08da0` / `#290910` | `tax-proposal` | `/api/me` | `tax.` |
| `travel` | Travel | B (Studio) | Terracotta | `#a84624` / `#ffffff` | `#f09471` / `#2b1006` | — *(boards)* | `/api/me` | `travel.` |

- **Adding a new app:** Run `./setup.sh scaffold <key> --name "..."` — it automatically picks an unused WCAG AA jewel hue (**Cobalt Sapphire**, **Cerulean Cyan**, **Warm Umber**, **Deep Orchid**, **Slate Teal**, **Burgundy Fig**, or custom `--accent-light` / `--accent-dark` achieving ≥4.5:1 contrast on light `#ffffff` and dark `#1b1e23`) and registers the app in gitignored `catalog.local.json`.

## 2. Catalog-Driven Allowlist-Aware `⊞` Suite Switcher & Portal Sync

- **Shared `packages/toolbox-core` backend (zero per-app duplication):** All apps delegate suite discovery to `toolbox_core.config.build_suite_switcher_payload()` / `get_suite_apps_for_user()`, which reads `catalog.json` + optional gitignored `catalog.local.json` (mtime+size cached) and works automatically across all three hosting modes:
  1. **`local` mode:** Scans configured sibling apps' `.env` files (non-secret allowlist & port keys only) and resolves `http://127.0.0.1:<effective_port>`.
  2. **`domain + wake_mode: "none"`:** Scans `<allowlist_dir>/*.json` (default `~/.config/toolbox/allowlists/`) and derives `https://<subdomain>.<BASE_DOMAIN>` using each app's catalog subdomain.
  3. **`wake_mode: "gce"`:** Scans synced `/var/lib/wake-hub/allowlists/*.json` and derives `https://<subdomain>.<base_domain>` from `WAKE_ORIGIN` (plus `Wake Hub ↗` / `Manage Allowlists ↗` links).
  - **Zero edits to sibling app `config.py` files** when adding a new app, and **zero personal domains or emails in code or tests**.
- **Auth boundary:** Return `"suite": { "suite_apps": [...], "wake_origin": "...", "is_admin": bool }` **only** for authenticated `/api/me` or `/api/auth/me` requests — never unauthenticated calls.
- **Topbar popover:** `#suite-switcher-btn` (`popovertarget="suite-switcher-popover"`) + `<nav id="suite-switcher-popover" popover="auto" aria-label="Personal Suite apps">` with `.suite-dot`, `aria-current="page"` on current app, and `Wake Hub ↗` (+ `Manage Allowlists ↗` when `is_admin` and `wake_origin` is configured).
  - **Accessibility:** Never add `role="menu"`, `role="menuitem"`, or `aria-haspopup`, and never mix `popovertarget` with `commandfor`.
  - **Anchor positioning (Firefox pitfall):** Never set `inset: auto; margin: 0` unconditionally on `[popover]` (strands it at `(0,0)` in Firefox). Always gate inside `@supports`:
    ```css
    @supports (position-area: block-end) {
      .suite-popover { inset: auto; margin: 6px 0 0 0; position-area: block-end span-inline-end; position-try-fallbacks: flip-block, flip-inline, flip-block flip-inline; }
    }
    @supports not (position-area: block-end) {
      .suite-popover:is(:popover-open, .\:popover-open) { position: fixed; inset: var(--suite-pop-top, 56px) auto auto var(--suite-pop-left, 12px); margin: 0; }
    }
    ```
    Populate `--suite-pop-top`/`--suite-pop-left` on `toggle` & `resize` from `btn.getBoundingClientRect()`, and add a tiny `Object.hasOwn(HTMLElement.prototype, "popover")` fallback toggling `.\:popover-open`.
- **Dynamic Wake Portal accents (zero Portal CSS/JS edits):** `portal/config.py` (`load_portal_catalog()`) reads app names and light/dark jewel accents dynamically from `catalog.json` (+ optional `catalog.local.json`), and `portal/static/{styles.css,app.js,admin.js,feedback.js}` render `.app-accent-dot` via inline `--app-accent-light` / `--app-accent-dark` CSS custom properties — **no hardcoded `APP_ACCENT_KEYS`, no `[data-app-key="..."]` CSS rules, and no Cloud Run redeploy needed** when adding a new local app!

## 3. AI Advisor & 3-Pane Split-Pane Standard

### Group A — Wider Left AI Advisor (`decisions`, `focus`, `giving`, `health`, `language`, `learn`, `portfolio`, `schedule`, `spending`, `tax`)
- **Shell & Grid:** `.app-shell` uses `height: 100vh; height: 100dvh; display: flex; flex-direction: column; overflow: hidden;`. `.workspace-layout` uses `--advisor-width: clamp(460px, 38vw, 640px)` and `grid-template-columns: var(--advisor-width) 1px minmax(0, 1fr)`. Omit `border-right` on desktop `.advisor-pane` so the `1px` resizer track renders as a single hairline with zero top-border notch (keep `border-right: 1px solid var(--border)` inside `@media (max-width: 960px)` where `#advisor-pane` is an overlay drawer and `#advisor-resizer` is hidden). Give `.workspace-main` `container: main-pane / inline-size; overflow-y: auto;`.
- **Resizer (`#advisor-resizer`):** `1px` `.pane-resizer` hairline track (`inline-size: 1px; z-index: 15; background: var(--border);` — above sticky `.tabs-bar` `z-index: 10`, below `.topbar` `z-index: 20–30` and `.drawer-scrim` `z-index: 39`) with a `9px` invisible `::before` hit target (`inset-inline: -4px`) and a centered `3px` `::after` accent highlight (`inset-inline: -1px; pointer-events: none;`) on `:hover` / `:focus-visible` / `.dragging` (`role="separator" aria-orientation="vertical" tabindex="0"`), pointer drag (`setPointerCapture` + `pointercancel`), `dblclick` reset, keyboard `ArrowLeft`/`ArrowRight`/`Home`/`End`. Clamp drag width to `[340, max(460, min(floor(0.72 * W), W - 360))]`. Persist `<app>.advisorWidthPx` & `<app>.advisorOpen`.
- **Shortcuts, z-index ladder & mobile:** Toggle via `Cmd/Ctrl+.` or outside-input `a`. Keep one consistent z-index ladder across all apps: `tabs-bar: 10` < `pane-resizer: 15` < `topbar: 20–30` < `drawer-scrim: 39` < overlay `#advisor-pane`/`#sidebar: 40`. At `<=960px`, default closed and render `#advisor-pane` as a full-height fixed left overlay (`position: fixed; inset-block: 0; inset-inline-start: 0; height: 100dvh; padding-top: env(safe-area-inset-top, 0px); padding-bottom: env(safe-area-inset-bottom, 0px); z-index: 40;`) with `#advisor-scrim` (`z-index: 39`) and `Esc` dismiss so `.topbar` never buries the header and the composer never clips off-screen.
- **Pitfall guards & mobile chrome budget:**
  ```css
  /* REQUIRED: never use 0px 0px minmax(0, 1fr) when #advisor-pane & #advisor-resizer are display:none! */
  .workspace-layout.advisor-collapsed { grid-template-columns: minmax(0, 1fr); }
  .workspace-layout.advisor-collapsed > #advisor-pane,
  .workspace-layout.advisor-collapsed > #advisor-resizer { display: none; }
  ```
  - Dedupe async thread loaders with an in-flight promise (`_advisorThreadsInFlight`) so `openAdvisorWithPrompt()` + drawer `onOpen()` never race and spawn duplicate initial threads.
  - `.tabs-bar` and all direct children of flex-column `.main-pane` MUST set `flex-shrink: 0` (plus `position: sticky; top: 0; z-index: 10;` on `.tabs-bar`) so `overflow-x: auto` tabs never flex-crush into a scrollbar sliver on tall panels. When using edge-fade masks on sticky tabs, wrap `.tabs-bar` in a solid-backed `.tabs-bar-wrap` (`background: var(--surface)`) so scrolled cards don't bleed through faded edges, and center active mobile tabs with `scrollIntoView({ inline: "center" })`.
  - **Mobile overflow & chrome rules:** Guard grid/flex containers with `minmax(0, 1fr)` / `minmax(min(Xpx, 100%), 1fr)`, `min-inline-size: 0` on children, and `max-inline-size: 100%` on `<select>`/`<input>`. Cap dedicated mobile topbars to 1 compact row (~55px) with secondary actions in a `popover="auto"` `⋯` menu. Never set **both** `scroll-padding-top` (on the scroll container) and `scroll-margin-top` (on anchor targets) for the same sticky header — they stack and double-offset jump links.

### Group B — 3-Pane Studio (`study`, `travel`)
- **Grid & controls:** `[260px #sidebar] [chat pane] [1px #pane-resizer] [right pane]`, using the same `1px` hairline track + `9px` `::before` invisible hit target (`inset-inline: -4px`) + `3px` `::after` hover/focus/drag accent highlight (`z-index: 15`, below `.topbar` `z-index: 20`, `#drawer-scrim` `z-index: 39`, and mobile `#sidebar` `z-index: 40`) with no redundant adjacent `border-right`/`border-left` next to `#pane-resizer`. Persist `<app>.sidebarCollapsed` (`Cmd/Ctrl+B`) & `<app>.chatPanePct` (`32–68`; Study `50`, Travel `42`). At `<=1180px`, `#sidebar` becomes a fixed left overlay drawer with scrim & `Esc`. Auto-collapse empty right panes (`.artifact-collapsed`) with a header reopen button.
- **Pitfall guards:**
  ```css
  /* REQUIRED: when #sidebar is display:none OR position:fixed (<=1180px), drop the 1st track to 3 columns! */
  .workspace.sidebar-collapsed { grid-template-columns: minmax(260px, calc((100% - 1px) * var(--chat-pane-pct) / 100)) 1px minmax(260px, 1fr); }
  @media (max-width: 1180px) {
    .workspace, .workspace.sidebar-collapsed { grid-template-columns: minmax(260px, calc((100% - 1px) * var(--chat-pane-pct) / 100)) 1px minmax(260px, 1fr); }
  }
  ```
  On mobile views where `#sidebar` renders inline (`position: static; z-index: 1`), close the scrim inside `setMobileView()` and no-op `#sidebar-toggle-btn` / `Cmd/Ctrl+B` so `#drawer-scrim` (`z-index: 39`) cannot cover the static sidebar.

## 4. Zero-Leak Proposal Streaming & Chat Ergonomics

- **Dual sanitization:** Raw ```` ```<app>-proposal ```` JSON must never reach or flicker in the chat transcript.
  - **Backend (`toolbox_core.sandbox.StreamingProposalSanitizer`):** Supports both incremental (`feed_chunk`/`flush_chunk`) and cumulative (`feed_snapshot`) SSE loops, stripping complete blocks, unclosed blocks, and any trailing partial prefix of ```` ```<fence-tag> ```` down to a single `` ` ``, emitting `proposal_building` once the prefix distinguishes from ```` ```python ````/```` ```json ````.
  - **Frontend:** `sanitizeStreamingProposals(rawText, fenceTag, { isFinal })` mirrors the holdback, renders a pulsing `.proposal-card.proposal-pending` placeholder while building, and collapses any malformed blocks surviving stream completion (`isFinal: true`) inside `<details class="proposal-malformed">`.
  - **Pitfall:** Always include an `else` branch to re-hide the pending placeholder and clear its dedupe key when `buildingProposal` flips back to `false`.
- **Streaming smoothness:** Create one live assistant bubble per turn and update only its inner nodes on a **65ms** throttle. Yield auto-scroll immediately on passive `wheel` and `touchmove`.
- **Activity, proposals & actions:** Human-readable `.chat-live-activity` + `tabular-nums` elapsed seconds; keep live thinking bubbles vertically balanced before content arrives (only apply `margin-bottom` via `.chat-live-activity:has(~ :not([hidden]):not(:empty))`, and hide empty placeholder children with `> :empty { display: none; }` inside flex/grid message bubbles so `gap` never adds phantom bottom padding); auto-collapse tool `<details>` when prose begins; `Apply All`/`Dismiss All` for multi-proposal turns; **Copy** / **Retry** / model pill on finalized turns.
- **Composer (`field-sizing`, IME & table paste):**
  - Style `.chat-input` with `field-sizing: content; width: 100%; height: auto; min-block-size: 2.75rem; max-block-size: 10lh;` + `!CSS.supports("field-sizing", "content")` fallback.
  - Check `e.isComposing || e.keyCode === 229` **before** `e.preventDefault()`, and inspect `text/html` `<table>` **before** `image/*` items on paste.

## 5. Dialogs, Undo Safety, Navigation & Shortcuts

- **Zero native popups:** Never use `window.confirm()`, `window.prompt()`, or `window.alert()`.
- **Confirmation & form modals (`<dialog id="confirm-dialog" closedby="any">`):** Open with `showModal()`, `autofocus` on Cancel, `overscroll-behavior: contain` on `:modal`/`::backdrop`, reset `dialog.returnValue = ""` on close, Safari backdrop-click fallback when `!("closedBy" in HTMLDialogElement.prototype)`. Give tall form dialogs a flex-column layout (`max-height: min(90dvh, 720px)`) with scrollable `.modal-body` and pinned `.modal-foot` so Submit/Cancel stay visible on short viewports and mobile.
- **5-second Undo toasts (`popover="manual"`):** Pause on hover/focus, defer while `dialog:modal` is open, `keepalive: true` on deferred `DELETE`, snapshot & clear `pendingDeletes` **before** dismissing toast and flush before logout/topic switch.
- **URL hash persistence & shortcuts:** Use `URLSearchParams` in `location.hash`, pass `{ resetDefaults: true }` on `hashchange`, and guard every global `keydown` handler with `if (appShell?.hidden) return;` and `if (document.querySelector("dialog:modal")) return;`.

## 6. Charts, Responsive Tables, Multimodal Capture, Export & PWA

- **Interactive charts & swatch labels:** WCAG 1.4.13 hover, touch tap-toggle (`if (lastPointerType === "touch") return;` on focus), and keyboard popovers; measure width & clamp pixels instead of `% + translateX(-50%)`. Reserve explicit right padding (`padR`) on SVG charts for rightmost date labels and average-line callouts (never overlap the last bar), use rounded ticks (`niceBarMax` / integer ticks on 1–5 rating scales), and paint goal labels with a surface halo above data lines. Always group `.swatch` + label text inside an `inline-flex; align-items: flex-start; gap: 0.4rem; min-inline-size: 0;` wrapper (with `.swatch { flex-shrink: 0; margin-top: 0.24rem; }`) so swatches never strand alone above wrapped multi-line titles or float between lines.
- **Responsive tables:** `.table-wrapper` (`container-type: inline-size`, sticky `thead`/`tbody th`) + `.stackable` `td[data-label]` card morphing (never self-query `@container`). Scope uppercase/muted/`nowrap` table-header rules strictly to **`thead th`** (never bare `th`, which breaks `<th scope="row">`). Inside `@container` `.stackable` mobile card rules, explicitly reset `tbody th` (and `tbody th.num`) to `min-width: 0; max-width: none; text-align: left;` so stacked card header bands span 100% width cleanly.
- **Multimodal capture & export:** Pillow/HEIC→PNG/JPEG with EXIF transpose, user-scoped `GET /api/export?format=json`, `@media print` rules.
- **Wake-Portal-aware offline PWA & Web Push:** Serve `/sw.js` & `/manifest.json`, treat `opaqueredirect` / `530` / `>=500` / `0` as sleeping host, queue writes in IndexedDB (`offline_queue.js`), purge caches + queue on Sign Out. For apps with Web Push reminders, place **Push Reminders** at the top of an easy-to-reach **Settings** tab (not buried below long data tables on mobile), reconcile browser `sub_id` against server/KV devices on load (unsubscribing and re-minting fresh tokens on drift), and handle `pushsubscriptionchange` in `sw.js`.

## 7. Mandatory Global Rules & Verification Checklist

- **Autofill suppression:** `autocomplete="off"` on non-auth `<form>`, plus `autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other"` on every static & dynamic non-auth `<input>`/`<textarea>` (enforced via `toolbox_core.testing.assert_ux_and_autofill_hygiene` in each app's `tests/test_autofill_hygiene.py`).
- **Live-reactive dark-mode Google Sign-In & Auth Gate:** `.google-slot iframe, .gsi-slot iframe, #google-signin-slot iframe { color-scheme: light; background: transparent; }`, re-render on `prefers-color-scheme: dark` changes, call `initGoogleSignIn()` and clear `state.user = null; state.suite = null;` inside `showAuthGate()`.
- **Cache busting:** Bump `?v=N` across all HTML `<link>`/`<script>`, ES module imports, and `sw.js` caches together.
- **Tooling & verification:** Root [`ruff.toml`](../../../ruff.toml) and [`.python-version`](../../../.python-version) (`3.12`) govern linting and runtime across the monorepo. Run the unified test runner for any modified or scaffolded app:
  ```bash
  ./setup.sh test --app <key> --json    # runs ruff (root ruff.toml), node --check, and pytest (incl. test_autofill_hygiene.py)
  ./setup.sh reload --app <key> --json  # reloads the live service when the user is ready to try changes
  ```
  Verify DOM ID parity, zero native popups / manual theme toggles / stale `?v=` strings, and zero personal domains/emails/project IDs/secrets in tracked files. Do **not** ask the user to test locally via `./setup.sh dev <key> --ephemeral`; after automated tests pass, at most ask if they want the live service restarted so they can test it out. (`./setup.sh dev <key> --ephemeral` is only for optional automated headless checks when explicitly needed.)
