---
name: toolbox-hosting
description: >-
  Host architecture, `packages/toolbox-core` app contract, rootless
  `systemd --user` + `ops/generated/apply-host.sh`, Cloudflare Tunnel,
  optional Wake Portal / Web Push (`wake-setup`/`push-setup`), and WAL-safe
  backup/restore runbook for Mechadomo web apps. Use whenever deploying,
  exposing, updating, backing up, scaffolding/adding a new app, or
  troubleshooting a Mechadomo app, subdomain, systemd service, or idle rule.
---

# Mechadomo Hosting & App Contract

Conventions and procedures for hosting multi-user Mechadomo web apps on a Linux host (home mini-PC, always-on VPS, or on-demand GCE VM) behind Cloudflare Tunnel and optional Wake Portal (`portal/` + `worker/` + `host/`).

## Host Architecture Overview

- **Shared backend library (`packages/toolbox-core/`) & tooling:**
  - All bundled and scaffolded apps build on `packages/toolbox-core` (`BaseToolboxSettings`/`load_base_settings_kwargs`/`check_usage_budget`, `SuitePrefsDB` over WAL `~/.config/toolbox/suite_prefs.db` [env `TOOLBOX_SUITE_PREFS_DB`, auto-isolated under `PYTEST_CURRENT_TEST`], `make_current_user_dependency`, `register_shell_routes` [incl. `enable_push`], `register_auth_routes`, `register_settings_routes` [`/api/suite/settings`, `/api/suite/app-settings`, admin-only `/api/suite/admin/custom-prompt`, `/api/usage`], `register_push_routes`/`WorkerPushClient`/`PushStoreMixin`, `register_share_routes`/`WorkerShareClient`/`ShareStoreMixin`, `register_advisor_routes`, Google ID-token auth, host-only cookies, CSRF origin guard, catalog-driven `⊞` Suite Switcher, mtime-cached allowlists & overrides, internal bridges [incl. `portfolio_context`, `radar_context`, `health_context` (`health` → `habits`)], hardened Docker sandbox args, Sentry/uvicorn runtime, and 20-point `assert_toolbox_app_contract` with `strict_settings_contract=True` default).
  - Shared linting rules live in root [`ruff.toml`](../../../ruff.toml) and [`.oxlintrc.json`](../../../.oxlintrc.json), and Python is pinned to `3.12` in [`.python-version`](../../../.python-version). Prefer FastAPI `APIRouter` modules under `app/routes/` and split native ES modules under `app/static/js/` (auto-hashed by `mount_app_static` and auto-precached via `sw_response(..., auto_precache_static=True)`).
- **App processes & `service_scope` (`auto | user | system | local`):**
  - Each enabled app runs as its own unprivileged FastAPI process bound strictly to `127.0.0.1:<port>`, with its own isolated `.venv`, `.env` (`chmod 600`), and SQLite WAL `data/` directory.
  - **`service_scope: "auto"` (default):**
    - Fresh single-user Linux domain installs default to **rootless `systemd --user`** (`~/.config/systemd/user/` + `loginctl enable-linger <user>`) — **zero `sudo`** for app installs, adding apps, reloads, `./setup.sh update`, or `./setup.sh restore`!
    - Existing Linux hosts with `/etc/systemd/system/<app>.service` units default to **`"system"`**.
    - macOS and `hosting_mode: "local"` default to **`"local"`** (PID-tracked under `.setup/pids/` and `.setup/logs/`).
  - **Unified lifecycle CLI:** `./setup.sh start|stop|restart|reload|status|logs|remove` works transparently across `user`, `system`, and `local` scopes (`reload` validates custom hooks, restarts the app, and polls `/healthz`).
  - **One auditable root apply script (`ops/generated/apply-host.sh`):** System-level host steps — `study-sandbox-firewall.service`, optional `suite-backup.timer`, optional GCE `wake-hub-sync`/`devbox-idle-shutdown` units, or legacy `service_scope: "system"` app units — consolidate into one flat, declarative, user-auditable `sudo ops/generated/apply-host.sh` (never runs repo Python as root).
- **Extensible Sandboxed Agent Runtime (`docker/agent.Dockerfile` + `host/setup-firewall.sh`):**
  - Ephemeral `agy` agent turns run inside unprivileged Docker containers (`study-agent:latest` / `suite-agent:latest`, built matching host `UID:GID`) with `--memory-swap=<memory>` and a bounded `/tmp` tmpfs. `ops/generated/apply-host.sh` installs `host/setup-firewall.sh` root-owned at `/usr/local/sbin/toolbox-sandbox-firewall` (`PartOf=docker.service`), creating `study_sandbox_net` (`iptables`/`ip6tables` blocking cloud metadata, RFC1918, CGNAT, loopback, and host-bridge services) plus the `--internal` `study_sandbox_restricted_net` network for opt-in `TOOLBOX_SANDBOX_EGRESS=restricted` (host-side `toolbox_core.egress_proxy` allowlisting only Google AI/Antigravity endpoints).
  - Extend without modifying tracked files via gitignored `.setup/sandbox.json` (`extra_apt_packages`/`extra_pip_packages`), gitignored `docker/agent.local.Dockerfile` (stacks cleanly on the base image via `./setup.sh build-image`), and `~/.config/toolbox/sandbox-bin` (auto-mounted to `/usr/local/toolbox-bin:ro` by `toolbox_core.sandbox.build_docker_sandbox_args()`).
- **Cloudflare Tunnel (`cloudflared.service`):**
  - Outbound QUIC tunnel requiring zero open inbound ports (`80`/`443` closed) and surviving ephemeral IP changes. Stick to single-level subdomains under `<base-domain>` (`<app>.<base-domain>`, `artifacts.<base-domain>`) for free Cloudflare Universal SSL.
  - `./setup.sh install` renders unified `ops/generated/cloudflared-config.yml` across all configured apps while preserving any real Tunnel UUID and credentials-file path already in `/etc/cloudflared/config.yml`.
- **Allowlists & Catalog-Driven Suite Switcher (Three Modes):**
  - `toolbox_core.config.build_suite_switcher_payload()` reads `catalog.json` + optional gitignored `catalog.local.json` and works automatically across **`local`** (scans sibling `.env` files + effective ports → `http://127.0.0.1:<port>`), **`domain + wake_mode: "none"`** (scans local allowlist dir `~/.config/toolbox/allowlists/` + `BASE_DOMAIN`), and **`wake_mode: "gce"`** (scans `/var/lib/wake-hub/allowlists/` + `WAKE_ORIGIN`).
  - **Cloud Deploy Coordinates & Runner (`.setup/deploy.json`):**
    - Run `./setup.sh deploy --json` (backed by gitignored, secret-checked, backup-safe `.setup/deploy.json`; populate via `./setup.sh deploy init --json` and `./setup.sh deploy set ...`) to inspect exact Cloud Run (`portal/`), Cloudflare Worker (`worker/`), and Tunnel DNS commands without guessing names or placeholders, and run `./setup.sh deploy run --portal|--worker|--all [--dry-run] --json` to execute pre-deploy tests, deploy directly, and verify `<wake_url>/api/health`.
  - **Wake Portal mode (optional, for on-demand GCE VMs):**
    - Use `./setup.sh deploy --json`, `./setup.sh wake-setup --json`, and `./setup.sh push-setup --json` as the primary secret-safe setup and deploy workflow (never prints `SYNC_TOKEN`, `VAPID_PRIVATE_KEY`, or `PUSH_API_TOKEN`; merges all configured apps into `APP_ROUTES` using the real coordinates from `.setup/deploy.json`).
    - `portal/` runs on Cloud Run (`https://wake.<base-domain>`), loading app names and light/dark jewel accents **dynamically from `catalog.json`** (no Portal CSS/JS edits or Cloud Run redeploy needed for new local apps!). Note: Cloud Run reserves `/healthz`; probe `wake.<base-domain>` via `/api/health` or `/api/public-config`.
    - `worker/` routes hostnames in `APP_ROUTES`, redirects HTTP `530` HTML `GET` requests to `WAKE_URL?next=<app_key>` (leaving `/healthz` untouched), optionally runs the KV-backed multi-app Web Push hub (`/_toolbox/push/*`, honoring per-subscription `quiet_hours_start`/`quiet_hours_end`, preserving `PUSH_KV_ID`/`PUSH_CRON`/`DISABLE_PUSH` in `ops/generated/worker-deploy.sh`), and optionally serves isolated edge **Public Item Share** cards on `SHARE_HOST` (e.g. `public.<base-domain>/s/<slug>` + `/_toolbox/shares/*`, storing `share:v1:<slug>` keys in `SHARE_KV` or falling back cleanly to `PUSH_KV`). Multi-app Web Push is wired on **`health`, `habits`, and `radar`** (and trivial to enable on future apps via `toolbox_core.push` + `register_shell_routes(..., enable_push=True)` + `./setup.sh push-setup --all`). Public Sharing is wired on **`picks` and `radar`** (and trivial to plug into any bundled or `apps-local/` app via `ShareStoreMixin` + `card_builders` + `register_share_routes()` + `openShareModal()` + `"SHARE_API_TOKEN"` in `optional_secrets` + `./setup.sh share-setup --all --apply-apps`; `effective_share_public_origin` defaults to `https://public.<base-domain>` and per-user attribution `share_name` lives in **Settings → Suite** / `suite_prefs.db`). Because the Worker enforces host-scoped `app_key`, each app defaults `effective_push_worker_url` to its own `ORIGIN` (`PUSH_WORKER_URL` is optional).
      - **Web Push subscription lifecycle rule:** Ordinary `sw.js` / static asset updates keep existing `PushSubscription` tokens intact, **but** reinstalling a PWA / Android WebAPK, clearing site storage, rotating `VAPID_PUBLIC_KEY`/`VAPID_PRIVATE_KEY`, or routine FCM/APNs `404`/`410` expiration invalidates endpoints (and Worker cron prunes expired keys from `PUSH_KV`). Always reconcile `GET /_toolbox/push/subscriptions` on `/api/push/settings`, auto-re-mint stale endpoints on client load + `pushsubscriptionchange` in `sw-runtime.js`, and remind the user to refresh/re-enable push in **Settings → This App → Push Reminders** whenever VAPID keys change, a PWA is reinstalled, or push behavior changes.
    - `host/allowlist_sync.py` (with `ops/generated/wake-hub-sync.{service,timer}`, every 30s) pulls `/internal/allowlists` (`ETag` + `SYNC_TOKEN`) into `/var/lib/wake-hub/allowlists/<app_key>.json` (`0600`).
    - `host/devbox-idle-shutdown` (with `ops/generated/devbox-idle-shutdown.{service,timer}`, every 5 min) powers off after 45 min idle unless `/run/*/last-active` or `/run/user/*/*/last-active` was touched recently, a Docker container has label `wake-hub.keep-awake=true` or matches `^(study-run-|app-run-)`, SSH is active, `/run/suite-backup/active.lock` is active, interactive dev/agent tools (`agy`/`gcloud`/`pytest`/`make`/`claude`/`codex`/`gemini`/`cursor`/`docker`/`uv`/`npm`) are active, or 5-min load > 0.30.
- **Automated Backups & Safe Updates (`suite/backup.py`, `suite/update.py`):**
  - WAL-safe `sqlite3.Connection.backup()` + `PRAGMA integrity_check` across all app DBs **and** shared `~/.config/toolbox/suite_prefs.db` (`suite-prefs/suite_prefs.db` in `manifest.json`) + persistent uploads + `data/custom_*` + `toolbox-git-overlay/` (`.setup/{answers,backup,deploy}.json`, `catalog.local.json`, sanitized source trees for local-only apps under `local-apps/<key>/`, non-secret `ops/generated/`, effective `allowlist_dir`, `local-uncommitted.patch`, and `unpushed-commits.bundle` with `origin/main` fallback for local `custom/*` branches).
  - Full backup & **restore** parity across `gcs`, `rclone`, `rsync`, and `local` (with optional `age` encryption and one-pass `--restore-overlay` that restores `catalog.local.json` and local-app source code before restoring app DBs). Restoring `suite_prefs.db` occurs only on full restore or `--restore-overlay` (never on single `--app <key>` restore) and automatically stops/recovers **all** active app services before atomically swapping the DB.
  - `./setup.sh update` takes a pre-update backup (or automatic local WAL-safe SQLite snapshots under `.setup/pre-update-snapshots/<ts>/` retaining 3 snapshots when no remote backup target is configured) before `git pull --ff-only`, `.venv` refresh, pytest, hook validation, `docker/` drift check, and active service restarts.

## Allocated Local Ports

Check root `catalog.json` + optional `catalog.local.json` (or run `./setup.sh catalog --json`) as the live source of truth. Keep all app servers bound strictly to `127.0.0.1`:

| Port(s) | Subdomain(s) | App Key | Path & Service |
| :--- | :--- | :--- | :--- |
| `127.0.0.1:8080` / `:8081` | `study.*` / `artifacts.*` | `study` | `apps/study-studio` (`study-studio.service`) |
| `127.0.0.1:8090` | `travel.*` | `travel` | `apps/travel-planner` (`travel-planner.service`) |
| `127.0.0.1:8100` | `portfolio.*` | `portfolio` | `apps/portfolio-planner` (`portfolio-planner.service`) |
| `127.0.0.1:8110` | `spending.*` | `spending` | `apps/spending-tracker` (`spending-tracker.service`) |
| `127.0.0.1:8120` | `health.*` | `health` | `apps/health-tracker` (`health-tracker.service`) |
| `127.0.0.1:8130` | `habits.*` | `habits` | `apps/habits` (`habits.service`) |
| `127.0.0.1:8140` | `language.*` | `language` | `apps/language-lab` (`language-lab.service`) |
| `127.0.0.1:8150` | `giving.*` | `giving` | `apps/giving-planner` (`giving-planner.service`) |
| `127.0.0.1:8170` | `decisions.*` | `decisions` | `apps/decisions` (`decisions.service`) |
| `127.0.0.1:8180` | `schedule.*` | `schedule` | `apps/schedule` (`schedule.service`) |
| `127.0.0.1:8190` / `:8191` | `learn.*` / `artifacts.*/learn` | `learn` | `apps/learn` (`learn.service`) |
| `127.0.0.1:8200` | `picks.*` | `picks` | `apps/picks` (`picks.service`) |
| `127.0.0.1:8210` | `radar.*` | `radar` | `apps/radar` (`radar.service`) |
| `127.0.0.1:8220+` | `<app>.*` | Local app | Auto-assigned by `./setup.sh scaffold` (step by 10) under gitignored `apps-local/<key>/` + `catalog.local.json` |

## Standard Contract for Every Toolbox App

1. **Shared `toolbox-core` foundation & localhost binding:** Build on `packages/toolbox-core` and bind strictly to `127.0.0.1:<port>` (plus a second port & `<app>-artifacts.<domain>` origin if serving untrusted/AI-generated HTML).
2. **Auth & cookie isolation:**
   - Reuse the shared Google Identity Services Web OAuth Client ID (add `https://<app>.<domain>` to Authorized JavaScript Origins on Google Auth Platform → External → Web application client; no redirect URI or Google verification review needed for basic GIS ID-token sign-in).
   - Issue **strictly host-only** session cookies (`HttpOnly`, `Secure` on HTTPS, `SameSite=Lax`, **no** wildcard `Domain=.<domain>` cookie) signed with a **distinct** 64-hex `APP_SECRET_KEY` per app.
   - Enforce per-app roles (`admin`/`member`) on every authenticated request.
3. **Live-reloading allowlist (`ALLOWLIST_FILE`) & catalog-driven switcher:**
   - Use `toolbox_core.config.AllowlistPolicyCache` and `build_suite_switcher_payload` so allowlist reload and `⊞` Suite Switcher work automatically across `local`, `domain + wake_mode: "none"`, and `wake_mode: "gce"`.
4. **Health endpoint & Cloudflare WAF path hygiene:** Expose unauthenticated `GET /healthz` returning `200 {"ok": true}` (test remote URLs behind Cloudflare with `-A "wake-hub-health-probe/1.0"`). Avoid API paths ending in `/config` (e.g. `/api/push/config`) — Cloudflare Managed WAF frequently blocks `*/config` with HTTP `403`; use `/settings` or `/preferences` instead.
5. **Activity & idle shutdown:**
   - Touch `<activity_file>` (`%t/<runtime_dir>/last-active` in `user` scope or `/run/<runtime_dir>/last-active` in `system` scope) via `toolbox_core.config.touch_activity()` on authenticated activity.
   - Launch ephemeral sandbox containers via `toolbox_core.sandbox.build_docker_sandbox_args()` (automatically attaches `--label wake-hub.keep-awake=true` and mounts `~/.config/toolbox/sandbox-bin:ro` when present).
6. **Public-repo hygiene:** Keep all personal domains, emails, GCP project IDs, tunnel UUIDs, personal one-off apps (`apps-local/`), and secrets strictly in gitignored `.env`, `.setup/`, `catalog.local.json`, `apps-local/`, `ops/generated/`, `data/`, or `/etc/` — never in committed files.

## Onboarding Checklist for Adding a New App (`<app_key>`)

1. **Scaffold with `toolbox-core` into gitignored `apps-local/<app_key>/` & register in `catalog.local.json`** (zero `git pull` / `./setup.sh update` conflicts; zero edits to sibling `config.py` files or `portal/static/*` needed!):
   ```bash
   ./setup.sh scaffold <app_key> --name "Display Name" --tagline "..." --json
   ```
   *(Assigns the next unused `:8220+` port and unused Editorial Jewel accent automatically, creates `apps-local/<app_key>/` with `BaseToolboxSettings`, `app/routes/` `APIRouter`s, split `app/static/js/` ES modules, `pyproject.toml`, `.env.example`, `tests/test_app.py`, seeds a secret-safe `apps-local/.gitignore` for an optional nested private Git repo, and writes the overlay entry into gitignored `catalog.local.json`. Pass `--tracked` only when creating a bundled app under `apps/<app_key>/`.)*
2. **Verify automatically:**
   ```bash
   ./setup.sh test --app <app_key> --json
   ```
3. **Configure & start via the installer:** Add `<app_key>` to `.setup/answers.json` (or use `"apps": "all"`) and run `./setup.sh install --agent --answers .setup/answers.json --json`.
   - Under rootless `systemd --user`, the unit installs and starts with **zero `sudo`**.
   - Under `domain` mode, update `/etc/cloudflared/config.yml` from `ops/generated/cloudflared-config.yml` + DNS route; if using Wake Portal, run `./setup.sh wake-setup --json` / `./ops/generated/worker-deploy.sh` and add `<app_key>` in `/admin`.
4. **Authorize origin & verify:** Add `https://<app_key>.<domain>` to Authorized JavaScript Origins on the Google OAuth Web Client ID and verify `./setup.sh doctor --json` and `./setup.sh status --json`.
