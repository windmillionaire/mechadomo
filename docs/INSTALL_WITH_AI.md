# Installing Personal Toolbox with an AI Assistant

You can install, configure, customize, and back up any subset of the Personal Toolbox apps (listed in [`catalog.json`](../catalog.json) plus optional gitignored `catalog.local.json`) using any local desktop or IDE AI assistant with tool execution (Antigravity, Claude Code, Codex, Cursor, GitHub Copilot, or Gemini CLI) **without pasting API keys, secrets, OAuth JSON, or bank statements into chat**.

## How It Keeps Secrets Out of Chat and Git

When the assistant runs `./setup.sh install --agent --answers .setup/answers.json --json` (or legacy shorthand `./setup.sh --agent --answers .setup/answers.json --json`):

1. **Strictly non-secret `answers.json` (discoverable via `schema`):** Run `./setup.sh schema --json` for the live machine-readable JSON schema. Only non-secret choices (apps to enable, local vs. custom domain, `service_scope`, allowlisted emails, auth mode, backup destination) are written to gitignored `.setup/answers.json`. The installer **rejects** any file containing secret-like keys or raw credentials/DSNs (exit code `2`).
2. **Dry-run planning before touching disk:** Run `./setup.sh install --dry-run --answers .setup/answers.json --json` to preview the exact apps, ports, bridges, `service_scope`, `ops/generated/` files, and any host actions without mutating disk or executing host commands.
3. **One-shot localhost browser vault (entered ONCE for all apps, plus SSH-safe detached mode):**
   - When adding apps to an existing install, shared credentials (`GEMINI_API_KEY`, `GOOGLE_OAUTH_CLIENT_ID`) are reused from sibling apps automatically in-process — no redundant vault prompt unless you set `"rotate_secrets": true` or enable a new optional secret.
   - Whenever credentials are missing (`GEMINI_API_KEY`, `GOOGLE_OAUTH_CLIENT_ID`, optional `TIINGO_API_KEY` for `portfolio`, optional `YOUTUBE_API_KEY` for `language`/`learn`/`picks`, optional `TMDB_API_KEY` for `picks`, optional `PUSH_API_TOKEN` for `health`, optional Sentry DSNs), the installer launches a temporary `127.0.0.1` web page with a 256-bit single-use URL token, per-session CSRF token, loopback Host/Origin checks (supporting remapped `ssh -L` ports), and strict `no-store` headers. It validates your Gemini API key live, generates a **unique** 64-hex `APP_SECRET_KEY` per app, auto-wires all enabled cross-app localhost bridges, writes each app's `.env` atomically (`chmod 600`), and shuts down immediately.
   - On headless or remote SSH hosts, you can also run the vault detached without blocking a tool call:
     ```bash
     ./setup.sh secrets start --port 0 --no-browser --json   # returns URL, PID, port, SSH tip
     ./setup.sh secrets status --json                        # poll secret-free submission status
     ```
4. **Secret-free diagnostics:** `./setup.sh doctor --json` verifies Docker image UID/GID match, sandbox firewall, `.env` permissions, bridge parity, `systemd` / process status, `/healthz` probes, and backup status without ever printing secret values.

> **Honest threat-model note:** A local desktop agent running shell commands as your OS user could still read `.env` directly if malicious. This workflow eliminates **accidental** secret exposure — no API keys, OAuth files, or secrets in chat transcripts, tool stdout, `answers.json`, or Git commits.

## Quick-Start Prompt

Open a fresh conversation in your AI assistant on the target machine (home Linux box/mini PC or remote VPS/VM over SSH) and paste:

```text
Clone https://github.com/windmillionaire/toolbox into a local folder, read
AGENTS.md and catalog.json, and tell me what apps and hosting/backup options I
can install and how to set them up. Never ask me to paste API keys, OAuth
credentials, secrets, or raw bank/financial CSV rows into chat.
```

## Rootless `systemd --user` & `ops/generated/apply-host.sh`

Personal Toolbox supports four `service_scope` modes (`"auto" | "user" | "system" | "local"`):

- **`"auto"` (default):**
  - Resolves to **`"local"`** on macOS or when `hosting_mode == "local"` (managed by `./setup.sh start|stop|restart|reload|status|logs` via `.setup/pids/` and `.setup/logs/`).
  - Resolves to **`"system"`** on Linux if legacy `/etc/systemd/system/<app>.service` units already exist.
  - Resolves to rootless **`"user"`** on fresh single-user Linux domain installs!
- **Rootless `"user"` scope (recommended on Linux):**
  - App units install directly into `~/.config/systemd/user/` and enable persistence via `loginctl enable-linger <user>` — **zero `sudo`** is needed to install apps, add another app later, reload custom hooks, run `./setup.sh update`, or restore backups!
- **System-level host steps (`sudo ops/generated/apply-host.sh`):**
  - Any privileged host-level actions — installing `study-sandbox-firewall.service`, optional `suite-backup.timer`, optional GCE `wake-hub-sync` / `devbox-idle-shutdown` timers, or legacy `service_scope: "system"` app units — are consolidated into **one flat, user-auditable shell script** containing only declarative `install` and `systemctl` lines (never running repo Python as root):
    ```bash
    cat ops/generated/apply-host.sh
    sudo ops/generated/apply-host.sh
    ```
  - For Cloudflare Tunnel (`hosting_mode: "domain"`), `./setup.sh` also renders `ops/generated/cloudflared-config.yml` (preserving any existing Tunnel UUID and credentials-file path from `/etc/cloudflared/config.yml`).

## Assistant Playbook (Instructions for the AI)

Follow these safety rules strictly and keep the conversation friendly and paced (1–2 questions at a time — never dump a giant form):

1. **Never handle secrets in chat or files:** NEVER ask the user to paste `GEMINI_API_KEY`, `APP_SECRET_KEY`, `TIINGO_API_KEY`, `YOUTUBE_API_KEY`, `TMDB_API_KEY`, `PUSH_API_TOKEN`, `VAPID_PRIVATE_KEY`, `SYNC_TOKEN`, Sentry DSNs, or OAuth JSON into chat. NEVER read `.env` contents into chat.
2. **Present the live catalog first:** Run `./setup.sh catalog --json` and `./setup.sh schema --json`, and summarize available apps by category (Learning & Planning, Finance with automatic localhost bridges, Wellbeing, plus any custom apps in `catalog.local.json`). Ask which app(s) they want to install now (they can always add more later!).
3. **Check prerequisites:** Verify `git`, Python 3.12+ (pinned in `.python-version`), and `docker info` (4 GB+ RAM recommended). If Docker isn't running or accessible, share [docs.docker.com/engine/install/](https://docs.docker.com/engine/install/) and wait.
4. **Collect non-secret choices smoothly:**
   - **Hosting mode (`hosting_mode`, `base_domain`, `wake_mode`, optional `service_scope`):**
     - `local`: `http://127.0.0.1:<port>` (exact ports from `catalog.json`) for quick local trial (optional `local_dev_bypass: true` to test without Google OAuth yet).
     - `domain` + `wake_mode: "none"` *(recommended for home mini-PC or always-on VPS)*: Custom domain + free Cloudflare Tunnel + rootless `systemd --user` + local live-reloading allowlists (gives everyone the unified `⊞` Suite Switcher with zero GCP Cloud Run setup!).
     - `domain` + `wake_mode: "gce"` *(optional for auto-sleeping GCE VMs)*: Pairs with `portal/` (Cloud Run) + `worker/` (Cloudflare Worker) + `host/allowlist_sync.py` (see [WAKE_PORTAL.md](WAKE_PORTAL.md) and `./setup.sh wake-setup`).
   - **Allowlisted Google emails (`admin_emails`, `member_emails`, optional per-app `app_access`):** Ask which Google email(s) should be admins and whether any household members should have access to specific apps.
   - **AI auth mode (`admin_auth_mode`):** Recommend `"api_key"` (uses `GEMINI_API_KEY` from Google AI Studio for everyone — simplest, ideal for monthly Google AI Ultra developer credits). Mention `"antigravity"` only if they want admin turns to mount a separate Antigravity CLI profile (`~/.gemini-study-admin`).
   - **Backups (`backup`):** Recommend enabling automated WAL-safe backups (`gcs` private versioned bucket on GCE, or `rclone` / `rsync` / `local` on a home server or VPS; optional `age` client-side encryption for zero-knowledge archives).
5. **Preview (optional), write `.setup/answers.json`, and run:**
   ```bash
   ./setup.sh install --dry-run --answers .setup/answers.json --json
   ./setup.sh install --agent --answers .setup/answers.json --json
   ```
   *(Pass `--skip-image-build` to decouple the Docker image build into `./setup.sh build-image`, `--port <P>` to pin the browser vault port for SSH forwarding, or `--no-browser` on headless machines.)*
6. **Handle `needs_input` and `needs_action` (exit code `3`):**
   - `"status": "needs_input"` → ask for `missing_fields`, update `.setup/answers.json`, and rerun.
   - `"status": "needs_action"` → walk the user through the exact command(s) in `instructions` (for example, auditing and running `sudo ops/generated/apply-host.sh` once), then rerun `resume_command` (live host state is re-checked automatically).
7. **Guide the one-shot localhost browser vault:** When credentials are needed, the vault prints its `http://127.0.0.1:<port>/vault/<token>` URL. Explain the sections shown, remind the user to copy **every listed Authorized JavaScript origin** into Google Auth Platform (**External** audience → **Web application** client — no redirect URI or Google verification review needed for basic Google Identity Services ID-token sign-in), and note SSH port-forwarding (`ssh -L <PORT>:127.0.0.1:<PORT> <user>@<host>`) if installing remotely without Remote-SSH auto-forwarding.
8. **Offer immediate app customization:** Once `./setup.sh doctor --json` reports `"ok": true`, if the user enabled `spending`, `portfolio`, or `giving` (or wants custom prompts or local apps), offer to tailor them right away following [CUSTOMIZATION.md](CUSTOMIZATION.md)!

## Non-Secret `.setup/answers.json` Reference

Run `./setup.sh schema --json` for the authoritative schema. Example configuration:

```json
{
  "apps": "all",
  "hosting_mode": "domain",
  "service_scope": "auto",
  "base_domain": "example.com",
  "wake_mode": "none",
  "admin_emails": ["you@gmail.com"],
  "member_emails": ["partner@gmail.com"],
  "app_access": {
    "study": {
      "admins": ["you@gmail.com"],
      "members": ["partner@gmail.com", "student@gmail.com"]
    },
    "spending": {
      "admins": ["you@gmail.com"],
      "members": ["partner@gmail.com"]
    }
  },
  "admin_auth_mode": "api_key",
  "enable_cross_app_bridges": true,
  "sentry_enabled": false,
  "build_image": true,
  "setup_firewall": true,
  "install_systemd": true,
  "backup": {
    "enabled": true,
    "backend": "gcs",
    "target": "gs://your-project-toolbox-backups",
    "encrypt": "none"
  }
}
```

Additional supported optional non-secret fields:
- `"apps"` — List of catalog app keys (e.g. `["study", "spending"]`), comma-separated string, or `"all"` (every app in `catalog.json` + `catalog.local.json`).
- `"service_scope"` — `"auto"` (default), `"user"` (rootless `systemd --user`), `"system"` (`/etc/systemd/system`), or `"local"` (PID-tracked local processes).
- `"wake_origin"` — Explicit Wake Portal URL (defaults to `https://wake.<base_domain>` when `wake_mode == "gce"`).
- `"allowlist_dir"` — Override local allowlist directory (default `~/.config/toolbox/allowlists` for `wake_mode: "none"`, `/var/lib/wake-hub/allowlists` for `wake_mode: "gce"`).
- `"admin_gemini_dir"` — Host path for dedicated admin `agy` profile (only when `"admin_auth_mode": "antigravity"`).
- `"member_monthly_token_limit"` — Optional monthly token soft cap per member (`0` = unlimited).
- `"enable_cross_app_bridges"` — Auto-wire internal localhost read-only bridges across all installed apps (`"enable_portfolio_spending_bridge"` is accepted as a legacy alias).
- `"local_dev_bypass"` — `true` only with `"hosting_mode": "local"` to test locally without Google OAuth (automatically cleared when switching to `"hosting_mode": "domain"`).
- `"tiingo_enabled"` — `true` to show the optional Tiingo API key field in the vault when `portfolio` is enabled.
- `"youtube_enabled"` — `true` to show the optional YouTube Data API v3 key field in the vault when `language`, `learn`, or `picks` is enabled.
- `"tmdb_enabled"` — `true` to show the optional TMDB API key field in the vault when `picks` is enabled.
- `"sentry_environment"` — Optional Sentry environment tag (defaults to `"production"` in `domain` mode, `"development"` in `local` mode).
- `"open_browser"` (`true`), `"rotate_secrets"` (`false`), `"skip_image_build"` (`false`), `"rebuild_image"` (`false`). *(Legacy `"firewall_configured"` and `"systemd_installed"` flags are deprecated and ignored because the installer always checks live host state.)*

## Post-Install Commands

```bash
./setup.sh catalog --check-runtime --json
./setup.sh schema --json
./setup.sh doctor --json                        # optional: --app <key> --no-runtime
./setup.sh status --json                        # service scope, PID/systemd state, /healthz
./setup.sh start|stop|restart|reload --json     # optional: --app <key> (reload validates hooks + /healthz)
./setup.sh logs <app> --lines 80
./setup.sh remove --app <key> --json            # preserves DB unless --delete-data is passed
./setup.sh users list --json
./setup.sh users add kid@gmail.com --app study --json
./setup.sh users remove kid@gmail.com --app study --json
./setup.sh users promote partner@gmail.com --app spending --json
./setup.sh users demote partner@gmail.com --app spending --json
./setup.sh secrets --json                       # blocking vault (optional: --port P --no-browser --include-tiingo --include-youtube --include-tmdb --include-sentry)
./setup.sh secrets start --port 0 --json        # detached SSH-safe browser vault
./setup.sh secrets status --json                # poll detached vault status
./setup.sh build-image --json
./setup.sh feedback --json                      # list feedback (or: feedback resolve <id> --status done --notes "...")
./setup.sh wake-setup --json                    # secret-safe Wake Portal sync & Worker routes helper
./setup.sh push-setup --json                    # secret-safe VAPID keygen & Worker push helper
./setup.sh backup --json                        # or: backup status --json
./setup.sh restore --from <src> --dry-run       # optional: --restore-overlay --app <key> --backend <local|gcs|rsync|rclone>
./setup.sh update --json                        # optional: --skip-pull --skip-backup --no-restart
```
