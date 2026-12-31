---
name: toolbox-customize
description: >-
  On-the-fly agent customization and extension skill for Mechadomo apps:
  privacy-safe bank/credit-card/brokerage/DAF CSV parser loop, structured DB
  config (`apply-config`), per-app `custom_prompt.md` overrides, personal
  external connectors (`data/custom_<slug>/`), marker-preserving `AGENTS.md`
  notes, Docker sandbox extensions, AI-captured feedback (`./setup.sh feedback`),
  and scaffolding private `toolbox-core` apps into gitignored `apps-local/` +
  `catalog.local.json`.
---

# Mechadomo — On-the-Fly Customization Skill

Follow [`docs/CUSTOMIZATION.md`](../../../docs/CUSTOMIZATION.md) so customizations stay **privacy-safe, test-backed, backed up automatically, and conflict-free on `./setup.sh update` / `git pull`**.

## Hard Privacy Rule for Financial CSVs

- **NEVER ask the user to paste raw bank, brokerage, or DAF CSV rows into chat.**
- Always run the full offline, privacy-safe local loop:
  ```bash
  ./setup.sh customize inspect-csv /path/to/sample.csv --json
  ./setup.sh customize scaffold --app <spending|portfolio|giving> /path/to/sample.csv --name <slug> --write --json
  ./setup.sh customize test-hooks --app <spending|portfolio|giving> --json
  ./setup.sh customize dry-run --app <spending|portfolio|giving> /path/to/sample.csv --json
  ./setup.sh reload --app <spending|portfolio|giving> --json
  ./setup.sh test --app <spending|portfolio|giving> --json
  ```
  - `inspect-csv` outputs **only** header column names, row/preamble counts, date formats, sign convention (`single_signed` vs `split_debit_credit`), low-cardinality enum values (`Status`, `Type`, `Action`), and built-in dialect match status.
  - `dry-run` executes the app's real parser inside its `.venv` and emits **only** aggregate stats — zero merchant names, descriptions, tickers, organization names, account masks, or individual dollar amounts.

## Upgrade-Safe Customization Hooks

### 1. Drop-In CSV Parsers (`apps/<app>/data/custom_*.py`)
All drop-in hooks live inside gitignored `data/`, are auto-backed up via `data/custom_*` in `catalog.json`, and never conflict on `git pull`:
- **Spending Tracker (`apps/spending-tracker/data/custom_parsers.py`):** Built-ins cover Chase Credit/Checking, Schwab Checking/Brokerage Cash, and generic CSV. Export any of `CUSTOM_CSV_DIALECTS`, `CUSTOM_TRANSFER_PATTERNS`, `CUSTOM_MERCHANT_HINTS`, `CUSTOM_NOISE_PREFIXES`. Watch sign conventions (expenses **negative**, payments/refunds **positive**).
- **Portfolio Planner (`apps/portfolio-planner/data/custom_broker_parsers.py`):** Built-ins cover Fidelity, Vanguard, Schwab, E\*TRADE, and generic CSV. Export `CUSTOM_BROKER_CSV_PARSERS` using canonical keys (`account_name`, `account_mask`, `as_of_date`, `is_cash`); `parse_csv_statement()` normalizes defaults and scrubs PII automatically.
- **Giving Planner (`apps/giving-planner/data/custom_parsers.py`):** Built-ins cover Schwab Charitable / DAFgiving360, Schwab Brokerage share transfers, and generic CSV. Export `CUSTOM_GIVING_DIALECTS` returning `"kind": "grant"` or `"contribution"`.

### 2. Structured WAL-Safe DB Config (`./setup.sh customize apply-config`)
Apply non-secret JSON configuration directly through an app's own WAL-safe `db.py` (supports `--dry-run` and rejects secret-like keys):
```bash
./setup.sh customize apply-config --app <spending|health|habits|giving> config.json --email user@example.com --dry-run --json
./setup.sh customize apply-config --app <spending|health|habits|giving> config.json --email user@example.com --json
```
Supported sections:
- `spending`: `settings` (e.g., `llc_label`), `categories`, `rules`, `user_email`
- `health`: `profile`, `habits`, `meds`, `interventions`, `protocols`, `user_email`
- `habits`: `profile`, `tags`, `medications`, `ideas` / `custom_ideas`, `user_email`
- `giving`: `settings`, `causes`, `user_email`

### 3. AI Prompt Overrides, Workspace Notes & Personal External Connectors
- **Per-app AI prompt override:** Create gitignored `apps/<app>/data/custom_prompt.md` (or `apps-local/<app>/data/custom_prompt.md`) in any app (`toolbox_core.overrides.load_custom_prompt()`, mtime-cached hot reload, backed up via `data/custom_*`).
- **Marker-preserving workspace notes (`study` & `travel`):** Add personal instructions below `<!-- toolbox:user-notes -->` in workspace `AGENTS.md` files (`toolbox_core.overrides.merge_managed_markdown()` preserves everything below the marker across regenerations).
- **Personal external connectors & sync scripts (`apps/<app>/data/custom_<slug>/`):** When the user asks to connect a Toolbox app to a personal external service/API/MCP, **never** commit the connector script, example manifest, or tests into tracked `apps/<app>/scripts/` or `apps/<app>/tests/` unless the user explicitly asks for a general public Toolbox feature. Instead:
  - Put the connector script, non-secret `manifest.json`, local state DB (use `PRAGMA journal_mode = DELETE;` so file copies never drop uncheckpointed WAL rows), and optional local tests inside gitignored **`apps/<app>/data/custom_<slug>/`** — automatically backed up and restored via `data/custom_*` in `catalog.json` (while `suite/backup.py` excludes secrets and `__pycache__`).
  - Keep API keys/tokens **outside backups** in **`~/.config/toolbox/secrets/<slug>.key`** (`chmod 700` dir, `chmod 600` file).
  - Write optional systemd `.service`/`.timer` units into gitignored `ops/generated/` (backed up in `toolbox-git-overlay/ops-generated/`) and install them under `~/.config/systemd/user/`.

### 4. Extensible Docker Sandbox
Extend the shared sandbox image without editing tracked `docker/agent.Dockerfile`:
- **Extra packages (`.setup/sandbox.json`):** Set `{"extra_apt_packages": [...], "extra_pip_packages": [...]}` (passed as `EXTRA_APT_PACKAGES`/`EXTRA_PIP_PACKAGES` by `./setup.sh build-image`).
- **Custom layer (`docker/agent.local.Dockerfile`):** Gitignored Dockerfile; when its `FROM` references `study-agent:latest`, `suite-agent:latest`, or `${BASE_IMAGE}`, `./setup.sh build-image` builds the base image first and stacks your layer on top.
- **Read-only helper binaries (`~/.config/toolbox/sandbox-bin`):** Automatically bind-mounted to `/usr/local/toolbox-bin:ro` by `toolbox_core.sandbox.build_docker_sandbox_args()` whenever the host directory exists (zero image rebuild needed).

### 5. Reviewing & Resolving Agent-Captured Feedback (`./setup.sh feedback`)
Sandboxed AI advisors across all bundled apps can invoke `toolbox-feedback` to log PII-scrubbed capability gaps, parser issues, or user feature requests:
```bash
./setup.sh feedback --json                                              # default action: list open items
./setup.sh feedback list --app spending --trigger user_request --json
./setup.sh feedback list --local --json                                 # read local store/outbox directly
./setup.sh feedback resolve <item_id> --status done --notes "Fixed in custom_parsers.py" --json
```

### 6. Scaffolding a New App or Making Deeper Source Edits
- **New custom app (recommended, zero merge conflicts):** Pair this skill with `toolbox-ux` and `toolbox-hosting`, then run:
  ```bash
  ./setup.sh scaffold <key> --name "Display Name" --tagline "..." --json
  ./setup.sh test --app <key> --json
  ```
  `scaffold` builds a `packages/toolbox-core`-backed app under gitignored **`apps-local/<key>/`** (also seeding a secret-safe `apps-local/.gitignore` so you can optionally `git init` `apps-local/` as your own private repo) and registers it in gitignored **`catalog.local.json`** (picking the next unused `:8210+` port and unused jewel accent automatically; pass `--tracked` only if building a bundled app under `apps/<key>/`). `./setup.sh backup` automatically snapshots local-only app source code (stripping `.env*`, `.venv`, `.git`, `data/`, and caches) alongside databases and restores both in one pass via `--restore-overlay`, while `./setup.sh update` pulls upstream platform/scaffolding improvements cleanly with zero merge conflicts! Because the `⊞` Suite Switcher and Wake Portal accents are catalog-driven, **no edits to sibling `config.py` files or `portal/static/*` are required**.
- **Source edits to existing apps:** Create a clean local branch (`git checkout -b custom/my-setup`) — `./setup.sh backup` automatically bundles unpushed local commits (using `origin/main` fallback when no upstream is tracked) in `toolbox-git-overlay/`. Follow root `ruff.toml` and `.python-version` (`3.12`), and verify with `./setup.sh test --app <key> --json`.
- **Opt-in Public Item Sharing plug-in (for any bundled or `apps-local/` app):** Mix `ShareStoreMixin` into the app's SQLite DB class, define `card_builders` returning typed `ShareCard` instances (`toolbox_core.shares`), call `register_share_routes()` in `create_app()` (auto-wires **Settings → This App → Public Sharing** and reads suite-wide `share_name` from **Settings → Suite**), wire item Share buttons to `openShareModal()` from `"toolbox-ui"`, add `"SHARE_API_TOKEN"` to `optional_secrets` in `catalog.json` / `catalog.local.json`, and run `./setup.sh share-setup --app <key> --apply-apps --json`.
