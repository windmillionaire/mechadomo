# Optional Wake Portal, Cloudflare Worker, Web Push & VM Host Sync

If you host Personal Toolbox on an **always-on home mini PC or VPS**, you do **not** need this layer — use local allowlists (`./setup.sh users`), rootless `systemd --user`, and Cloudflare Tunnel directly.

If you host Toolbox on an **on-demand GCE VM** that auto-stops after idle inactivity to minimize cloud costs, deploy the three companion components included in this repository:

- **`portal/` (Cloud Run):** Always-on FastAPI service behind `https://wake.example.com` providing Google Sign-In, a user-filtered app chooser with live `/healthz` probes, zero-friction auto-wake (`/?next=<app>`), super-admin allowlist editor (`/admin` backed by versioned GCS `apps.json`), AI improvement feedback inbox (`/feedback`, backed by optional `GCS_FEEDBACK_OBJECT` or `LOCAL_FEEDBACK_FILE`), and pull-only `/internal/allowlists` (`ETag` + `SYNC_TOKEN`). App names and light/dark jewel accents are loaded **dynamically from `catalog.json`** (plus optional `catalog.local.json`) via CSS custom properties — no Portal CSS/JS edits or Cloud Run redeploys are needed when you add new apps!
- **`worker/` (Cloudflare Worker):** Routes all app hostnames in `APP_ROUTES`, passes traffic straight through when awake, redirects HTTP `530` HTML `GET` requests to `WAKE_URL?next=<appKey>` when asleep, and optionally hosts the multi-app edge Web Push reminder hub (`/_toolbox/push/*` + scheduled Cron Trigger).
- **`host/` (GCE VM glue + generated `ops/generated/*.{service,timer}` units):**
  - `host/allowlist_sync.py` + generated `wake-hub-sync.{service,timer}`: Pulls `/internal/allowlists` on boot and every 30s, atomically writing `/var/lib/wake-hub/allowlists/<app>.json` (`0600`).
  - `host/devbox-idle-shutdown` + generated `devbox-idle-shutdown.{service,timer}`: Powers off after 45 min idle (watching `/run/*/last-active`, `/run/user/*/*/last-active`, sandbox Docker containers, SSH, active backups, active coding/CLI tools, and load) with an optional pre-shutdown `--if-changed` backup hook.

---

## Fastest Path: Deploy Coordinates Registry (`./setup.sh deploy`) + Secret-Safe `wake-setup` & `push-setup`

Record your non-secret cloud deployment coordinates once in gitignored, secret-checked, backup-safe **`.setup/deploy.json`** so `./setup.sh deploy --json`, `./setup.sh wake-setup --json`, `./setup.sh push-setup --json`, and `ops/generated/` always emit exact, ready-to-copy-paste Cloud Run, Cloudflare Worker, and Tunnel commands (zero `<YOUR_PROJECT>` or hardcoded `wake-hub-router` placeholders):

```bash
# Auto-discover GCE metadata, answers.json, ops/generated/worker-deploy.sh, and cloudflared tunnel ID
./setup.sh deploy init --json

# Record your exact Cloud Run service/region, Worker name, KV namespace ID, and secret names (never secret values!)
./setup.sh deploy set \
  --gcp-project YOUR_PROJECT \
  --cloud-run-service YOUR_CLOUD_RUN_SERVICE \
  --cloud-run-region us-central1 \
  --worker-name YOUR_WORKER_NAME \
  --push-kv-id YOUR_KV_NAMESPACE_ID \
  --vapid-subject mailto:you@example.com \
  --json

# Print discovered coordinates, any missing fields, and ready-to-copy-paste deploy commands
./setup.sh deploy --json

# Preview or run Cloud Run (portal/) and/or Cloudflare Worker (worker/) deploys directly
# (runs pre-deploy tests, merges all APP_ROUTES + PUSH_KV_ID, and verifies /api/health)
./setup.sh deploy run --all --dry-run --json
./setup.sh deploy run --portal --json
./setup.sh deploy run --worker --json
./setup.sh deploy run --all --json
```

Use the built-in secret-safe CLI helpers so `SYNC_TOKEN`, `VAPID_PRIVATE_KEY`, and `PUSH_API_TOKEN` are **never** printed to stdout or pasted into chat, and `APP_ROUTES` automatically merges every configured app from `catalog.json` (+ `catalog.local.json`):

```bash
# Preview merged APP_ROUTES and exact commands without writing files
./setup.sh wake-setup --dry-run --json
./setup.sh push-setup --dry-run --json

# Generate 0600 staging env files and print secret-free upload/deploy commands
./setup.sh wake-setup --json    # writes .setup/wake-sync.env (0600); optional --write-sync-env PATH
./setup.sh push-setup --json    # writes .setup/push-secrets.env (0600); optional --write-env PATH --app health
```

Both helpers reuse existing valid tokens idempotently if re-run, never echo private secrets to stdout, and emit ready-to-run commands for Google Cloud Secret Manager, Cloudflare Worker secrets (`stdin`-piped), Worker deploy with the complete `APP_ROUTES` map, and host installation.

---

## 1. Create a Private Versioned GCS Bucket for `apps.json`

```bash
gcloud storage buckets create gs://YOUR_PROJECT-wake-hub \
  --project=YOUR_PROJECT \
  --location=us-central1 \
  --uniform-bucket-level-access

gcloud storage buckets update gs://YOUR_PROJECT-wake-hub --versioning
```

Grant your Cloud Run service account:
- `roles/storage.objectAdmin` on `gs://YOUR_PROJECT-wake-hub`
- `compute.instances.get` + `compute.instances.start` on your GCE VM
- `roles/secretmanager.secretAccessor` on the `wake-hub-app-secret` and `wake-hub-sync-token` Secret Manager secrets created below

## 2. Generate Secrets & Deploy `portal/` to Cloud Run

Root `Dockerfile` and `.dockerignore` package **only** `portal/` (plus `catalog.json`) so source deploys from the monorepo root remain fast and minimal.

1. Run `./setup.sh wake-setup --json` to generate `.setup/wake-sync.env` (`chmod 0600`, containing `WAKE_HUB_URL` and `SYNC_TOKEN` — never printed to stdout) and get the exact `gcloud_secret_upload`, `host_sync_env_install`, and `worker_deploy` commands.
2. Create the Secret Manager secrets and upload via `stdin` (never pass secret values in `--set-env-vars` or chat):
   ```bash
   gcloud secrets create wake-hub-app-secret --project=YOUR_PROJECT --replication-policy=automatic
   python3 -c 'import secrets, sys; sys.stdout.write(secrets.token_hex(32))' | \
     gcloud secrets versions add wake-hub-app-secret --project=YOUR_PROJECT --data-file=-

   gcloud secrets create wake-hub-sync-token --project=YOUR_PROJECT --replication-policy=automatic
   grep '^SYNC_TOKEN=' .setup/wake-sync.env | cut -d= -f2- | tr -d '\n' | \
     gcloud secrets versions add wake-hub-sync-token --project=YOUR_PROJECT --data-file=-
   ```
3. Deploy `portal/` passing only non-secret configuration via `--set-env-vars` and mounting secrets via `--set-secrets`:
   ```bash
   gcloud run deploy wake-hub \
     --project=YOUR_PROJECT \
     --region=us-central1 \
     --source=. \
     --service-account=YOUR_WAKE_SA@YOUR_PROJECT.iam.gserviceaccount.com \
     --allow-unauthenticated \
     --set-env-vars="PUBLIC_ORIGIN=https://wake.example.com,HUB_TITLE=Toolbox Hub,GOOGLE_OAUTH_CLIENT_ID=YOUR_CLIENT_ID,SUPER_ADMIN_EMAILS=you@gmail.com,GCS_BUCKET=YOUR_PROJECT-wake-hub,GCS_OBJECT=apps.json,VM_PROJECT=YOUR_PROJECT,VM_ZONE=us-central1-a,VM_INSTANCE=devbox" \
     --set-secrets="APP_SECRET_KEY=wake-hub-app-secret:latest,SYNC_TOKEN=wake-hub-sync-token:latest"
   ```

## 3. Deploy `worker/` to Cloudflare

Run the `worker_deploy` command emitted by `./setup.sh wake-setup --json`, or execute the generated `./ops/generated/worker-deploy.sh` (which automatically includes every configured app in `APP_ROUTES` and preserves optional `CLOUDFLARE_ACCOUNT_ID`, `WORKER_NAME`, `PUSH_KV_ID`, `PUSH_CRON`, and `DISABLE_PUSH` overrides across re-renders):

```bash
./ops/generated/worker-deploy.sh
```

> **Important:** Always deploy with the complete `APP_ROUTES` JSON across **all** configured apps (as generated by `./setup.sh wake-setup` and `ops/generated/worker-deploy.sh`) — deploying a partial 1- or 2-app map overwrites the Worker's route table and breaks wake redirects for your other apps.

## 4. Install Allowlist Sync & Idle Auto-Shutdown on the GCE VM

1. Install `/etc/wake-hub/sync.env` using the `host_sync_env_install` command from `./setup.sh wake-setup --json` (group-readable by your local user so non-root `./setup.sh feedback` can read `SYNC_TOKEN` cleanly):
   ```bash
   sudo install -d -m 0750 -g "$(id -gn)" /etc/wake-hub
   sudo install -m 0640 -g "$(id -gn)" .setup/wake-sync.env /etc/wake-hub/sync.env
   rm -f .setup/wake-sync.env
   ```
2. With `"wake_mode": "gce"` in `.setup/answers.json`, `./setup.sh install --agent` renders `wake-hub-sync.{service,timer}`, `devbox-idle-shutdown.{service,timer}`, and `ops/generated/apply-host.sh`. Audit and apply them in one command:
   ```bash
   cat ops/generated/apply-host.sh
   sudo ops/generated/apply-host.sh
   sudo systemctl start wake-hub-sync.service
   ```

---

## 5. Optional: Multi-App Web Push Reminders via Cloudflare Worker (`./setup.sh push-setup`)

The same `worker/` router includes a zero-dependency Web Push hub (`/_toolbox/push/*` + a 15-minute Cron Trigger, configurable via `PUSH_CRON` or disabled via `DISABLE_PUSH=1`) backed by Cloudflare Workers KV. Because it runs at the Cloudflare edge, daily check-in notifications fire on time on **Android Chrome**, **Desktop browsers**, and **iOS 16.4+ Home Screen PWAs** even when the GCE VM is powered off — and apps ping `/_toolbox/push/mark-done` so reminders skip automatically once you check in.

One KV namespace and one VAPID keypair serve the entire suite (`app_key`: `health`, `focus`, …):

1. **Create a Cloudflare KV namespace** (once):
   ```bash
   cd worker
   npx cf kv namespaces create --title toolbox-push
   ```
   Note the returned KV namespace ID (`PUSH_KV_ID`).

2. **Generate RFC 8292 VAPID keys and `PUSH_API_TOKEN` into a `chmod 0600` file** (zero external dependencies; prints ONLY `VAPID_PUBLIC_KEY` and secret-free commands — never prints `VAPID_PRIVATE_KEY` or `PUSH_API_TOKEN`):
   ```bash
   ./setup.sh push-setup --json
   # Optional: --write-env PATH, --app health, --dry-run
   ```

3. **Upload the four Worker secrets via stdin** (using the exact `worker_secrets_update` commands returned by `./setup.sh push-setup --json`):
   ```bash
   (
     set -euo pipefail
     cd worker
     grep '^PUSH_API_TOKEN='    ../.setup/push-secrets.env | cut -d= -f2- | tr -d '\n' | npx cf workers secrets update PUSH_API_TOKEN    --worker wake-hub-router --type secret_text
     grep '^VAPID_PUBLIC_KEY='  ../.setup/push-secrets.env | cut -d= -f2- | tr -d '\n' | npx cf workers secrets update VAPID_PUBLIC_KEY  --worker wake-hub-router --type secret_text
     grep '^VAPID_PRIVATE_KEY=' ../.setup/push-secrets.env | cut -d= -f2- | tr -d '\n' | npx cf workers secrets update VAPID_PRIVATE_KEY --worker wake-hub-router --type secret_text
     printf '%s' 'mailto:admin@example.com' | npx cf workers secrets update VAPID_SUBJECT --worker wake-hub-router --type secret_text
   )
   ```
   *(Replace `mailto:admin@example.com` with your contact URI or `https://health.example.com`.)*

4. **Deploy `worker/` with `PUSH_KV_ID` while preserving ALL configured `APP_ROUTES`:**
   ```bash
   PUSH_KV_ID=YOUR_KV_NAMESPACE_ID ./ops/generated/worker-deploy.sh
   ```
   *(Or run the `worker_deploy` command from `./setup.sh push-setup --json` with `PUSH_KV_ID=YOUR_KV_NAMESPACE_ID` prefixed.)*

5. **Wire `PUSH_API_TOKEN` + `VAPID_PUBLIC_KEY` into the app's `.env`** (never copy `VAPID_PRIVATE_KEY`, which stays strictly on Cloudflare Worker), delete the staging file, and reload:
   ```bash
   .venv/bin/python -c '
   from pathlib import Path
   from suite.envfile import parse_env_file, upsert_env_file
   src = parse_env_file(Path(".setup/push-secrets.env"))
   upsert_env_file(
       Path("apps/health-tracker/.env"),
       {"PUSH_API_TOKEN": src["PUSH_API_TOKEN"], "VAPID_PUBLIC_KEY": src["VAPID_PUBLIC_KEY"]},
       ensure_app_secret=False,
   )
   '
   rm -f .setup/push-secrets.env
   ./setup.sh reload --app health --json
   ```
   *(`PUSH_WORKER_URL` defaults to `HEALTH_ORIGIN` automatically on HTTPS.)*
   Open **Settings → Push Reminders**, tap **Enable on This Device**, and tap **Send Test Notification**. On iOS/iPadOS, add Health to the Home Screen first (**Share → Add to Home Screen**) before enabling notifications.

   > **Subscription lifecycle & troubleshooting:** Routine `sw.js` or app updates keep your existing push subscription intact. However, **installing/reinstalling a Home Screen PWA (Android WebAPK or iOS PWA)**, **clearing browser/site data**, **rotating `VAPID_PUBLIC_KEY`/`VAPID_PRIVATE_KEY`**, or routine FCM/APNs token expiration (`404`/`410`) invalidates the old endpoint (and the Worker cron removes expired entries from `PUSH_KV`). Health Tracker reconciles active Worker subscriptions automatically and self-heals drifted tokens on the next app open, or you can open **Settings → Push Reminders** and tap **Enable on This Device** → **Send Test Notification** to verify delivery anytime.
