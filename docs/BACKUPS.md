# Backup, Restore & Safe Update Guide (WAL-Safe SQLite + Uploads + Overlay)

All Personal Toolbox apps (see [`catalog.json`](../catalog.json) + optional gitignored `catalog.local.json`) store structured state in **SQLite using WAL mode** (`PRAGMA journal_mode = WAL`) plus persistent uploaded files (`lab-files/`, `statements/`, `topics/`, `trips/`, `org-docs/`, `lessons/`) and any local drop-in customizations (`data/custom_*`, including `custom_prompt.md`, `custom_parsers.py`, and `custom_broker_parsers.py`).

Copying live SQLite WAL files with raw `rsync` can produce a torn or corrupt database if a write happens mid-copy. `./setup.sh backup` solves this safely with zero downtime, atomic `fcntl.flock` locking (`.setup/backup.lock` + `/run/suite-backup/active.lock` so idle auto-shutdown never interrupts a backup), and per-scope content digests (`digests_by_scope`) so `--if-changed` works accurately for both full-suite and single-app runs.

## What Gets Backed Up

1. **Every enabled app's SQLite database (WAL-safe):** Snapshotted online via Python's `sqlite3.Connection.backup()`, verified with `PRAGMA integrity_check`, and hashed with SHA-256.
2. **Persistent user files & local drop-in overrides** (driven by each app's `backup.include_globs` in `catalog.json` / `catalog.local.json`):
   - Every bundled and local app automatically includes `data/custom_*` (preserving `custom_prompt.md`, custom CSV parsers, and personal external connector directories like `data/custom_<slug>/` while automatically excluding secret filenames such as `.env`, `*.key`, `*api_key*`, `*secret*`, `*token*`, `*credential*`, and `__pycache__`).
   - App-specific uploads include `study` (`data/users/*/topics/**`), `travel` (`data/trips/**`), `portfolio` (`data/users/*/statements/**`), `health` (`data/users/*/lab-files/**`), `giving` (`data/users/*/org-docs/**`), and `learn` (`data/users/*/lessons/**`).
   - Ephemeral directories and WAL sidecars (`workspace/`, `parse-jobs/`, `categorize-jobs/`, `gemini-state/`, `tts/`, `recordings/`, `*.db-wal`, `*.db-shm`) are excluded automatically.
3. **Toolbox configuration, local-app source code, rendered ops & repo overlay (`toolbox-git-overlay/`):**
   - Non-secret `.setup/` files (`answers.json`, `backup.json`, `deploy.json`).
   - Optional gitignored **`catalog.local.json`** (custom local apps & port/metadata overrides).
   - **Sanitized source code for local-only apps (`local-apps/<key>/`):** Any app registered in `catalog.local.json` (not in tracked `catalog.json`) — such as personal apps under `apps-local/<key>/` — has its source tree snapshotted and SHA-256 verified automatically (preserving `.env.example` and `.gitignore` while automatically stripping `.env*`, `.venv/`, `.git/`, `data/`, caches, `*.egg-info/`, and secret filenames). Code edits update `content_digest` so `--if-changed` captures them automatically, and `--restore-overlay` restores `catalog.local.json` and local-app source **before** restoring DBs for one-pass disaster recovery onto a fresh machine.
   - Non-secret rendered **`ops/generated/`** files (systemd units, `cloudflared-config.yml`, `apply-host.sh`, `worker-deploy.sh`, `apps.json` — automatically filtering out any `.env`, `*.env`, `*.key`, `*.pem`, `*.p12`, `*.age`, `*secret*`, `*token*`, or `*credential*` files).
   - Allowlist JSON files from the **effective `allowlist_dir`** (resolved in order: `allowlist_dir` in `.setup/answers.json` → parent of `ALLOWLIST_FILE` in configured app `.env` files → `/var/lib/wake-hub/allowlists` when `wake_mode == "gce"` → `~/.config/toolbox/allowlists`).
   - Git state: `overlay-meta.json` (HEAD SHA, branch, dirty flag), `local-uncommitted.patch` when tracked files have uncommitted edits, and `unpushed-commits.bundle` containing unpushed local commits ahead of upstream `@{u}` — or, for local branches such as `custom/*` without an upstream tracking branch, automatically falling back to `git merge-base HEAD origin/main` (or `origin/master`).
4. **Secrets hygiene:** `.env` files (API keys, `APP_SECRET_KEY`s, bridge tokens) are **excluded by default**. Keep your API keys and OAuth client ID in your password manager (or export a passphrase-encrypted `.env` backup separately when needed).

---

## Recommended Setup on GCE: Private IAM-Locked Versioned GCS Bucket

Create a **dedicated private versioned bucket** (separate from any Wake Portal config bucket) from your GCP admin machine:

```bash
PROJECT_ID="YOUR_GCP_PROJECT"
BUCKET="gs://${PROJECT_ID}-toolbox-backups"
VM_SA="YOUR_VM_SERVICE_ACCOUNT@${PROJECT_ID}.iam.gserviceaccount.com"

# 1. Create a private, uniform-access bucket with object versioning enabled
gcloud storage buckets create "$BUCKET" \
  --project="$PROJECT_ID" \
  --location=us-central1 \
  --uniform-bucket-level-access \
  --public-access-prevention

gcloud storage buckets update "$BUCKET" --versioning

# 2. Keep 90 days of noncurrent object versions (protects against accidental deletes/corruption)
cat <<'EOF' > /tmp/toolbox-backup-lifecycle.json
{
  "rule": [
    {
      "action": {"type": "Delete"},
      "condition": {"daysSinceNoncurrentTime": 90, "isLive": false}
    }
  ]
}
EOF
gcloud storage buckets update "$BUCKET" --lifecycle-file=/tmp/toolbox-backup-lifecycle.json
rm -f /tmp/toolbox-backup-lifecycle.json

# 3. Grant the VM service account least-privilege object access on THIS bucket only
gcloud storage buckets add-iam-policy-binding "$BUCKET" \
  --member="serviceAccount:${VM_SA}" \
  --role="roles/storage.objectUser"
```

Then configure `.setup/backup.json` (or via the `"backup"` block in `.setup/answers.json`):

```json
{
  "enabled": true,
  "backend": "gcs",
  "target": "gs://YOUR_GCP_PROJECT-toolbox-backups",
  "gcloud_account": "YOUR_VM_SERVICE_ACCOUNT@YOUR_GCP_PROJECT.iam.gserviceaccount.com",
  "encrypt": "none"
}
```

### Optional Client-Side Zero-Knowledge Encryption (`age`)

If you want financial and health backups encrypted **before** leaving your host (so not even bucket IAM admins can read them):

1. Install [`age`](https://github.com/FiloSottile/age) and generate a keypair on your personal laptop/password manager (do **not** store the private key on the server):
   ```bash
   age-keygen -o toolbox-backup-key.txt
   # Save toolbox-backup-key.txt in your password manager!
   # Copy ONLY the public key line (`age1...`) into .setup/backup.json:
   ```
2. Set `"encrypt": "age"` and `"age_recipient": "age1..."` in `.setup/backup.json`.
3. Every backup creates a timestamped `toolbox-backup-YYYYMMDDTHHMMSSZ.tar.gz.age` snapshot encrypted strictly with your public key.

---

## Alternative Backends (Home Server / VPS) — Full Backup & Restore Parity

All four backends support **both** `./setup.sh backup` and `./setup.sh restore` (plaintext `/latest` snapshots and `.tar.gz.age` encrypted archives):

- **`gcs`:** `"backend": "gcs"`, `"target": "gs://YOUR_PROJECT-toolbox-backups"`
- **`rclone`** (Google Drive, Backblaze B2, Cloudflare R2, S3): `"backend": "rclone"`, `"target": "gdrive:toolbox-backups"` (restore via `--from gdrive:toolbox-backups` or `--from rclone://gdrive:toolbox-backups`, optional `--backend rclone`)
- **`rsync`** (SSH NAS / second Linux box): `"backend": "rsync"`, `"target": "backup@nas.local:/volume1/toolbox-backups"` (restore via `--from backup@nas.local:/volume1/toolbox-backups` or `--from rsync://...`, optional `--backend rsync`)
- **`local`** (attached USB drive / local snapshot dir): `"backend": "local"`, `"target": "/mnt/backup/toolbox"`

### Single-app backups and restore compatibility

Plaintext backups share a manifest across apps. A single-app run updates the selected data and the suite overlay, preserves the other apps, and recalculates change detection for previously backed-up scopes. Local backups swap the completed tree into place. Remote single-app backups alternate between two locations under `latest/` and publish `manifest.json` last. This can temporarily retain a second copy of changed files. Use a current Toolbox restore command to select the locations recorded in the manifest. A full backup consolidates the tree again.

Backup, restore and pre-update snapshots use the data directory and SQLite path configured for each app. On a new host, configure any custom paths before restoring. The backup does not include the app's `.env`. Use `--dry-run --restore-overlay` to verify the database, uploads and overlay. Restore reinstalls local allowlists only. Portal-managed access stays under the current Wake Portal policy.

---

## Automated Scheduling & Automatic Pre-Update Snapshots

1. **`suite-backup.timer` (`Persistent=true`):** Installed via `sudo ops/generated/apply-host.sh` when backups are enabled; runs daily and catches up shortly after boot if a scheduled run was missed while asleep.
2. **Pre-shutdown backup hook (`toolbox-pre-shutdown-backup`):** On auto-sleeping GCE VMs, right before powering off after 45 min idle, `devbox-idle-shutdown` runs `backup --if-changed`. If nothing changed, it exits in <1 second; if you logged transactions, labs, or notes, it snapshots and syncs before sleeping.
3. **Automatic local pre-update SQLite snapshots (`./setup.sh update`):**
   - If a backup target is configured in `.setup/backup.json`, `./setup.sh update` runs a pre-update `backup --if-changed`.
   - Even when **no** remote backup target is configured, `./setup.sh update` automatically takes a verified WAL-safe local SQLite snapshot of every configured app under **`.setup/pre-update-snapshots/<timestamp>/`** (`chmod 600`, `PRAGMA integrity_check` verified, retaining the 3 most recent snapshots) before pulling `git pull --ff-only`, refreshing root/app `.venv`s (including `packages/toolbox-core`), running tests, validating custom hooks, checking `docker/` drift, and restarting active `systemd --user` (zero `sudo`) or `system` units! Pass `--skip-backup` to bypass.

---

## Commands: Backup, Verify, Restore & Overlay Recovery

```bash
# Run an immediate backup now (optional: --app <key> --dry-run --force)
./setup.sh backup --json

# Only upload if DBs, files, or overlay changed since the last run for this scope
./setup.sh backup --if-changed --json

# Inspect configured backend, last backup timestamp, sizes, and integrity status
./setup.sh backup status --json

# Dry-run restore across any backend (verifies SHA-256 checksums, SQLite integrity & available overlay)
./setup.sh restore --from gs://YOUR_GCP_PROJECT-toolbox-backups --dry-run --restore-overlay --json
./setup.sh restore --from gdrive:toolbox-backups --backend rclone --dry-run --json
./setup.sh restore --from backup@nas.local:/volume1/toolbox-backups --backend rsync --dry-run --json

# Restore a single app (automatically stops active systemd --user service with zero sudo,
# saves .pre-restore-<ts> copy, restores DB + files, and restarts)
./setup.sh restore --from gs://YOUR_GCP_PROJECT-toolbox-backups --app spending --json

# Restore apps AND toolbox overlay (.setup/{answers,backup,deploy}.json, catalog.local.json,
# local-only app source code under apps-local/, and locally managed allowlist JSONs — saving .pre-restore-<ts> copies)
./setup.sh restore --from gs://YOUR_GCP_PROJECT-toolbox-backups --restore-overlay --json

# Restore an age-encrypted archive from any backend
./setup.sh restore --from /path/to/toolbox-backup-*.tar.gz.age --age-identity /path/to/toolbox-backup-key.txt --json
```

> **Restore service-safety note:** On rootless `systemd --user` installs, restore stops and restarts active app services automatically with zero `sudo`. On legacy `system` systemd installs, restore attempts non-interactive `sudo -n systemctl stop`; if passwordless `sudo` isn't enabled, it aborts **before modifying any database** and prints the exact `sudo systemctl stop ... && ./setup.sh restore ... && sudo systemctl start ...` command.
