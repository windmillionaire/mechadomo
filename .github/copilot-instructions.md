# Personal Toolbox — GitHub Copilot Instructions

Read [`AGENTS.md`](../AGENTS.md) and [`catalog.json`](../catalog.json) (plus optional gitignored `catalog.local.json`) first — they are the canonical agent entrypoint and live app registry for this monorepo.

Follow the always-on rules in [`.agents/rules/toolbox-rules.md`](../.agents/rules/toolbox-rules.md) and the bundled project skills in [`.agents/skills/`](../.agents/skills/):

- `toolbox-install` ([`.agents/skills/toolbox-install/SKILL.md`](../.agents/skills/toolbox-install/SKILL.md)) — Guided setup, `schema`, `install --dry-run`, localhost browser secret vault, rootless `systemd --user` + `ops/generated/apply-host.sh`, `doctor`, `users`, `backup`/`restore`, and `update`
- `toolbox-customize` ([`.agents/skills/toolbox-customize/SKILL.md`](../.agents/skills/toolbox-customize/SKILL.md)) — Privacy-safe CSV parser loop (`inspect-csv`, `scaffold`, `dry-run`, `test-hooks`, `apply-config`), `data/custom_prompt.md`, `<!-- toolbox:user-notes -->`, `custom_tax_rules.json`, sandbox overrides, `feedback`, and `./setup.sh scaffold`
- `toolbox-ux` ([`.agents/skills/toolbox-ux/SKILL.md`](../.agents/skills/toolbox-ux/SKILL.md)) — Editorial Jewel design tokens, catalog-driven `⊞` Suite Switcher, split-pane layout, zero-leak proposal streaming, and accessibility contract
- `toolbox-hosting` ([`.agents/skills/toolbox-hosting/SKILL.md`](../.agents/skills/toolbox-hosting/SKILL.md)) — Host architecture, `packages/toolbox-core` contract, rootless `systemd --user`, Cloudflare Tunnel, non-secret deploy coordinates (`./setup.sh deploy --json` backed by `.setup/deploy.json`), `wake-setup`/`push-setup`, and WAL-safe backups

> **Cloud Deploys:** Always run `./setup.sh deploy --json` (backed by gitignored `.setup/deploy.json`) before emitting Cloud Run (`portal/`), Cloudflare Worker (`worker/`), or Tunnel deploy commands so you output exact ready-to-copy-paste commands instead of guessing names or placeholders.

## Mandatory Safety & Hygiene Rules

1. **Secret Safety:** NEVER ask the user to paste `GEMINI_API_KEY`, `APP_SECRET_KEY`, `TIINGO_API_KEY`, `YOUTUBE_API_KEY`, `PUSH_API_TOKEN`, `VAPID_PRIVATE_KEY`, `SYNC_TOKEN`, Sentry DSNs, or Google OAuth JSON into chat. NEVER write secrets into `.setup/answers.json`, command-line arguments, or tracked files, and NEVER read or print `.env` contents into chat. Use `./setup.sh doctor --json` for secret-free diagnostics, `./setup.sh secrets` (or `./setup.sh secrets start --json`) for the one-shot `127.0.0.1` browser vault, and `./setup.sh wake-setup` / `./setup.sh push-setup` for Wake/Push credentials.
2. **Autofill Suppression:** On all non-authentication `<form>` elements, set `autocomplete="off"`. On all static and dynamically created non-authentication `<input>` and `<textarea>` elements, set `autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other"`. Only omit on genuine sign-in, password, or payment/address checkout forms (mark genuine auth forms with `data-auth-form="true"`).
3. **Dark-Mode Google Sign-In:** When embedding Google Identity Services `renderButton` on a `color-scheme: light dark` page, style the container iframe with `color-scheme: light; background: transparent;` and live-switch `theme` between `"filled_black"` and `"outline"` on `prefers-color-scheme: dark` changes.
4. **Public-Repo Hygiene:** Keep all personal domains, personal emails, GCP project IDs, Cloudflare Tunnel UUIDs, and credentials strictly in gitignored `.env`, `.setup/`, `catalog.local.json`, `ops/generated/`, `data/`, or `/etc/` — never in committed code, docs, skills, or tests.
