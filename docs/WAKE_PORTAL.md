# Optional Wake Portal, Cloudflare Worker & VM Host Sync

If you host Personal Toolbox on an **always-on home mini PC or VPS**, you do **not** need this layer — use local allowlists (`./setup.sh users`) and Cloudflare Tunnel directly.

If you host Toolbox on an **on-demand GCE VM** that auto-stops after idle inactivity to minimize cloud costs, deploy the three companion components included in this repository:

- **`portal/` (Cloud Run):** Always-on FastAPI service behind `https://wake.example.com` providing Google Sign-In, a user-filtered app chooser with live `/healthz` probes, zero-friction auto-wake (`/?next=<app>`), super-admin allowlist editor (`/admin` backed by versioned GCS `apps.json`), AI improvement feedback inbox (`/feedback`, backed by optional `GCS_FEEDBACK_OBJECT` or `LOCAL_FEEDBACK_FILE`), and pull-only `/internal/allowlists` (`ETag` + `SYNC_TOKEN`).
- **`worker/` (Cloudflare Worker):** Routes all app hostnames in `APP_ROUTES`, passes traffic straight through when awake, and redirects HTTP `530` HTML `GET` requests to `WAKE_URL?next=<appKey>` when asleep.
- **`host/` (GCE VM glue):**
  - `host/allowlist_sync.py` + `wake-hub-sync.{service,timer}`: Pulls `/internal/allowlists` on boot and every 30s, atomically writing `/var/lib/wake-hub/allowlists/<app>.json` (`0600`).
  - `host/devbox-idle-shutdown` + `devbox-idle-shutdown.{service,timer}`: Powers off after 45 min idle (watching `/run/*/last-active`, sandbox Docker containers, SSH, active backups, and load) with an optional pre-shutdown `--if-changed` backup hook.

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

## 2. Deploy `portal/` to Cloud Run

Root `Dockerfile` and `.dockerignore` package **only** `portal/` so source deploys from the monorepo root remain fast and minimal.

First, generate `APP_SECRET_KEY` and `SYNC_TOKEN` and pipe them directly into Google Cloud Secret Manager via stdin — **never** pass secrets in command-line arguments (`--set-env-vars`) or print them into chat:

```bash
gcloud secrets create wake-hub-app-secret --project=YOUR_PROJECT --replication-policy=automatic
python3 -c 'import secrets, sys; sys.stdout.write(secrets.token_hex(32))' | \
  gcloud secrets versions add wake-hub-app-secret --project=YOUR_PROJECT --data-file=-

gcloud secrets create wake-hub-sync-token --project=YOUR_PROJECT --replication-policy=automatic
python3 -c 'import secrets, sys; sys.stdout.write(secrets.token_hex(32))' | \
  gcloud secrets versions add wake-hub-sync-token --project=YOUR_PROJECT --data-file=-
```

Then deploy `portal/` passing only non-secret configuration via `--set-env-vars` and mounting secrets via `--set-secrets`:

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

`./setup.sh --agent` generates `ops/generated/worker-deploy.sh` with the exact `APP_ROUTES` for every enabled app from `catalog.json` — run `./ops/generated/worker-deploy.sh` directly whenever possible. To deploy manually, include **all** of your configured apps from `catalog.json`:

```bash
cd worker
npm install
CLOUDFLARE_ZONE=example.com \
WAKE_URL=https://wake.example.com/ \
APP_ROUTES='{"study.example.com":"study","travel.example.com":"travel","portfolio.example.com":"portfolio","spending.example.com":"spending","health.example.com":"health","focus.example.com":"focus","language.example.com":"language","giving.example.com":"giving","tax.example.com":"tax"}' \
npm run deploy
```

## 4. Install Allowlist Sync & Idle Auto-Shutdown on the GCE VM

Pull `SYNC_TOKEN` directly from Secret Manager into `/etc/wake-hub/sync.env` (`chmod 0600`) without printing it to stdout:

```bash
sudo install -m 0755 host/allowlist_sync.py /usr/local/bin/wake-hub-sync
sudo install -m 0755 host/devbox-idle-shutdown /usr/local/sbin/devbox-idle-shutdown
sudo mkdir -p /etc/wake-hub
{
  printf 'WAKE_HUB_URL=https://wake.example.com\n'
  printf 'SYNC_TOKEN='
  gcloud secrets versions access latest --secret=wake-hub-sync-token --project=YOUR_PROJECT
  printf '\n'
} | sudo tee /etc/wake-hub/sync.env >/dev/null
sudo chmod 0600 /etc/wake-hub/sync.env
sudo chown YOUR_USER:YOUR_USER /etc/wake-hub/sync.env

sed "s/YOUR_USER/$(id -un)/g" host/wake-hub-sync.service | sudo tee /etc/systemd/system/wake-hub-sync.service >/dev/null
sudo cp host/wake-hub-sync.timer /etc/systemd/system/wake-hub-sync.timer
sudo cp host/devbox-idle-shutdown.service /etc/systemd/system/devbox-idle-shutdown.service
sudo cp host/devbox-idle-shutdown.timer /etc/systemd/system/devbox-idle-shutdown.timer
sudo systemctl daemon-reload
sudo systemctl enable --now wake-hub-sync.timer devbox-idle-shutdown.timer
sudo systemctl start wake-hub-sync.service
```

---

## 5. Optional: Multi-App Web Push Reminders via Cloudflare Worker

The same `worker/` router also includes a zero-dependency Web Push hub (`/_toolbox/push/*` + a 15-minute Cron Trigger) backed by Cloudflare Workers KV. Because it runs at the Cloudflare edge, daily check-in notifications fire on time on **Android Chrome**, **Desktop browsers**, and **iOS 16.4+ Home Screen PWAs** even when the GCE VM is powered off — and apps can ping `/_toolbox/push/mark-done` so reminders are skipped automatically once you check in.

The Worker is multi-app (`app_key`: `health`, `focus`, …), so one KV namespace and one VAPID keypair serve the entire suite.

1. **Create a Cloudflare KV namespace** (once):
   ```bash
   cd worker
   npx cf kv namespaces create --title toolbox-push
   ```
   Note the returned KV namespace ID (`PUSH_KV_ID`).

2. **Generate VAPID keys and a shared `PUSH_API_TOKEN` directly into a `chmod 0600` file** (never print `VAPID_PRIVATE_KEY` or `PUSH_API_TOKEN` to stdout or paste secrets into chat):
   ```bash
   apps/health-tracker/.venv/bin/python -m app.push_keygen --write-env .setup/push-secrets.env
   ```
   This writes `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, and `PUSH_API_TOKEN` to gitignored `.setup/push-secrets.env` (`0600`) and prints **only** `VAPID_PUBLIC_KEY` plus confirmation to stdout.

3. **Upload the four Worker secrets via stdin** (once; never pass secret values in shell arguments):
   ```bash
   (
     set -euo pipefail
     set -a && source .setup/push-secrets.env && set +a
     cd worker
     printf '%s' "$PUSH_API_TOKEN"          | npx cf workers secrets update PUSH_API_TOKEN    --worker wake-hub-router --type secret_text
     printf '%s' "$VAPID_PUBLIC_KEY"        | npx cf workers secrets update VAPID_PUBLIC_KEY  --worker wake-hub-router --type secret_text
     printf '%s' "$VAPID_PRIVATE_KEY"       | npx cf workers secrets update VAPID_PRIVATE_KEY --worker wake-hub-router --type secret_text
     printf '%s' "mailto:admin@example.com" | npx cf workers secrets update VAPID_SUBJECT     --worker wake-hub-router --type secret_text
   )
   ```
   *(Replace `mailto:admin@example.com` with your contact URI or `https://health.example.com`.)*

4. **Deploy `worker/` with `PUSH_KV_ID` while preserving ALL configured `APP_ROUTES`:**

   > **Important:** Never deploy with a partial 1- or 2-app `APP_ROUTES` map — that overwrites the Worker's route table and breaks wake redirects for your other apps. Reuse `ops/generated/worker-deploy.sh` (which already contains every enabled app from `catalog.json`):

   ```bash
   PUSH_KV_ID=YOUR_KV_NAMESPACE_ID ./ops/generated/worker-deploy.sh
   ```

   If you deploy manually instead, load and merge the full `APP_ROUTES` from `ops/generated/worker-deploy.sh`:
   ```bash
   APP_ROUTES=$(grep -o "APP_ROUTES='[^']*'" ops/generated/worker-deploy.sh | sed "s/^APP_ROUTES='//; s/'$//")
   (
     cd worker
     CLOUDFLARE_ZONE=example.com \
     WAKE_URL=https://wake.example.com/ \
     PUSH_KV_ID=YOUR_KV_NAMESPACE_ID \
     APP_ROUTES="$APP_ROUTES" \
     npm run deploy
   )
   ```

5. **Enable in Health Tracker** (`apps/health-tracker/.env`, `chmod 600`) by copying **only** `PUSH_API_TOKEN` and `VAPID_PUBLIC_KEY` (never `VAPID_PRIVATE_KEY`, which stays strictly on Cloudflare Worker) without printing secrets, then deleting the staging file:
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
   ```
   *(`PUSH_WORKER_URL` defaults to `HEALTH_ORIGIN` automatically on HTTPS.)*
   Restart `health-tracker.service`, open **Meds, Labs & Profile → Push Reminders**, tap **Enable on This Device**, and tap **Send Test Notification**. On iOS/iPadOS, add Health to the Home Screen first (**Share → Add to Home Screen**) before enabling notifications.
