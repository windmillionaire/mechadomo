# Personal Toolbox

A private, self-hosted personal software platform and suite of **13 AI-powered web apps** for individuals and households — built on a single shared backend, UI kit, and sandboxed AI agent chassis.

Install one app, run all 13, or ask your coding agent to scaffold a brand-new app of your own in minutes without wiring up auth, theming, dark mode, AI streaming, routing, or backups from scratch.

---

## Why It's Built This Way

- **One shared chassis, zero app boilerplate (`packages/toolbox-core`):** Every app plugs into the same Python backend library, zero-build Editorial Jewel UI kit (`toolbox_core.ui`), and shared sandboxed AI agent kernel (`ToolboxAgentRunner`), with `ProposalRegistry` 1-click Apply/10s Undo proposal cards across all 11 Advisor apps (and the 3-pane Studio workspace pattern in Study Studio & Travel Planner). Google Sign-In, allowlists, CSRF protection, automatic light/dark mode, a unified topbar with the `⊞` Suite Switcher, Docker sandboxing, and reusable offline PWA queue/service-worker helpers (`createOfflineQueue` / `sw_response()`) come built in.
- **Easy to extend without fighting plumbing:** Run `./setup.sh scaffold <key> --name "..."` (or ask your AI coding agent using the bundled `.agents/skills/`) to create a new personal app under gitignored `apps-local/<key>/` registered in `catalog.local.json` — inheriting the design system immediately so `./setup.sh install` wires its `systemd --user` unit, Cloudflare Tunnel config, Wake Portal catalog accent, and WAL-safe backups (including local-app source code) with zero `./setup.sh update` / `git pull` merge conflicts. Custom bank CSV parsers, AI prompt overrides (`data/custom_prompt.md`), and personal connectors follow the same upgrade-safe pattern.
- **Secret-safe, AI-assisted self-hosting:** Paste one prompt into any local coding agent (Antigravity, Claude Code, Codex, Cursor, Copilot, or Gemini CLI) to install or extend the repo. Non-secret settings stay in `.setup/answers.json`, while API keys and OAuth IDs go through a temporary `127.0.0.1` browser vault (`./setup.sh secrets`) — never into chat transcripts or tracked files. Runs rootless on Linux via `systemd --user`, from a `$0/mo` spare mini PC up to an auto-sleeping GCE VM (`~$2–$8/mo`) behind the optional Cloud Run Wake Portal.
- **13 opinionated default apps that share context:** Each app runs on its own localhost port(s) with its own isolated SQLite database and distinct jewel accent, and sibling or local apps can exchange read-only context over localhost bridges (`portfolio` → `spending` & `giving`; `portfolio`, `spending`, `giving`, and `radar` also expose `/internal/context` for your own `apps-local/` apps).

---

## A Quick Look

All 13 apps share the same zero-build UI chassis, automatic OS light/dark theme, and `⊞` Suite Switcher — pairing 1-click Apply/10s Undo AI Advisors (11 apps) or 3-pane Studios (Study Studio & Travel Planner) with each app's own Editorial Jewel accent. *(Screenshots below use 100% synthetic data.)*

<table>
  <tr>
    <td colspan="2" align="center" valign="top">
      <img src="docs/screenshots/showcase-desktop-light.png" alt="Portfolio Planner in light mode showing the unified topbar, Suite Switcher, KPI cards, Target vs. Actual allocation bars, and the left AI Portfolio Advisor sidebar with a 1-click Apply trade proposal card" />
      <br />
      <sub><strong>Portfolio Planner</strong> (desktop, light) — shared split-pane layout, unified topbar + <code>⊞</code> Suite Switcher, and 1-click Apply AI proposal cards</sub>
    </td>
  </tr>
  <tr>
    <td width="77%" align="center" valign="top">
      <img src="docs/screenshots/showcase-desktop-dark.png" alt="Schedule in dark mode showing a rolling 3-day board with realistic capacity meters alongside the AI Advisor suggesting a 1-click task rebalance" />
      <br />
      <sub><strong>Schedule</strong> (desktop, dark) — automatic dark mode, distinct Cobalt Sapphire accent, and multi-day capacity board</sub>
    </td>
    <td width="23%" align="center" valign="top">
      <img src="docs/screenshots/showcase-mobile-pwa.png" alt="Learn mobile PWA in light mode showing a structured micro-learning lesson on Roman concrete with breadcrumbs, editorial typography, and bottom navigation with FSRS review badge" />
      <br />
      <sub><strong>Learn</strong> (mobile PWA) — phone-first reader &amp; FSRS queue</sub>
    </td>
  </tr>
</table>

---

## The 13 Included Apps

Click any app for features, bridges, and details — or run `./setup.sh catalog --json` to inspect [`catalog.json`](catalog.json) (+ optional local `catalog.local.json`).

### Money & Giving

| | App | What It Does |
| :---: | :--- | :--- |
| <img src="apps/portfolio-planner/app/static/icon.svg" width="24" height="24" alt="" /> | [**Portfolio Planner**](apps/portfolio-planner/README.md) | Privacy-first asset allocation, tax-aware trade checklists & TLH/DAF opportunities, What-If/flyer sizing, optional Tiingo/yfinance quotes, and AI Portfolio Advisor. *(Bridges to Spending, Giving & local apps.)* |
| <img src="apps/spending-tracker/app/static/icon.svg" width="24" height="24" alt="" /> | [**Spending Tracker**](apps/spending-tracker/README.md) | Local CSV personal & business spending ledger, parallel AI merchant categorizer, 2-stage duplicate detector, drop-in custom bank parser hooks, and AI Finance Advisor. *(Exposes `/internal/context` bridge.)* |
| <img src="apps/giving-planner/app/static/icon.svg" width="24" height="24" alt="" /> | [**Giving Planner**](apps/giving-planner/README.md) | DAF & charitable giving portfolio, Schwab CSV history import + custom DAF hooks, keyless IRS Form 990 lookup, effectiveness audits, and AI Giving Advisor. *(Exposes `/internal/context` bridge.)* |

### Learning & Discovery

| | App | What It Does |
| :---: | :--- | :--- |
| <img src="apps/study-studio/app/static/icon.svg" width="24" height="24" alt="" /> | [**Study Studio**](apps/study-studio/README.md) | Family & student AI tutor with Python math verification (`sympy`/`numpy`), photo-graded practice tests, and isolated interactive HTML study tools. |
| <img src="apps/language-lab/app/static/icon.svg" width="24" height="24" alt="" /> | [**Language Lab**](apps/language-lab/README.md) | Mobile-first AI language PWA with dialect-asymmetric profiles, FSRS flashcards, blind two-pass Gemini accent coaching, YouTube shadowing, and an AI Tutor. |
| <img src="apps/learn/app/static/icon.svg" width="24" height="24" alt="" /> | [**Learn**](apps/learn/README.md) | Curiosity & rabbit-hole micro-learning PWA with structured AI lessons, inline deep-dives, FSRS flashcards, searchable Atlas & Reading/Watch Shelf, interactive visuals, and an AI Guide. |
| <img src="apps/picks/app/static/icon.svg" width="24" height="24" alt="" /> | [**Picks**](apps/picks/README.md) | Interactive taste-driven book & movie discovery PWA with verified covers, trailers, deterministic library deduplication, AI Curator drawer, and optional external sync hooks. |
| <img src="apps/radar/app/static/icon.svg" width="24" height="24" alt="" /> | [**Radar**](apps/radar/README.md) | Personal places & events radar PWA with neighborhood/Near-Me lookup, Leaflet maps, Google Places verification, Picks-scale ratings & visit logs, `.ics` export, and AI Scout discovery. *(Exposes `/internal/context` bridge.)* |

### Planning & Decisions

| | App | What It Does |
| :---: | :--- | :--- |
| <img src="apps/travel-planner/app/static/icon.svg" width="24" height="24" alt="" /> | [**Travel Planner**](apps/travel-planner/README.md) | Collaborative multi-stage trip workbench (Destinations → Transit → Stays → Schedule) with voting boards, Leaflet maps, and an offline pocket itinerary PWA. |
| <img src="apps/schedule/app/static/icon.svg" width="24" height="24" alt="" /> | [**Schedule**](apps/schedule/README.md) | Low-friction day-bucket scheduler with rolling multi-day guided planning, realistic capacity bars, guilt-free rollover, offline PWA queue, and AI Schedule Advisor. |
| <img src="apps/decisions/app/static/icon.svg" width="24" height="24" alt="" /> | [**Decisions**](apps/decisions/README.md) | Low-cognitive-load decision workbench with 6-step AI-led Guided mode (default) plus manual Quick (3-step) & Deep (5-step) flows, pairwise priority check, Calibration Journal, and AI Adviser. |

### Health & Focus

| | App | What It Does |
| :---: | :--- | :--- |
| <img src="apps/health-tracker/app/static/icon.svg" width="24" height="24" alt="" /> | [**Health Tracker**](apps/health-tracker/README.md) | Offline-capable PWA health logger, locally regex-scrubbed digital lab PDF & consent-gated screenshot extractor, lag-aware pattern splits, N-of-1 habits & experiments, optional Web Push reminders, and 90-day doctor summaries. |
| <img src="apps/focus-lab/app/static/icon.svg" width="24" height="24" alt="" /> | [**Focus Lab**](apps/focus-lab/README.md) | Timestamped focus/mood/energy/medication notebook with customizable button bars, 30-idea 7-day experiments & Habits deck, med-vs-no-med patterns, doctor summary, and AI Advisor sidebar. |

---

## Fastest Path: Install or Extend with an AI Assistant

The repo ships discovery entrypoints for every major local coding agent (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.cursor/rules/toolbox.mdc`, `.github/copilot-instructions.md`) and bundled skills in `.agents/skills/` (`toolbox-install`, `toolbox-customize`, `toolbox-ux`, `toolbox-hosting`).

> **Runtime stack note:** Any local coding agent can install, customize, or scaffold apps in this repo, while the running web apps themselves are built on Google's stack (Google Sign-In, the Gemini API, and sandboxed Antigravity `agy` containers). Because the agent runner and extraction layer are mostly centralized in `packages/toolbox-core` and `docker/agent.Dockerfile` (plus a few app-specific direct Gemini/`agy` helpers in `learn`, `picks`, `decisions`, `schedule`, `spending`, and `language`), forking to swap in Claude or OpenAI at runtime is feasible — just not an out-of-the-box config toggle.

**To install and configure Toolbox**, paste this into your local agent on the host machine:

```text
Clone https://github.com/windmillionaire/toolbox into a local folder, read
AGENTS.md and catalog.json, and tell me what apps and hosting/backup options I
can install and how to set them up. Never ask me to paste API keys, OAuth
credentials, secrets, or raw bank/financial CSV rows into chat.
```

**To build your own app on the same platform later**, just ask your agent:

```text
Scaffold a new Personal Toolbox app called "Home Maintenance" using ./setup.sh
scaffold, follow .agents/skills/toolbox-ux and toolbox-hosting, and wire up a
recurring task tracker with an AI Advisor.
```

---

## Platform Architecture

- **`packages/toolbox-core/`:** Shared Python backend + zero-build UI chassis (`toolbox_core.ui`, live `/_toolbox/lab` showcase), Google ID-token auth, CSRF guard, catalog-driven `⊞` Suite Switcher, internal bridges, hardened Docker sandbox args, structured Gemini extraction, and shared `ToolboxAgentRunner` / `ProposalRegistry` (10s Undo).
- **`suite/` + `./setup.sh`:** Unified agent-first CLI for catalog/schema inspection, dry-run installs, one-shot `127.0.0.1` secret vault, rootless `systemd --user` lifecycle, allowlist user management, privacy-safe CSV parser scaffolding, app scaffolding, cloud deploy registry (`./setup.sh deploy`), WAL-safe backups/restores, and safe updates.
- **`docker/` + `host/`:** Shared unprivileged `agy` sandbox container image — extensible via `.setup/sandbox.json`, `docker/agent.local.Dockerfile`, and `~/.config/toolbox/sandbox-bin` (mounted read-only at `/usr/local/toolbox-bin:ro`) — plus a root-installed Linux `iptables`/`ip6tables` egress firewall and opt-in strict `--internal` egress proxy mode (`TOOLBOX_SANDBOX_EGRESS=restricted`).
- **`portal/` + `worker/` (Optional):** Cloud Run Wake Gate, Allowlist Admin & Feedback Inbox + Cloudflare Worker 530→wake router and edge Web Push hub for auto-sleeping cloud VMs.

---

## Hosting Options & Rough Costs

All apps run without a GPU on any Linux machine with **4 GB+ RAM** and Docker (Python `3.12`, pinned in [`.python-version`](.python-version)):

| Hosting Option | Rough Cost | Best For |
| :--- | :--- | :--- |
| **Local trial (`127.0.0.1`)** | **$0** | Testing apps locally before setting up a domain. |
| **Spare home computer / mini PC** + free Cloudflare Tunnel | **~$0/mo** *(~$1–$3/mo power + ~$10/yr domain)* | Always instant, zero cloud billing, zero router port forwarding, rootless `systemd --user`. |
| **Always-on small cloud VPS** *(4–8 GB RAM Linux VM)* | **~$4–$14/mo** *(+ ~$10/yr domain)* | Simplest remote hosting, always instant. |
| **On-demand GCE VM + built-in Wake Portal** | **~$2–$8/mo** *(+ ~$10/yr domain)* | Auto-stops after 45 min idle; wakes in ~25s on Google Sign-In; Cloud Run & CF Worker stay in free tiers. |

- **AI usage:** Works directly with a **Google AI Studio API key** (great for monthly Google AI Ultra developer credits or pay-as-you-go with optional per-member monthly caps). See [docs/HOSTING_AND_COSTS.md](docs/HOSTING_AND_COSTS.md).

---

## Essential CLI & Documentation

```bash
./setup.sh                                       # Interactive setup (or install --agent --answers ... --json)
./setup.sh catalog --check-runtime --json        # List bundled + local apps & /healthz status
./setup.sh doctor                                # Whole-suite secret-free health & config check
./setup.sh status                                # Inspect running services
./setup.sh reload --app <key>                    # Safely reload a running app service
./setup.sh users add family@gmail.com            # Live-reload local allowlist user management
./setup.sh secrets                               # One-shot 127.0.0.1 browser credential vault
./setup.sh scaffold notes --name "Notes"         # Scaffold a private app in apps-local/ + catalog.local.json
./setup.sh deploy --json                         # Print exact Cloud Run / Worker / Tunnel deploy commands
./setup.sh backup                                # WAL-safe SQLite + uploads + local-app source + overlay backup
./setup.sh restore --from <src> --dry-run        # Preview a backup restore without modifying data
./setup.sh update                                # Pre-update snapshot -> git pull -> deps/tests -> restart systemd
./setup.sh test [--app <key>] --json             # Run ruff, node --check, and pytest
```

Full guides live in `docs/`:
- [docs/INSTALL_WITH_AI.md](docs/INSTALL_WITH_AI.md) — AI Assistant install playbook, rootless `systemd --user`, and `answers.json` schema
- [docs/CUSTOMIZATION.md](docs/CUSTOMIZATION.md) — Privacy-safe CSV parser loop, `custom_prompt.md`, personal connectors, sandbox extensions, and scaffolding apps
- [docs/BACKUPS.md](docs/BACKUPS.md) — WAL-safe backups, `age` encryption, GCS/`rclone`/`rsync`/local restore, and pre-update snapshots
- [docs/HOSTING_AND_COSTS.md](docs/HOSTING_AND_COSTS.md) — Hardware requirements, hosting tiers, and AI cost breakdown
- [docs/WAKE_PORTAL.md](docs/WAKE_PORTAL.md) — Optional Cloud Run Wake Gate, Cloudflare Worker, Web Push reminders, and GCE VM auto-sleep

---

## Maintenance & License

This is a personal/family project shared publicly because it turned out nicely and there's no reason to keep it private. Maintenance is best-effort and pull requests are not accepted — feel free to open a GitHub issue for bugs, or fork and tailor it however you like (MIT licensed — see [LICENSE](LICENSE)).
