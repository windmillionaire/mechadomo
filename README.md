# Personal Toolbox

A private, self-hosted suite of AI-powered web apps for individuals and households (see [`catalog.json`](catalog.json) + optional gitignored `catalog.local.json`) — with an agent-first secret-safe installer, multi-assistant discovery shims & bundled skills, a shared `packages/toolbox-core` backend library, rootless `systemd --user` process management, an extensible sandboxed Docker runtime, WAL-safe automated backups, and an optional on-demand Cloud Run Wake Portal.

Each app runs independently on its own localhost port with its own isolated SQLite database and `.env` — install just one app, the full catalog, or scaffold your own local app, and switch seamlessly between the apps you have access to with the built-in catalog-driven `⊞` Suite Switcher.

---

## Fastest Path: Install & Customize with an AI Assistant

Paste this prompt into any local desktop or IDE coding agent with tool execution (Antigravity, Claude Code, Codex, Cursor, GitHub Copilot, or Gemini CLI) on the machine where you want Toolbox to run:

```text
Clone https://github.com/windmillionaire/toolbox into a local folder, read
AGENTS.md and catalog.json, and tell me what apps and hosting/backup options I
can install and how to set them up. Never ask me to paste API keys, OAuth
credentials, secrets, or raw bank/financial CSV rows into chat.
```

What the assistant handles automatically:
- **Automatic multi-assistant discovery:** Ships thin discovery entrypoints for every major agent (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `.cursor/rules/toolbox.mdc`, `.github/copilot-instructions.md`), always-on safety rules (`.agents/rules/toolbox-rules.md`), and bundled cross-agent skills in `.agents/skills/` (also linked at `.claude/skills/`): `toolbox-install`, `toolbox-customize`, `toolbox-ux`, and `toolbox-hosting`.
- **Zero secrets in chat:** Non-secret choices go into a gitignored `.setup/answers.json` (inspectable via `./setup.sh schema --json`, previewable via `./setup.sh install --dry-run`; secret-like keys or raw API keys are rejected with exit code `2`). Credentials (`GEMINI_API_KEY`, Google OAuth Web Client ID, optional `TIINGO_API_KEY`, optional `YOUTUBE_API_KEY`, optional `PUSH_API_TOKEN`, optional Sentry DSNs) are entered **once** in a temporary `127.0.0.1` browser vault (`./setup.sh secrets` or SSH-safe detached `./setup.sh secrets start --json`) that validates your Gemini API key live, generates unique 64-hex `APP_SECRET_KEY`s per app, auto-wires cross-app bridges, writes `chmod 600` `.env` files, and shuts down immediately.
- **Rootless-first Linux installs:** Fresh single-user Linux installs default to rootless `systemd --user` + `loginctl enable-linger` (zero `sudo` for app installs, adds, reloads, updates, or restores), while system-level host steps (sandbox firewall, `/etc/cloudflared/`, optional timers, or legacy system units) consolidate into a single flat, auditable `sudo ops/generated/apply-host.sh`.
- **Upgrade-safe tailoring:** Use `./setup.sh customize inspect-csv|scaffold|dry-run|test-hooks|apply-config`, gitignored `apps/<app>/data/custom_prompt.md`, `apps/tax-checkup/data/custom_tax_rules.json`, and `./setup.sh scaffold <key> --name "..."` (registered in gitignored `catalog.local.json`) to tailor apps without exposing real transactions or causing `git pull` merge conflicts.

---

## What's Inside (`apps/`)

Run `./setup.sh catalog --json` (or inspect [`catalog.json`](catalog.json) + optional gitignored `catalog.local.json`) for the live machine-readable registry of bundled and custom local apps, ports, subdomains, accents, backup globs, and automatic cross-app localhost bridges (`portfolio` → `spending`, `portfolio` → `giving`, and `portfolio`/`giving`/`spending` → `tax`):

| Key | App | Port(s) | What It Does |
| :--- | :--- | :--- | :--- |
| `study` | [**Study Studio**](apps/study-studio/README.md) | `8080`, `8081` | Family/student AI tutor backed by Python math verification (`sympy`/`numpy`), photo-graded practice tests, and isolated interactive HTML study tools. |
| `travel` | [**Travel Planner**](apps/travel-planner/README.md) | `8090` | Collaborative multi-stage trip workbench (Destinations → Transit → Stays → Schedule) with voting boards, Leaflet maps, and an offline pocket itinerary PWA. |
| `portfolio` | [**Portfolio Planner**](apps/portfolio-planner/README.md) | `8100` | Privacy-first asset allocation, tax-aware rebalancing, What-If/flyer sizing, optional Tiingo/yfinance live quotes, and AI Portfolio Advisor. *(Provides live context bridge to Spending, Giving, and Tax.)* |
| `spending` | [**Spending Tracker**](apps/spending-tracker/README.md) | `8110` | Local CSV personal & business spending ledger, parallel AI merchant categorizer, duplicate detector, and AI Finance Advisor with drop-in custom bank parser hooks. *(Consumes Portfolio bridge; provides bridge to Tax.)* |
| `health` | [**Health Tracker**](apps/health-tracker/README.md) | `8120` | Offline-capable PWA quick health logger, screenshot & lab PDF extractor (PII-scrubbed), lag-aware correlations, N-of-1 habits & experiments, optional Web Push reminders, and 90-day doctor summaries. |
| `focus` | [**Focus Lab**](apps/focus-lab/README.md) | `8130` | Timestamped focus/mood/energy/activity/medication notebook, 30-idea 7-day habit experiments deck, med-vs-no-med patterns, and AI Coach sidebar. |
| `language` | [**Language Lab**](apps/language-lab/README.md) | `8140` | Mobile-first AI language PWA with FSRS flashcards, Gemini accent coaching, curated YouTube shadowing (optional `YOUTUBE_API_KEY`), and an AI Tutor. |
| `giving` | [**Giving Planner**](apps/giving-planner/README.md) | `8150` | DAF & charitable giving portfolio, Schwab CSV history import (plus drop-in DAF parser hooks), IRS Form 990 lookup, effectiveness audits, and AI Giving Advisor. *(Consumes Portfolio bridge; provides bridge to Tax.)* |
| `tax` | [**Tax Checkup**](apps/tax-checkup/README.md) | `8160` | Federal + CA/NY/NYC 1040 workbench, itemizer & DAF bunching lab, CA-to-NYC move planner, hobby LLC shield, and AI Tax Advisor. *(Consumes Portfolio, Giving, and Spending bridges.)* |
| `decisions` | [**Decisions**](apps/decisions/README.md) | `8170` | Low-cognitive-load decision workbench with Quick (3-step) & Deep (5-step) guided flows, pairwise priority weighting, one-criterion-at-a-time scoring, worries jar, outcome calibration journal, and AI Adviser. |
| `schedule` | [**Schedule**](apps/schedule/README.md) | `8180` | Low-friction day-bucket scheduler with rolling multi-day guided planning, realistic capacity bars, guilt-free rollover, phone-first Today + desktop drag-and-drop Days board, offline PWA queue, and AI Schedule Advisor. |

Plus shared infrastructure in the same repository:
- **`packages/toolbox-core/`:** Shared Python backend library used by all bundled and scaffolded apps (Google ID-token auth, host-only cookies, CSRF origin guard, catalog-driven `⊞` Suite Switcher, mtime-cached allowlists & overrides, internal bridges, hardened Docker sandbox args, Sentry/uvicorn runtime, and UX/autofill hygiene test helpers).
- **`suite/` + `./setup.sh`:** Unified agent-first CLI for catalog/schema inspection, dry-run & resumable installs, blocking or detached SSH-safe secret vault, process lifecycle (`start|stop|restart|reload|status|logs|remove`), user allowlist management, `doctor`, privacy-safe `customize` loop, `feedback` inbox (`list|resolve`), app `scaffold`, `dev`/`test` runners, `wake-setup`/`push-setup`, safe `update`, and WAL-safe `backup` / `restore`.
- **`docker/agent.Dockerfile` + `host/setup-firewall.sh`:** Shared unprivileged sandboxed `agy` container image (extensible via `.setup/sandbox.json`, `docker/agent.local.Dockerfile`, and `~/.config/toolbox/sandbox-bin:ro`) and Linux `iptables` cloud-metadata/RFC1918 firewall.
- **`portal/` + `worker/` + `host/` (Optional):** Always-on Cloud Run Wake Gate, Allowlist Admin & Feedback Inbox (`https://wake.example.com`, reading app accents dynamically from `catalog.json`), Cloudflare Worker 530→wake router + edge Web Push hub, allowlist/feedback sync, and multi-app idle auto-shutdown for on-demand GCE VMs.
- **Tooling standards:** Root [`ruff.toml`](ruff.toml) and [`.python-version`](.python-version) (`3.12`) keep linting, formatting, and Python versions uniform across the monorepo.

---

## Screenshots

All Personal Toolbox apps follow your OS light/dark theme automatically (`prefers-color-scheme`) and share the `⊞` Suite Switcher. Selected screenshots below use 100% synthetic sample data.

### Study Studio

<table>
  <tr>
    <td width="50%" align="center" valign="top">
      <img src="docs/screenshots/study-desktop-light.png" alt="Study Studio desktop workspace in light mode showing AP Calculus BC chat with verified step-by-step LaTeX math and an interactive Taylor Series Visualizer" />
      <br />
      <sub>Workspace &amp; interactive Taylor Series Visualizer (light)</sub>
    </td>
    <td width="50%" align="center" valign="top">
      <img src="docs/screenshots/study-practice-dark.png" alt="Study Studio in dark mode showing a graded practice test summary with score breakdown, strengths, weak areas, and chat walkthrough" />
      <br />
      <sub>Graded practice test &amp; weak-area drill (dark)</sub>
    </td>
  </tr>
</table>

### Travel Planner

<table>
  <tr>
    <td width="76%" align="center" valign="top">
      <img src="docs/screenshots/travel-desktop-light.png" alt="Travel Planner desktop workbench in light mode showing multi-stage Kyoto and Tokyo trip planning, AI itinerary advice, and schedule reservations" />
      <br />
      <sub>Multi-stage trip workbench &amp; AI assistant (desktop)</sub>
    </td>
    <td width="24%" align="center" valign="top">
      <img src="docs/screenshots/travel-mobile-pocket.png" alt="Travel Planner mobile offline pocket itinerary PWA showing synced Kyoto and Tokyo flights and Shinkansen transit cards" />
      <br />
      <sub>Offline pocket PWA (mobile)</sub>
    </td>
  </tr>
</table>

### Portfolio Planner

<table>
  <tr>
    <td width="50%" align="center" valign="top">
      <img src="docs/screenshots/portfolio-desktop-light.png" alt="Portfolio Planner overview in light mode showing AI Portfolio Advisor drift analysis alongside target versus actual allocation bars and tax-bucket placement" />
      <br />
      <sub>Allocation overview &amp; AI Portfolio Advisor (light)</sub>
    </td>
    <td width="50%" align="center" valign="top">
      <img src="docs/screenshots/portfolio-whatif-dark.png" alt="Portfolio Planner What-If and Flyer Sizing Lab in dark mode showing position sizing slider, effective exposure metrics, and policy guardrail checks" />
      <br />
      <sub>What-If / Flyer Sizing Lab &amp; guardrails (dark)</sub>
    </td>
  </tr>
</table>

### Spending Tracker

<table>
  <tr>
    <td width="50%" align="center" valign="top">
      <img src="docs/screenshots/spending-desktop-light.png" alt="Spending Tracker overview in light mode showing baseline spend KPIs, Portfolio Planner pacing runway bridge, and Personal versus Business breakdown" />
      <br />
      <sub>Spend KPIs, Portfolio pacing &amp; business split (light)</sub>
    </td>
    <td width="50%" align="center" valign="top">
      <img src="docs/screenshots/spending-advisor-dark.png" alt="Spending Tracker in dark mode showing AI Finance Advisor runway analysis alongside category spend bars, one-off stripes, and donut chart" />
      <br />
      <sub>AI Finance Advisor &amp; category mix (dark)</sub>
    </td>
  </tr>
</table>

### Health Tracker

<table>
  <tr>
    <td width="76%" align="center" valign="top">
      <img src="docs/screenshots/health-desktop-light.png" alt="Health Tracker desktop view in light mode showing AI Health Advisor lag-aware sleep and blood pressure drivers alongside Quick Omni-Log and KPI cards" />
      <br />
      <sub>Quick Omni-Log &amp; AI Health Advisor (desktop)</sub>
    </td>
    <td width="24%" align="center" valign="top">
      <img src="docs/screenshots/health-mobile-light.png" alt="Health Tracker mobile PWA in light mode showing compact topbar, Quick Omni-Log, quick repeat chips, habit regression watch, and vital KPIs" />
      <br />
      <sub>Quick-log PWA (mobile)</sub>
    </td>
  </tr>
</table>

### Focus Lab

<table>
  <tr>
    <td width="50%" align="center" valign="top">
      <img src="docs/screenshots/focus-desktop-light.png" alt="Focus Lab desktop view in light mode showing AI Advisor correlation insights alongside active 7-day habit experiments and quick logging" />
      <br />
      <sub>Active 7-day habit experiments &amp; AI Advisor (light)</sub>
    </td>
    <td width="50%" align="center" valign="top">
      <img src="docs/screenshots/focus-patterns-dark.png" alt="Focus Lab Patterns tab in dark mode showing Post-Dose Curve and Crash Window chart alongside AI Advisor wear-off analysis" />
      <br />
      <sub>Post-dose curve &amp; wear-off patterns (dark)</sub>
    </td>
  </tr>
</table>

---

## Hosting Options & Rough Costs

All apps run without a GPU on any Linux machine with **4 GB+ RAM** and Docker:

| Hosting Option | Rough Cost | Best For |
| :--- | :--- | :--- |
| **Local trial (`127.0.0.1`)** | **$0** | Testing apps on your laptop/desktop before setting up a domain. |
| **Spare home computer / mini PC** + free Cloudflare Tunnel | **~$0/mo** *(~$1–$3/mo power + ~$10/yr domain)* | Always instant, zero cloud billing, zero router port forwarding, rootless `systemd --user`, local allowlists with `⊞` Suite Switcher. |
| **Always-on small cloud VPS** *(4 GB RAM Linux VM)* | **~$4–$12/mo** *(+ ~$10/yr domain)* | Simplest remote hosting, always instant. |
| **On-demand GCE VM + built-in Wake Portal** | **~$2–$8/mo** *(+ ~$10/yr domain)* | Auto-stops after 45 min idle; wakes in ~25s on Google Sign-In; Cloud Run & CF Worker stay in free tiers. |

- **AI usage cost:** Works directly with a **Google AI Studio API key** (great for putting monthly Google AI Ultra developer credits to work at ~$0 incremental cost, or pay-as-you-go with optional per-member monthly token/USD caps).
- Full breakdown: [docs/HOSTING_AND_COSTS.md](docs/HOSTING_AND_COSTS.md).

---

## Day-to-Day CLI Commands

```bash
# Discover, install, and verify
./setup.sh catalog --check-runtime          # List bundled + catalog.local.json apps & /healthz status
./setup.sh schema --json                    # Print non-secret .setup/answers.json JSON schema
./setup.sh install --dry-run --answers .setup/answers.json --json  # Preview full install plan
./setup.sh                                  # Interactive setup (or install --agent --answers ... --json)
./setup.sh doctor                           # Whole-suite secret-free health & config check

# Process lifecycle & allowlists
./setup.sh status                           # Show service scope (user/system/local), PID/state, /healthz
./setup.sh start|stop|restart|reload        # Control apps (optional: --app <key>; reload checks hooks + /healthz)
./setup.sh logs <app> --lines 80            # Inspect recent app logs
./setup.sh remove --app <key>               # Stop, disable & unlink an app (keeps DB unless --delete-data)
./setup.sh users add family@gmail.com       # Add a user to local allowlists (live reload, zero restart)
./setup.sh secrets                          # Blocking browser vault (or: secrets start --port 0 --json / secrets status)
./setup.sh build-image                      # Build/rebuild shared sandbox Docker image matching host UID/GID

# Customize, feedback, scaffold, and develop
./setup.sh customize inspect-csv bank.csv   # Offline privacy-safe CSV schema inspector
./setup.sh customize scaffold spending bank.csv --write  # Generate custom parser stub in data/
./setup.sh customize dry-run spending bank.csv           # Aggregate-only parser dry-run in app .venv
./setup.sh customize test-hooks --app spending           # Validate custom parser hooks
./setup.sh customize apply-config spending cfg.json      # Apply structured non-secret DB config
./setup.sh feedback                         # Review AI-captured feedback (or: feedback resolve <id> --status done)
./setup.sh scaffold notes --name "Notes"    # Scaffold a toolbox-core app & register in catalog.local.json
./setup.sh dev spending --ephemeral         # Run locally with dev-bypass auth & isolated temp data/
./setup.sh test --app spending              # Run ruff, node --check, and pytest (omit --app for full suite)

# Wake Portal, Web Push, backups, and updates
./setup.sh wake-setup --json                # Secret-safe Wake sync env + merged APP_ROUTES commands
./setup.sh push-setup --json                # Secret-safe VAPID keygen + Worker push commands
./setup.sh backup                           # WAL-safe SQLite + uploads + overlay backup (or: backup status)
./setup.sh restore --from <src> --dry-run   # Verify checksums & integrity (supports local/gcs/rsync/rclone & --restore-overlay)
./setup.sh update                           # Pre-update backup/snapshot -> git pull -> deps/tests/hooks -> restart
```

---

## Documentation

- [docs/INSTALL_WITH_AI.md](docs/INSTALL_WITH_AI.md) — Step-by-step AI Assistant installation playbook, `service_scope` / rootless `systemd --user`, and `answers.json` schema reference
- [docs/CUSTOMIZATION.md](docs/CUSTOMIZATION.md) — Privacy-safe CSV parser loop, `apply-config`, `custom_prompt.md`, `custom_tax_rules.json`, sandbox extensions, and scaffolding new `toolbox-core` apps
- [docs/BACKUPS.md](docs/BACKUPS.md) — WAL-safe backups & restore (GCS, `rclone`, `rsync`, local, `--restore-overlay`, `age` encryption, and automatic pre-update snapshots)
- [docs/HOSTING_AND_COSTS.md](docs/HOSTING_AND_COSTS.md) — Hardware requirements, hosting tiers, and AI cost estimates
- [docs/WAKE_PORTAL.md](docs/WAKE_PORTAL.md) — Optional Cloud Run Wake Gate, Cloudflare Worker, Web Push reminders (`wake-setup` / `push-setup`), and GCE VM host sync

---

## Development & Verification

The monorepo uses Python `3.12` (pinned in [`.python-version`](.python-version)) and shared lint rules in [`ruff.toml`](ruff.toml). Run all checks with one command:

```bash
# Unified runner across root, packages/toolbox-core, and apps (ruff + node --check + pytest)
./setup.sh test --json
./setup.sh test --app spending --json

# Cloudflare Worker tests
(cd worker && npm test)

# Launch any app against an isolated ephemeral SQLite DB with dev-bypass auth
./setup.sh dev spending --ephemeral
```

---

## Maintenance & License

This is a personal/family project shared publicly because it turned out nicely and there's no reason to keep it private. Maintenance is best-effort and pull requests are not accepted — feel free to open a GitHub issue for bugs, or fork and tailor it however you like (MIT licensed — see [LICENSE](LICENSE)).
