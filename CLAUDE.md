# Mechadomo (Claude Code Guide)

@AGENTS.md
@.agents/rules/toolbox-rules.md

Bundled project skills live in [`.agents/skills/`](.agents/skills/) (also symlinked at `.claude/skills/`):

- `toolbox-install` — Guided setup, `schema`, `install --dry-run`, localhost browser vault (`./setup.sh secrets [start|status]`), rootless `systemd --user` + `ops/generated/apply-host.sh`, `doctor`, `users`, `backup`/`restore`, and `update`
- `toolbox-customize` — Privacy-safe CSV parser loop (`inspect-csv`, `scaffold`, `dry-run`, `test-hooks`, `apply-config`), `data/custom_prompt.md`, `<!-- toolbox:user-notes -->`, sandbox extensions, `feedback`, and `./setup.sh scaffold` into `apps-local/`
- `toolbox-ux` — Editorial Jewel design tokens, catalog-driven `⊞` Suite Switcher, split-pane layout, zero-leak proposal streaming, and accessibility contract
- `toolbox-browser-playtest` — Local interactive browser-use playtest on ephemeral `--sample` workspaces across desktop & mobile, producing a screenshot-backed visual issue report artifact
- `toolbox-ux-audit` — Headless Playwright visual UX audit on ephemeral sample workspaces, Chromium-rendered Editorial Jewel HTML/CSS mockups, and interactive Review Board
- `toolbox-hosting` — Host architecture, `packages/toolbox-core` contract, rootless `systemd --user`, Cloudflare Tunnel, non-secret deploy coordinates (`./setup.sh deploy --json` backed by `.setup/deploy.json`), `wake-setup`/`push-setup`, and WAL-safe backups

> **Cloud Deploys:** Before emitting any Cloud Run (`portal/`), Cloudflare Worker (`worker/`), or Tunnel deploy command, run `./setup.sh deploy --json` (backed by gitignored `.setup/deploy.json`) to get exact ready-to-copy-paste commands instead of guessing names or placeholders.

## Mandatory Safety & Hygiene Rules

1. **Secret Safety:** NEVER ask for or print `GEMINI_API_KEY`, `APP_SECRET_KEY`, `TIINGO_API_KEY`, `YOUTUBE_API_KEY`, `TMDB_API_KEY`, `GOOGLE_PLACES_API_KEY`, `PUSH_API_TOKEN`, `VAPID_PRIVATE_KEY`, `SYNC_TOKEN`, Sentry DSNs, Google OAuth JSON, or `.env` contents in chat, CLI arguments, `.setup/answers.json`, or tracked files. Use `./setup.sh doctor --json`, `./setup.sh secrets` (or `./setup.sh secrets start --json`), `./setup.sh wake-setup`, and `./setup.sh push-setup`.
2. **Autofill Suppression:** Set `autocomplete="off"` on all non-auth `<form>` elements, and `autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other"` on all static and dynamically created non-auth `<input>` and `<textarea>` elements (mark genuine auth forms with `data-auth-form="true"`).
3. **Dark-Mode Google Sign-In:** Style Google Identity Services `renderButton` container iframes with `color-scheme: light; background: transparent;` and live-switch `theme` between `"filled_black"` and `"outline"` on `prefers-color-scheme: dark` changes.
4. **Public-Repo Hygiene:** Keep all personal domains, personal emails, GCP project IDs, Cloudflare Tunnel UUIDs, personal one-off apps, and credentials strictly in gitignored `.env`, `.setup/`, `catalog.local.json`, `apps-local/`, `ops/generated/`, `data/`, or `/etc/` — never in committed code, docs, skills, or tests. Place personal external connectors/sync scripts in gitignored `apps/<app>/data/custom_<slug>/` (auto-backed up via `data/custom_*`) with API keys outside backups in `~/.config/toolbox/secrets/` (`chmod 600`) — never in tracked `apps/*/scripts/` or `apps/*/tests/`.
5. **Live-Service Testing Handoff:** Run `./setup.sh test --app <key> --json` yourself after edits, and do NOT ask the user to spin up or test locally with `./setup.sh dev <app> --ephemeral`. At most ask briefly if they want you to restart the live service (`./setup.sh reload --app <key> --json`) so they can try it out.
