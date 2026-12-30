---
trigger: always_on
description: Mandatory global safety, autofill-suppression, dark-mode Google Sign-In, and public-repo hygiene rules for Personal Toolbox.
---

# Personal Toolbox Mandatory Rules

## Secret Safety (Agent Installer & Operations)
- NEVER ask the user to paste `GEMINI_API_KEY`, `APP_SECRET_KEY`, `TIINGO_API_KEY`, `YOUTUBE_API_KEY`, `TMDB_API_KEY`, `GOOGLE_PLACES_API_KEY`, `PUSH_API_TOKEN`, `VAPID_PRIVATE_KEY`, Sentry DSNs, `SYNC_TOKEN`, or Google OAuth JSON into chat.
- NEVER write secret values into `.setup/answers.json`, command-line arguments, or tracked files.
- NEVER read or print `.env` contents into chat; use `./setup.sh doctor --json` for secret-free diagnostics, `./setup.sh secrets` (or `./setup.sh secrets start --json` / `./setup.sh secrets status --json` on SSH/headless hosts) for the one-shot `127.0.0.1` browser vault, and `./setup.sh wake-setup` / `./setup.sh push-setup` for Wake/Push credentials.

## Web App Forms & Inputs
- On all non-authentication web app `<form>` elements, set `autocomplete="off"`.
- On all non-authentication `<input>` and `<textarea>` elements (including dynamically created ones in JS), disable browser autofill and password-manager popups by setting:
  `autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other"`
- Only omit these attributes on genuine sign-in, password, or payment/address checkout forms (mark genuine auth forms with `data-auth-form="true"`).

## Google Sign-In Button in Dark Mode
- When embedding Google Identity Services `renderButton` on a page using `color-scheme: light dark`, style the container's iframe with `color-scheme: light; background: transparent;` and use `theme: window.matchMedia("(prefers-color-scheme: dark)").matches ? "filled_black" : "outline"` (updating live on `matchMedia` change events) so Chromium does not paint a white box/outline around the button.

## Testing & Post-Edit Handoff
- Run automated verification yourself (`./setup.sh test --app <key> --json`).
- **Do NOT ask or instruct the user to test changes locally via `./setup.sh dev <app> --ephemeral`** (or to open a localhost dev preview). The user tests changes directly on the running service.
- After finishing edits and automated tests, at most ask briefly whether they want you to restart/reload the service so they can try it out (e.g., *"Do you want me to restart `<app>` so you can test it out?"*), and run `./setup.sh reload --app <key> --json` if they say yes.

## Cloud Run (`portal/`) & Cloudflare Worker (`worker/`) Deploys
- Always inspect `./setup.sh deploy --json` (backed by `.setup/deploy.json`) instead of guessing GCP project, Cloud Run service/region, Worker name, or `PUSH_KV_ID`.
- When `portal_deploy_ready` or `worker_deploy_ready` is `true` and this host has working `gcloud` / `worker/node_modules/.bin/cf` auth, **run the deploy directly via `./setup.sh deploy run --portal`, `--worker`, or `--all` (`--dry-run` to preview, `--json` for structured output)** — immediately when asked to deploy, or after brief user confirmation following edits + tests — rather than only handing the user copy-paste commands.
- `./setup.sh deploy run` runs pre-deploy tests (`tests/test_portal.py` / `worker` `npm test`), preserves the complete merged `APP_ROUTES` map and `PUSH_KV_ID`, and verifies `<wake_url>/api/health` after Cloud Run deploys.
- If `gcloud` or `cf` auth is missing or expired, report the exact re-auth command (`gcloud auth login` or `cd worker && npx cf auth login`) returned in `reauth_hint`.

## Public-Repo Hygiene
- Keep all personal domains, personal emails, GCP project IDs, Cloudflare Tunnel UUIDs, personal one-off apps (`apps-local/`), and credentials strictly in gitignored `.env`, `.setup/`, `catalog.local.json`, `apps-local/`, `ops/generated/`, `data/`, or `/etc/` files — never in committed source code, docs, skills, or tests.
- **Personal external connectors & sync scripts:** Never add personal third-party connectors, sync scripts, manifests, or tests into tracked `apps/*/scripts/` or `apps/*/tests/` unless the user explicitly asks to build a general public Toolbox feature. Place personal connectors inside gitignored `apps/<app>/data/custom_<slug>/` (automatically backed up and restored via `data/custom_*`; use `PRAGMA journal_mode = DELETE;` for any local connector state DB so file copies are consistent), store API keys/tokens outside backups under `~/.config/toolbox/secrets/` (`chmod 600`), and write optional systemd units into gitignored `ops/generated/` (plus `~/.config/systemd/user/`).
