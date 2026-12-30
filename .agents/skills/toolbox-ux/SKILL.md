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

# Personal Toolbox UI/UX Contract (14/14 Locked Spec)

Machine-readable source of truth: [`packages/toolbox-core/toolbox_core/ui/static/manifest.json`](../../../packages/toolbox-core/toolbox_core/ui/static/manifest.json) (served at `/_toolbox/ui/manifest.json`). Inspect live primitives across Light/Dark × 12 accents × Mobile/Desktop with `./setup.sh ui-lab` (`/_toolbox/lab`). Companion to `toolbox-hosting`.

## 1. Delivery, Cascade Layers & Flat Hairline Surfaces (D1-A, D11, D12)
- **Zero-build battery:** Call `register_shell_routes(app, settings=..., static_dir=...)` (or `mount_toolbox_ui(app)` + `toolbox_ui_head_tags(app_key)` + `sw_response(app_key, static_url=..., auto_precache_static=True)`). Assets serve immutably at `/_toolbox/ui/v/<hash>/...` and `/static/v/<hash>/...` (zero manual `?v=N` bumps; split `app/static/js/*.js` ES modules are auto-hashed & auto-precached; never collides with `/_toolbox/push/*`).
- **Cascade order:** `@layer toolbox.tokens, toolbox.base, toolbox.components, toolbox.utilities, app;` — wrap app-specific CSS in `@layer app { ... }`.
- **Theme policy:** **OS `prefers-color-scheme` ONLY** (`color-scheme: light dark` on `:root` + `light-dark(...)`). Never add manual toggles, `data-theme`, or `localStorage` theme keys.
- **Surfaces & motion (D1-A):** Warm paper (`#f8f7f4` → `#ffffff` → `#f0eee9`) / charcoal (`#131518` → `#1b1e23` → `#232830`), `color-mix(in oklab, ...)` jewel tints, **pure flat `1px` hairline cards** (**zero specular top rim**, **zero resting card shadow** — `--shadow-overlay` reserved strictly for popovers/dialogs/toasts), `:active { scale: 0.98 }` detent, `linear()` spring easing.
- **Pragmatic Hybrid (D11):** `@layer toolbox.*` CSS for stateless atoms; **Light-DOM** Custom Elements only (never Shadow DOM) for stateful chrome.

## 2. Buttons, SVG Sprite, Controls & Badges (D2, D3-A, D4, D5-A)
- **Buttons (D2):** Unified `36px` desktop / `44px` touch (`30px` `.btn-sm`), ghost vs solid `.btn-danger`, `.btn-ai` Classic Robot tint, CSS Grid-stack **zero-width-jump** loading buttons. Wrap text in `<span>` inside flex buttons.
- **Icons & Close Buttons (D3-A):** Same-origin `/_toolbox/ui/v/<hash>/icons.svg` `<symbol>` sprite via `<tb-icon name="...">` / `tbIcon()`. Strict Tier 1 `.btn-icon` (`type="button"`, `aria-label`) & Tier 2 `.btn-chip-close` (`20×20` with coarse-pointer `::after` hit area). **Zero `sparkles` glyph** — strict `24×24` Classic Robot (`robot`) for all AI actions; literal `pin`/`bookmark` for non-AI highlights; zero raw `×`/`✕`/`&times;`/`←`/`→`/`↗`/`✨`/`✦`/`★` chrome glyphs.
- **Switches & Segmented (D4):** Tactile pill `role="switch"` + CSS Anchor-Positioned gliding raised-thumb segmented controls (with `@supports not` fallback).
- **3-Way Badge/Tab/Chip Grammar (D5-A):** Gliding hairline underline tabs + `6px` `.tb-chip` filter chips + quiet dot Type A/B badges (`border-radius: 6px`, never `999px`) + optically dead-center Type C `.tb-count` (`inline-grid`, `1.25rem` height, inner `<span>` with `text-box: trim-both cap alphabetic`).

## 3. Top Bar, `⊞` Switcher, Dialogs, Autofill & Toasts (D6, D7, D8-A)
- **Top Bar & `⊞` Switcher (D6):** Single-row `54px` frosted top bar (`flex-wrap: nowrap`, z-index ladder `tabs:10 < resizer:15 < topbar:25 < scrim:39 < drawer:40`). `<tb-suite-menu>` renders the compact `332px` **2-column Editorial Jewel tile grid** with trigger-corner `@starting-style` spring + Shortcuts/Account/Sign Out footer (no `role="menu"`).
- **Dialogs & Autofill (D7):** Zero native `alert`/`confirm`/`prompt`. Use `<dialog closedby="any">` + `commandfor`/`command` + `@starting-style` + mobile bottom-sheet morph + pinned `.modal-foot`. Multi-field Add/Edit forms use shared `<tb-autofill-modal>` (`🤖 Autofill | Manual`: Add→Autofill, Edit→Manual, paste/drop/upload → `register_extract_endpoint` → populate + field-flash + switch to `Manual` for review).
- **Toasts & 5s Undo (D8-A):** `<tb-toast-host>` (`popover="manual"`) — **zero left "fingernail" stripe**; clean contrast card (`1px solid var(--border)` + `--shadow-overlay`), `14px` semantic icon, flush `2px` bottom countdown bar clipped by card radius pausing on `:hover`/`:focus-within`, Undo + Close + `ariaNotify()`, `keepalive: true` flush.

## 4. AI Advisor Shell, Agent Kernel, Tables & PWA (D9, D10, D13)
- **Advisor & Proposals (D9, D13):** `.workspace-layout` / `.advisor-pane` / `.pane-resizer` + `initAdvisorDrawer()` / `initPaneResizer()` / `createAdvisorController()` / `readSSEStream()` / `renderProposalCard()` + backend `register_advisor_routes()` + `ToolboxAgentRunner` (auto `toolbox-feedback`, `custom_prompt.md`, zero-leak SSE, `/workspace/_toolbox_manifest.json` via `BridgeHub`) + `ProposalRegistry` (Canonical Envelope v1 with required `title`). Render **5-state `.tb-proposal` cards** (Building → Ready → Applying → Applied + **10s compensating Undo** → Malformed), animated `::details-content` tool traces, Copy/Retry/Model pill, and `GET /api/bootstrap` + strict `401` `/api/me`.
- **Tables, iOS Anti-Zoom & PWA (D10):** `.tb-table-wrapper.stackable` (`thead th` only, reset `tbody th` in `@container`), `1rem` default inputs with `0.9375rem` strictly inside `@media (pointer: fine)` (never `font: inherit`), semantic `aria-busy` skeletons, and shared Wake-Portal-aware `sw-runtime.js` (`530`/`opaqueredirect`; bypass `/_toolbox/push/` only, never `/_toolbox/`).

## 5. Motion, Smoothness & Mobile Keyboard Contract
- **Viewport & keyboard sync:** Every HTML page MUST include `<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover, interactive-widget=resizes-content">`. `initToolboxUI()` auto-installs `initViewportSync()` (`motion.js`), publishing `--tb-vv-height`, `--tb-vv-bottom-inset`, `--tb-vv-offset-top`, `--tb-dialog-max-h`, and `:root[data-kb-open="true"]` (orientation-aware baseline + hysteresis, immune to iOS `vv.offsetTop` pan-bounce & pinch-zoom). Use `100svh` for document-scrolling `min-block-size` and `var(--tb-vv-height, 100dvh)` for locked app shells/drawers.
- **No mobile keyboard slams:** Never unconditionally `.focus()` text inputs when opening a dialog/drawer or switching modes on touch devices (avoid HTML `autofocus` on modal text inputs). Use `focusIfFinePointer(el)` or `openDialog(dlg, { initialFocus })`, and `scrollIntoViewSafe(el)` (auto-downgrades `"smooth"` to `"instant"` under reduced motion).
- **Compositor-only, zero-jiggle motion:** Animate `opacity`, `transform`/`translate`/`scale` only (use `.tb-progress-fill` `transform: scaleX(var(--progress))` instead of `transition: width`; never animate `backdrop-filter`, `background-attachment: fixed`, or `transition: all`). Use `--dur-fast` (`120ms`), `--dur-exit` (`135ms`), `--dur-med` (`200ms`), `--ease-standard` (`cubic-bezier(0.2, 0, 0, 1)`), `--ease-exit`; reserve `--ease-spring` for tiny switch detents. Keep `transition-behavior: allow-discrete;` standalone after `transition` shorthands. Respect `prefers-reduced-motion` per-rule (opt in to spatial transforms under `no-preference`, shorten fades to `--dur-reduced` under `reduce` — never `* { animation-duration: 0.01ms !important }`).
- **Shared primitives & `motion.js` helpers:** Use `.tb-dialog-lg`/`.tb-dialog-xl`/`.tb-dialog-full` (always honor `--tb-dialog-max-h` + mobile bottom-sheet morph) via `openDialog()`/`closeDialog()` (never raw `.showModal()`/`.close()`), `.tb-disclosure` (`::details-content` with `overflow: clip; contain: layout;` + `[data-no-animate]` for bulk Expand/Collapse All), `.tb-panel-swap` + `swapPanel()`, `.tb-mobile-bottom-nav` (auto-tucks on `[data-kb-open="true"]`), `.tb-cv-auto`/`.tb-contain-paint`, `commitTransition()` (microtask-batched DOM commits; opt-in `viewTransition: true` only for macro view swaps), `createQueryEpoch()`, `preserveViewportState()`, `animateExit()`, `rafThrottle()`, and `observeResize()` (maps/charts).

## 6. Editorial Jewel Registry & Mandatory Verification (D14)
Live registry: `catalog.json` + `catalog.local.json` (`./setup.sh catalog --json`). Bundled 13 apps:
- **Advisor (11):** `decisions` Cerulean `#0e6478`/`#67d4ec`, `focus` Indigo `#4a3b96`/`#a89cf2`, `giving` Olive `#4a6318`/`#add468`, `health` Pine Teal `#11645c`/`#5cd3c5`, `language` Ochre `#8f510c`/`#f0b35c`, `learn` Orchid `#7c2d8f`/`#df9bf0`, `picks` Warm Umber `#7a4424`/`#e8a57d`, `portfolio` Forest `#1e663b`/`#6ed494`, `radar` **Garnet Crimson** `#9b1c31`/`#f27c8e`, `schedule` Cobalt `#1d4ed8`/`#8ab4ff`, `spending` Plum `#7d2e5c`/`#e38ec0`.
- **Studio (2):** `study` Steel Navy `#1e4e79`/`#6cb2eb`, `travel` Terracotta `#a84624`/`#f09471`.
- **New apps:** `./setup.sh scaffold <key> --name "..." --template advisor|studio|minimal` (auto-picks fresh WCAG AA jewel hue under gitignored `apps-local/<key>/` + `catalog.local.json`).
- **Global hygiene:** Non-auth `<form autocomplete="off">`, inputs/textareas with `autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other"`; dark-mode GIS iframe (`color-scheme: light; background: transparent;`, live `filled_black`/`outline`); zero personal domains/emails/secrets in tracked files.
- **Verify:** Enforce `assert_toolbox_app_contract()` (14-point recursive suite including JS/backend API route cross-checks) and run `./setup.sh test --app <key> --json` (runs `ruff`, `node --check`, `oxlint`, and `pytest` in parallel). Do not ask users to run `./setup.sh dev`; offer `./setup.sh reload --app <key> --json` once green.

## 7. Copy, Voice & Placeholders
- **Editorial voice:** Calm, direct, utility-first copy. Never use SaaS clichés (*Supercharge*, *Unlock*, *Seamlessly*, *Effortlessly*, *AI-powered*, *Privacy-first*, *Low-friction*, *Curated*, *At a glance*, *1-click*), faux-buddy warmth (*Let's dive in!*, *What's on your mind?*, routine exclamation marks), or internal model codenames in user-facing UI.
- **No handholding or redundant subtitles:** Omit modal/section subtitles that restate the heading or narrate obvious buttons/toggles; keep empty states to one crisp sentence (≤65 chars) naming what appears there or the single next step.
- **Mobile-safe placeholders:** Cap `<input>` placeholders at ≤30 chars (short examples, never full sentences) and `<textarea>` placeholders at ≤50 chars (one crisp phrase, no desktop-only `(Ctrl/Cmd+V)` or `(Enter to send)` hints) so copy never clips on `360px`–`390px` screens.
- **Catalog taglines & advisor prompts:** Keep catalog taglines to one scannable phrase (≤70 chars) describing core utility; keep advisor greetings and starter chips brief, task-focused, and free of hype.
