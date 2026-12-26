# Personal Toolbox — Agent Entrypoint

Welcome! This monorepo contains the **Personal Toolbox**: a suite of private, self-hosted AI web apps (`apps/*` — see [`catalog.json`](catalog.json) + optional gitignored `catalog.local.json`, or run `./setup.sh catalog --json` for the live registry of apps, ports, accents, and cross-app localhost bridges), a shared backend library ([`packages/toolbox-core/`](packages/toolbox-core/)), a shared Docker sandbox runtime (`docker/`, `host/`), an agent-first CLI (`./setup.sh`), an optional Cloud Run Wake Portal & Cloudflare Worker (`portal/`, `worker/`), shared tooling config ([`ruff.toml`](ruff.toml), [`.python-version`](.python-version) pinned to `3.12`), and bundled agent skills ([`.agents/skills/`](.agents/skills/)).

## Quick Orientation for AI Assistants

1. **If the user asks what they can install or asks you to set up Toolbox:**
   - Run `./setup.sh catalog --json` and `./setup.sh schema --json` (or read [`catalog.json`](catalog.json)) and follow [`.agents/skills/toolbox-install/SKILL.md`](.agents/skills/toolbox-install/SKILL.md) and [`docs/INSTALL_WITH_AI.md`](docs/INSTALL_WITH_AI.md).
   - Preview plans safely with `./setup.sh install --dry-run --answers .setup/answers.json --json`. On fresh single-user Linux installs, `service_scope: "auto"` defaults to rootless `systemd --user` + `loginctl enable-linger` (zero `sudo` for app installs, reloads, updates, or restores), while system-level host steps consolidate into one auditable `sudo ops/generated/apply-host.sh`.
   - For SSH/headless installs, use `./setup.sh secrets start [--port P] --json` and `./setup.sh secrets status --json` to run the one-shot `127.0.0.1` browser vault without blocking.
2. **If the user wants to manage running apps or check health:**
   - Use `./setup.sh doctor --json`, `./setup.sh status --json`, `./setup.sh start|stop|restart|reload [--app <key>] --json`, `./setup.sh logs <app> [--lines N]`, `./setup.sh users <list|add|remove|promote|demote>`, and `./setup.sh remove --app <key> [--delete-data]`.
3. **If the user wants to customize an app** (custom bank/credit-card/brokerage/DAF CSV parsers, categories, AI prompts, tax rules, or sandbox packages):
   - Follow [`.agents/skills/toolbox-customize/SKILL.md`](.agents/skills/toolbox-customize/SKILL.md) and [`docs/CUSTOMIZATION.md`](docs/CUSTOMIZATION.md).
   - Always run `./setup.sh customize inspect-csv <file> --json` locally before touching a user's CSV so private financial rows never enter chat transcripts, then use `customize scaffold`, `customize test-hooks`, `customize dry-run`, `customize apply-config`, and `./setup.sh reload --app <key>`.
   - Upgrade-safe local overrides: `apps/<app>/data/custom_prompt.md`, `<!-- toolbox:user-notes -->` in `study`/`travel` `AGENTS.md`, `apps/tax-checkup/data/custom_tax_rules.json`, `.setup/sandbox.json` (`extra_apt_packages`/`extra_pip_packages`), `docker/agent.local.Dockerfile`, and `~/.config/toolbox/sandbox-bin` (auto-mounted read-only to `/usr/local/toolbox-bin:ro`).
4. **If the user wants to style, refactor, test, or build a new Toolbox app:**
   - Follow [`.agents/skills/toolbox-ux/SKILL.md`](.agents/skills/toolbox-ux/SKILL.md) and [`.agents/skills/toolbox-hosting/SKILL.md`](.agents/skills/toolbox-hosting/SKILL.md).
   - Scaffold new `packages/toolbox-core`-backed apps with `./setup.sh scaffold <key> --name "..."` (auto-registers in gitignored `catalog.local.json` with zero `git pull` conflicts; Suite Switcher and Wake Portal accents are catalog-driven).
   - Iterate and verify with `./setup.sh dev <app> --ephemeral` and `./setup.sh test [--app <key>] --json`.
5. **If the user wants to configure or deploy Wake Portal, Cloudflare Worker/Tunnel, Web Push, backups, or updates:**
   - Cloud deploy coordinates: run `./setup.sh deploy --json` (backed by gitignored, secret-checked, backup-safe `.setup/deploy.json`; initialize via `./setup.sh deploy init --json` or update via `./setup.sh deploy set ...`) to get exact ready-to-copy-paste Cloud Run, Cloudflare Worker, and Tunnel deploy commands instead of guessing service/worker names or placeholders.
   - Wake Portal & Web Push: read [`docs/WAKE_PORTAL.md`](docs/WAKE_PORTAL.md) and run `./setup.sh wake-setup --json` / `./setup.sh push-setup --json`.
   - Backups, restores & updates: read [`docs/BACKUPS.md`](docs/BACKUPS.md) and use `./setup.sh backup [run|status]`, `./setup.sh restore [--restore-overlay] [--dry-run]`, and `./setup.sh update`.
6. **If the user wants to review or resolve AI-captured improvement feedback:**
   - Run `./setup.sh feedback [list] [--app <key>] [--status <open|new|triaged|planned|done|wontfix|all>] [--category <cat>] [--trigger <agent_observation|user_request>] [--local] --json` and `./setup.sh feedback resolve <item_id> [--status done] [--notes "..."] [--local] --json`.

## Mandatory Safety & Hygiene Rules

- **Never handle secrets in chat or tracked files:** NEVER ask the user to paste `GEMINI_API_KEY`, `APP_SECRET_KEY`, `TIINGO_API_KEY`, `YOUTUBE_API_KEY`, `PUSH_API_TOKEN`, `VAPID_PRIVATE_KEY`, Sentry DSNs, `SYNC_TOKEN`, or Google OAuth JSON into chat. NEVER write secrets into `.setup/answers.json`, shell arguments, or tracked files, and NEVER print `.env` contents into chat. Always use the one-shot `127.0.0.1` browser vault via `./setup.sh secrets` (or `./setup.sh secrets start --json`) and `./setup.sh wake-setup` / `./setup.sh push-setup`.
- **Autofill suppression:** Set `autocomplete="off"` on all non-auth `<form>` elements, and `autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other"` on all static and dynamically created non-auth `<input>` and `<textarea>` elements (mark genuine auth forms with `data-auth-form="true"`).
- **Dark-mode Google Sign-In:** Style Google Identity Services container iframes with `color-scheme: light; background: transparent;` and live-switch `filled_black` vs `outline` on `prefers-color-scheme: dark`.
- **Public-repo hygiene:** Keep personal domains, personal emails, GCP project IDs, tunnel UUIDs, and credentials strictly in gitignored `.env`, `.setup/`, `catalog.local.json`, `ops/generated/`, `data/`, or `/etc/` — never in committed files.
