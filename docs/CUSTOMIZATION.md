# Customizing Personal Toolbox On the Fly (With Your AI Agent)

Personal Toolbox is intentionally built to be **tailored to your life by an AI coding assistant** — without leaking private financial data into chat transcripts and without creating painful `git pull` merge conflicts later.

## Upgrade-Safe Customization Layers

Every customization layer below lives in gitignored `data/`, `.setup/`, `~/.config/toolbox/`, `apps-local/`, or `catalog.local.json` so **`git pull` / `./setup.sh update` never conflicts** and **`./setup.sh backup` captures your customizations and personal app code automatically**:

1. **UI preferences & structured WAL-safe config (`./setup.sh customize apply-config`):**
   - Configure categories, merchant rules, business/LLC label (`llc_label`), daily habits, meds, protocols, focus tags/experiment ideas, and giving causes either in the UI / via AI Advisor 1-click proposals OR declaratively via `./setup.sh customize apply-config`.
2. **Per-app AI prompt & workspace notes overrides:**
   - `apps/<app>/data/custom_prompt.md` (or `apps-local/<app>/data/custom_prompt.md`) — mtime-cached by `toolbox_core.overrides.load_custom_prompt()` and appended cleanly to advisor/studio instructions across all apps (gitignored & auto-backed up via `data/custom_*`).
   - `<!-- toolbox:user-notes -->` in `study` (`apps/study-studio`) and `travel` (`apps/travel-planner`) workspace `AGENTS.md` files — `toolbox_core.overrides.merge_managed_markdown()` regenerates managed instructions while preserving anything you write below `<!-- toolbox:user-notes -->`.
3. **Drop-in CSV parser hooks (`apps/<app>/data/custom_*.py`):**
   - Spending Tracker: `apps/spending-tracker/data/custom_parsers.py`
   - Portfolio Planner: `apps/portfolio-planner/data/custom_broker_parsers.py`
   - Giving Planner: `apps/giving-planner/data/custom_parsers.py`
4. **Personal external connectors & sync scripts (`apps/<app>/data/custom_<slug>/`):**
   - Keep personal third-party sync scripts, manifests, and small state DBs (using `PRAGMA journal_mode = DELETE;` for file-copy backup safety) inside gitignored `apps/<app>/data/custom_<slug>/` rather than tracked `apps/*/scripts/` or `apps/*/tests/`. `./setup.sh backup` and `restore` capture `data/custom_*` automatically while stripping secret files (`*.key`, `*api_key*`, `*secret*`, `*token*`, `*credential*`, `.env`) and `__pycache__`. Store API keys outside backups in `~/.config/toolbox/secrets/` (`chmod 600`) and optional systemd units in gitignored `ops/generated/`.
5. **Extensible Docker sandbox (`docker/agent.local.Dockerfile`, `.setup/sandbox.json`, `~/.config/toolbox/sandbox-bin`):**
   - Add extra `apt`/`pip` packages, custom Dockerfile layers, or read-only helper scripts without touching tracked `docker/agent.Dockerfile`.
6. **Private local apps (`./setup.sh scaffold` → `apps-local/` + `catalog.local.json`):**
   - Scaffold new `packages/toolbox-core`-backed personal apps into gitignored `apps-local/<key>/` registered in gitignored `catalog.local.json` — automatically backed up (source code + SQLite DB) by `./setup.sh backup`, optional to version-control in your own nested private Git repo (`git -C apps-local init`), and 100% conflict-free when pulling upstream platform/scaffolding updates via `./setup.sh update`!

---

## 1. Privacy-Safe CSV Customization Loop (Never Paste Statements into Chat)

When adding a bank, credit card, brokerage, or DAF CSV that isn't built in (e.g., Amex, Capital One, Bank of America, Wells Fargo, Citi, Apple Card, Discover, Mercury, Ramp, IBKR, Robinhood, Betterment, Fidelity Charitable, Vanguard Charitable, TIAA, TSP), run the full local loop:

```bash
# 1. Inspect CSV structure locally (zero merchant names, account numbers, or dollar amounts)
./setup.sh customize inspect-csv /path/to/export.csv --json

# 2. Generate a schema-compliant data/custom_*.py stub tailored to the inspected columns
./setup.sh customize scaffold --app spending /path/to/export.csv --name amex_card --write --json
# (Pass --overwrite to replace an existing custom hook file; omit --write to preview first)

# 3. Validate syntax, exports, and synthetic-row contract
./setup.sh customize test-hooks --app spending --json

# 4. Dry-run the app's real parser in its .venv against the real CSV (returns ONLY aggregate stats!)
./setup.sh customize dry-run --app spending /path/to/export.csv --json

# 5. Reload the app (validates hooks, restarts service, waits for /healthz) & run tests
./setup.sh reload --app spending --json
./setup.sh test --app spending --json
```

Both `inspect-csv` and `dry-run` are strictly privacy-safe:
- `inspect-csv` (optional `--max-rows N`, default `500`) outputs **only** header row index, preamble line count, normalized column names, detected date format(s), amount layout (`single_signed`, `split_debit_credit`, `split_withdrawal_deposit`) and sign counts, low-cardinality enum values (`Status`, `Type`, `Action`, `Category`), and whether a built-in Spending, Portfolio, or Giving dialect already matches.
- `dry-run` runs the app's real parser inside its `.venv` and emits **only** aggregate counts/totals/date spans — never merchant descriptions, tickers, organization names, account masks, or individual dollar amounts.

---

## 2. Drop-In CSV Hook Contracts

### Spending Tracker (`apps/spending-tracker/data/custom_parsers.py`)

Built-in dialects handle **Chase Credit Card**, **Chase Personal/Business Checking**, **Schwab Checking**, **Schwab Brokerage Cash**, and a **generic fallback**. Export any of these optional symbols:

```python
"""Local custom bank/card CSV parsers for Spending Tracker (gitignored & backed up)."""
from __future__ import annotations

import re
from app.parsers import parse_date, parse_money


def _match_amex(cols: set[str]) -> bool:
    return {"date", "description", "amount"}.issubset(cols) and (
        "card member" in cols or "extended details" in cols
    )


def _parse_amex_row(rec: dict[str, str]) -> dict | None:
    tx_date = parse_date(rec.get("date", ""))
    raw_amt = parse_money(rec.get("amount"))
    if not tx_date or raw_amt is None:
        return None
    # Amex exports charges as POSITIVE and payments/credits as NEGATIVE;
    # Spending Tracker expects expenses NEGATIVE and inflows POSITIVE:
    return {
        "tx_date": tx_date,
        "posted_date": tx_date,
        "raw_description": rec.get("description", ""),
        "amount_usd": round(-raw_amt, 2),
        "source_category": rec.get("category", ""),
        "source_type": "",
        "memo": rec.get("extended details", ""),
        "check_number": "",
    }


CUSTOM_CSV_DIALECTS = [
    {"name": "amex_card", "match": _match_amex, "parse_row": _parse_amex_row},
]

# Optional extra bank-specific transfer/CC-payment keywords
CUSTOM_TRANSFER_PATTERNS = [
    re.compile(r"(?i)\b(amex\s+epayment|autopay\s+payment\s*-\s*thank\s+you)\b"),
]

# Optional extra merchant prefixes to strip before normalization
CUSTOM_NOISE_PREFIXES = [
    r"^APLPAY\s+",
]

# Optional extra deterministic merchant -> category hints
CUSTOM_MERCHANT_HINTS = {
    "personal": [
        (re.compile(r"(?i)\b(local\s+co-?op)\b"), "groceries"),
    ],
    "llc": [],
}
```

### Portfolio Planner (`apps/portfolio-planner/data/custom_broker_parsers.py`)

Built-in parsers handle **Fidelity**, **Vanguard**, **Schwab**, **E\*TRADE**, and generic CSVs. Export `CUSTOM_BROKER_CSV_PARSERS`:

```python
"""Local custom brokerage CSV parsers for Portfolio Planner (gitignored & backed up)."""
from __future__ import annotations

from typing import Any


def parse_my_broker(raw_bytes: bytes, filename: str) -> dict[str, Any] | None:
    """Return a parsed statement dict matching parse_csv_statement(), or None if not this broker."""
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    if "MyBroker Header Marker" not in text[:500]:
        return None
    return {
        "accounts": [
            {
                "account_name": "MyBroker Individual",
                "institution": "MyBroker",
                "account_mask": "****1234",
                "as_of_date": "2026-12-31",
                "holdings": [
                    {
                        "ticker": "VT",
                        "name": "Vanguard Total World Stock ETF",
                        "shares": 100.0,
                        "price_usd": 120.0,
                        "market_value_usd": 12000.0,
                        "cost_basis_usd": 10500.0,
                        "is_cash": False,
                    }
                ],
            }
        ],
    }


CUSTOM_BROKER_CSV_PARSERS = [parse_my_broker]
```

Prefer the canonical keys above (`account_name`, `account_mask`, `as_of_date`, `is_cash`). `parse_csv_statement()` automatically normalizes missing fields and scrubs PII (account numbers, SSNs, emails, phone numbers) before staging.

### Giving Planner (`apps/giving-planner/data/custom_parsers.py`)

Built-in dialects handle **Schwab Charitable / DAFgiving360** (Grant History, Contribution History, Positions Snapshot, Combined Activity), **Schwab Brokerage charitable share transfers**, and generic CSVs (plus interactive column mapping in the UI). Export `CUSTOM_GIVING_DIALECTS`:

```python
"""Local custom DAF / giving CSV parsers for Giving Planner (gitignored & backed up)."""
from __future__ import annotations

from app.parsers import parse_date, parse_money


def _match_fidelity_daf(cols: set[str]) -> bool:
    return {"grant date", "organization name", "grant amount"}.issubset(cols)


def _parse_fidelity_daf_row(rec: dict[str, str]) -> dict | None:
    gdate = parse_date(rec.get("grant date", ""))
    amt = parse_money(rec.get("grant amount"))
    org = rec.get("organization name", "").strip()
    if not gdate or not org or amt is None or amt == 0:
        return None
    return {
        "kind": "grant",  # "grant" or "contribution"
        "grant_date": gdate,
        "paid_date": parse_date(rec.get("paid date", "")) or "",
        "org_name": org,
        "ein": rec.get("ein", ""),
        "amount_usd": round(abs(amt), 2),
        "channel": "daf",
        "status": "paid",
        "designation": rec.get("designation", ""),
        "external_ref": rec.get("grant id", ""),
        "memo": "",
    }


CUSTOM_GIVING_DIALECTS = [
    {"name": "fidelity_charitable", "match": _match_fidelity_daf, "parse_row": _parse_fidelity_daf_row},
]
```

Return `"kind": "grant"` or `"kind": "contribution"` (with `contrib_date`, `fmv_usd`, `asset_kind`, `symbol`, `shares`), or `None` to skip a row. Validate across one or multiple apps:

```bash
./setup.sh customize test-hooks --app spending --app portfolio --app giving --json
```

---

## 3. Structured Non-Secret Config (`apply-config`) & Custom Prompts

### Structured WAL-Safe Config (`./setup.sh customize apply-config`)

Apply non-secret JSON configuration cleanly through an app's own WAL-safe `db.py` (supports `--dry-run` validation and rejects any secret-like keys):

```bash
./setup.sh customize apply-config --app spending my-spending-config.json --email you@gmail.com --dry-run --json
./setup.sh customize apply-config --app spending my-spending-config.json --email you@gmail.com --json
```

Supported apps and top-level JSON sections:
- **`spending`:** `settings` (e.g. `llc_label`, opaque threshold), `categories`, `rules`, `user_email`
- **`health`:** `profile`, `habits`, `meds`, `interventions`, `protocols`, `user_email`
- **`focus`:** `profile`, `tags`, `medications`, `ideas` / `custom_ideas`, `user_email`
- **`giving`:** `settings`, `causes`, `user_email`

### Per-App AI Prompt Override (`apps/<app>/data/custom_prompt.md`)

Drop a gitignored Markdown file at `apps/<app>/data/custom_prompt.md` in any bundled app to tailor advisor tone, terminology, guardrails, or personal conventions. `toolbox_core.overrides.load_custom_prompt()` caches it by `mtime` + size (hot-reloads without restarting) and `./setup.sh backup` includes it automatically via `data/custom_*`.

### Marker-Preserving Workspace Notes (`<!-- toolbox:user-notes -->`)

In **Study Studio** (`study`) and **Travel Planner** (`travel`), workspace `AGENTS.md` files are regenerated automatically as trips/topics evolve. Anything placed below the `<!-- toolbox:user-notes -->` HTML comment marker is preserved verbatim across regenerations via `toolbox_core.overrides.merge_managed_markdown()`.

---

## 4. Extensible Docker Sandbox (Zero Tracked Dockerfile Edits)

Every app shares the sandboxed container image built by `./setup.sh build-image` and invoked through `toolbox_core.sandbox.build_docker_sandbox_args()`. Extend the sandbox without modifying tracked `docker/agent.Dockerfile`:

1. **Extra `apt` / `pip` packages (`.setup/sandbox.json`):** Create gitignored `.setup/sandbox.json` and rerun `./setup.sh build-image`:
   ```json
   {
     "extra_apt_packages": ["graphviz", "sqlite3"],
     "extra_pip_packages": ["polars", "tabulate"]
   }
   ```
   `./setup.sh build-image` passes these as `EXTRA_APT_PACKAGES` and `EXTRA_PIP_PACKAGES` build args to `docker/agent.Dockerfile`.
2. **Custom Dockerfile layer (`docker/agent.local.Dockerfile`):** Create gitignored `docker/agent.local.Dockerfile`. When its `FROM` references `study-agent:latest`, `suite-agent:latest`, or `${BASE_IMAGE}`, `./setup.sh build-image` automatically builds the base image first and stacks your local layer cleanly on top.
3. **Read-only helper binaries/scripts (`~/.config/toolbox/sandbox-bin`):** Place executable scripts or tools in `~/.config/toolbox/sandbox-bin`. Whenever that directory exists on the host, `toolbox_core.sandbox.build_docker_sandbox_args()` automatically bind-mounts it to `/usr/local/toolbox-bin:ro` inside every sandbox container — no Docker image rebuild required!

---

## 5. Reviewing & Resolving AI-Captured Feedback

Sandboxed advisors across all bundled apps can invoke `toolbox-feedback` to record PII-scrubbed capability gaps, parser snags, or user feature requests:

```bash
./setup.sh feedback --json                                      # list open items (default action: list)
./setup.sh feedback list --app spending --trigger user_request --json
./setup.sh feedback list --local --json                         # inspect local store/outbox directly
./setup.sh feedback resolve <item_id> --status done --notes "Added Amex custom parser" --json
```

---

## 6. Scaffolding & Managing Private Local Apps (`apps-local/` + `catalog.local.json`)

To build your own personal/one-off Toolbox apps with **zero upstream `git pull` / `./setup.sh update` merge conflicts** and **automatic code + database backups**:

```bash
./setup.sh scaffold notes --name "Notes Lab" \
  --tagline "Private structured notes and AI research scratchpad" \
  --category personal --json
```

Optional flags: `--template advisor|studio|minimal` (default: `advisor`), `--port N` (defaults to next unused `:8210+` block), `--accent-light "#RRGGBB"`, `--accent-dark "#RRGGBB"`, `--accent-name "..."`, `--tracked` (scaffold into tracked `apps/<key>/` instead of gitignored `apps-local/<key>/`), `--no-register`.

What `./setup.sh scaffold` creates automatically:
- A complete thin FastAPI + SQLite app under gitignored **`apps-local/<key>/`** powered by `packages/toolbox-core` (auth, CSRF guard, host-only cookies, live-reloading allowlist, catalog-driven `⊞` Suite Switcher, Editorial Jewel CSS, and `tests/test_app.py`).
- A secret-safe **`apps-local/.gitignore`** (ignoring `.env*`, `.venv/`, `data/`, caches) so you can optionally turn `apps-local/` into your own **nested private Git repo** (`git -C apps-local init -b main && git -C apps-local remote add origin https://github.com/<you>/toolbox-private.git`) for full Git history without Git submodules or risking accidental pushes to the public repo.
- An entry in gitignored **`catalog.local.json`** (automatically merged on top of `catalog.json` by `suite/`, `toolbox_core`, and `portal/` — zero merge conflicts on `./setup.sh update`!).
- **Automatic code + data backups:** `./setup.sh backup` snapshots sanitized source files for every local-only app under `toolbox-git-overlay/local-apps/<key>/` alongside its WAL-safe SQLite DB and `data/custom_*`, and `./setup.sh restore --from <src> --restore-overlay` recreates `catalog.local.json`, source code, and data in one pass.
- **Smooth platform upgrades:** Running `./setup.sh update` fast-forward pulls upstream `toolbox-core` and CLI improvements cleanly (ignoring `apps-local/`) and refreshes each local app's editable `personal-toolbox-core` install + runs its tests automatically.
- **Zero boilerplate edits across the repo:** The `⊞` Suite Switcher is catalog-driven across all apps (working in `local`, `domain + wake_mode: "none"`, and `wake_mode: "gce"` without editing sibling app `config.py` files), and Wake Portal reads app names and light/dark jewel accents dynamically from `catalog.json` / `catalog.local.json` (no Portal CSS/JS edits or Cloud Run redeploy needed!).

Iterate, test, and register in your local install:

```bash
# Launch locally with dev-bypass auth and an isolated ephemeral data/ directory
./setup.sh dev notes --ephemeral

# Run ruff (using root ruff.toml), node --check, and pytest for your app
./setup.sh test --app notes --json

# Wire .env, rootless systemd --user unit, and cloudflared ingress
./setup.sh install --agent --answers .setup/answers.json --json
```

For deeper modifications to existing bundled apps, create a local git branch (`git checkout -b custom/my-toolbox`) — `./setup.sh backup` automatically bundles unpushed local commits (falling back to `origin/main` when no upstream tracking branch is set) and uncommitted diffs in `toolbox-git-overlay/`. Follow `.agents/skills/toolbox-ux/SKILL.md` and `.agents/skills/toolbox-hosting/SKILL.md` (with Python `3.12` per `.python-version` and lint rules in `ruff.toml`) so your customizations stay 100% consistent with the suite.
