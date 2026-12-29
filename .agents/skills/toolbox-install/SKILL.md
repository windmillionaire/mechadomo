---
name: toolbox-install
description: >-
  Guided AI-assisted installation, configuration, user management, process
  lifecycle, diagnostics, backups, and updates for Personal Toolbox
  (`./setup.sh`). Activate whenever the user asks what they can install/set up
  in Toolbox, asks to install or remove apps, rotate credentials, add/remove
  family users, check health, or set up automated backups or Wake/Push.
---

# Personal Toolbox — Guided Agent Installer Skill

Follow [`docs/INSTALL_WITH_AI.md`](../../../docs/INSTALL_WITH_AI.md) and keep the conversation friendly, paced, and strictly secret-free.

## Hard Safety Rules

1. **Zero secrets in chat or workspace files:** NEVER ask the user to paste `GEMINI_API_KEY`, `GOOGLE_OAUTH_CLIENT_ID` JSON, `TIINGO_API_KEY`, `YOUTUBE_API_KEY`, `TMDB_API_KEY`, `GOOGLE_PLACES_API_KEY`, `PUSH_API_TOKEN`, `VAPID_PRIVATE_KEY`, `APP_SECRET_KEY`, `SYNC_TOKEN`, or Sentry DSNs into chat. NEVER write secrets into `.setup/answers.json`, shell flags, or tracked files. NEVER print `.env` contents.
2. **Always use the one-shot browser vault & secret-safe helpers:**
   - `./setup.sh install --agent` automatically reuses existing sibling app credentials when adding apps, or launches a temporary `127.0.0.1:<port>/vault/<token>` page for any missing credentials, validates the Gemini API key live, writes directly to each selected app's `.env` (`chmod 600`), and shuts down immediately.
   - On SSH/headless hosts, prefer the detached vault (`./setup.sh secrets start --port 0 --no-browser --json` + `./setup.sh secrets status --json`) so tool calls never block while the user opens the forwarded URL.
   - Use `./setup.sh wake-setup --json` and `./setup.sh push-setup --json` for Wake Portal `SYNC_TOKEN` and Web Push VAPID/token setup.

## Workflow

1. **Discover catalog & schema:** Run `./setup.sh catalog --json` and `./setup.sh schema --json`, and summarize available apps by category from the live catalog (`catalog.json` + optional gitignored `catalog.local.json`), noting automatic cross-app localhost bridges. Ask which app(s) the user wants to enable.
2. **Check host prerequisites:** Verify Python `3.12` (per `.python-version`), `git`, and `docker info`. If Docker isn't installed or running, share [docs.docker.com/engine/install/](https://docs.docker.com/engine/install/) and wait.
3. **Gather non-secret choices in 2–3 short exchanges (don't dump a giant form):**
   - **Hosting mode & service scope (`hosting_mode`, `base_domain`, `wake_mode`, `service_scope`):**
     - `local`: `127.0.0.1` trial (optional `local_dev_bypass: true`).
     - `domain` + `wake_mode: "none"` *(recommended for home mini-PC or always-on VPS)*: Cloudflare Tunnel + local allowlists with catalog-driven `⊞` Suite Switcher.
     - `domain` + `wake_mode: "gce"` *(optional for auto-sleeping GCE VMs)*: Cloud Run Wake Portal + Cloudflare Worker + host sync (see `docs/WAKE_PORTAL.md` and `./setup.sh wake-setup`).
     - `service_scope`: `"auto"` (default) picks rootless `systemd --user` + `loginctl enable-linger` on fresh single-user Linux domain installs (zero `sudo` for app installs/adds/reloads/updates/restores), `"system"` if legacy `/etc/systemd/system` units already exist, or `"local"` on macOS / local hosting.
   - **Allowlisted Google emails:** Admin email(s) and optional member email(s) (shared or per-app via `app_access`).
   - **AI auth mode:** Recommend `api_key` (`GEMINI_API_KEY` from Google AI Studio — ideal for putting Google AI Ultra developer credits to work); mention `antigravity` only if they want a separate admin CLI login.
   - **Backups:** Ask whether they want automated WAL-safe backups (`gcs`, `rclone`, `rsync`, or `local`; optional client-side `age` encryption).
4. **Preview & run the resumable agent installer:**
   Write strictly non-secret fields to `.setup/answers.json`, optionally preview with `--dry-run`, then execute:
   ```bash
   ./setup.sh install --dry-run --answers .setup/answers.json --json
   ./setup.sh install --agent --answers .setup/answers.json --json
   ```
   - On exit code `3` (`needs_input`), ask for `missing_fields`, update `.setup/answers.json`, and rerun.
   - On exit code `3` (`needs_action`), guide the user through the exact host step in `instructions` — system-level host tasks (sandbox firewall, optional `suite-backup.timer`, optional GCE wake/idle units, or legacy `system` units) are consolidated into one flat, user-auditable `sudo ops/generated/apply-host.sh` — then rerun `resume_command` (live host state is checked automatically).
   - When the browser vault prints its `127.0.0.1` URL, explain what they'll enter and remind them to copy **every listed Authorized JavaScript origin** into Google Auth Platform (**External** audience → **Web application** client — no redirect URI or Google verification review needed for basic Google Identity Services ID-token sign-in). Note `ssh -L <PORT>:127.0.0.1:<PORT> <user>@<host>` on remote SSH installs.
5. **Offer immediate customization:** If `spending`, `portfolio`, `giving`, `health`, `focus`, `language`, `decisions`, `schedule`, `learn`, or `picks` were enabled, transition smoothly to the `toolbox-customize` skill (*"Which banks, credit cards, brokerages, or DAFs do you use? Want me to tailor them right now?"*).
6. **Verify & hand off:** Run `./setup.sh doctor --json` and `./setup.sh status --json`, confirm `"ok": true`, and share URLs plus day-to-day commands:
   - Lifecycle: `status`, `start|stop|restart|reload [--app <key>]`, `logs <app>`, `remove --app <key> [--delete-data]`
   - Users & Secrets: `users list|add|remove|promote|demote`, `secrets [run|start|status]`
   - Maintenance: `backup [run|status]`, `restore [--dry-run] [--restore-overlay]`, `update`, `feedback [list|resolve]`, `wake-setup`, `push-setup`
