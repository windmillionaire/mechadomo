<p><img src="app/static/icon.svg" width="44" height="44" alt="Spending Tracker icon" /></p>

# Spending Tracker

Privacy-first personal & business (LLC) spending ledger, parallel AI merchant categorizer, and AI Finance Advisor in the [Personal Toolbox](../../README.md) suite.

## Highlights

- **100% Local CSV Ingestion & Smart Deduplication:** Native local parsers for Chase Personal & Business Checking, Chase Credit Cards, Schwab Checking & Brokerage Cash History, generic CSVs, and drop-in custom bank parser hooks (`data/custom_parsers.py`). Occurrence-indexed fingerprinting keeps identical same-day charges while deduplicating overlapping downloads; raw CSVs are discarded after commit.
- **Clean Cashflow Model:** Separates **Expenses** (Personal vs. configurable Business/LLC label), **Taxes** (excluded from living spend), **Transfers** (auto-matched 1-to-1 across accounts with deduped Net Brokerage Draws & Net LLC Funding), **Income**, and **Refunds**, plus a **One-off / Extraordinary** flag so Baseline Spend is always shown alongside Total Spend.
- **Parallel AI Merchant Categorizer & Quick Triage:** Applies saved merchant rules and transfer/tax heuristics on import, then fans out parallel web-enabled Gemini workers over scrubbed unique merchant strings for 1-click review. A collapsible **Quick Triage** queue surfaces uncategorized rows and opaque items (Checks, Zelle/Venmo, ATM) above your threshold.
- **Interactive Charts & Searchable Ledger:** Clickable **Monthly Spend Trend** bar drill-downs, category breakdown charts, server-sortable **Transactions** ledger, and searchable **Merchant Rules**.
- **Portfolio Bridge & AI Finance Advisor:** Pulls live investable net worth, fixed-income runway, and IPS context from **Portfolio Planner** over localhost, pairing exact Python drill-downs with 1-click Apply/Undo proposal cards for categories, merchant rules, recategorizations, one-off flags, and life/planning notes.

## Details

- **Catalog key / port:** `spending` (`127.0.0.1:8110`)
- **Cross-app bridges:** Consumes **Portfolio Planner**; provides read-only context (`/internal/context`) to **Tax Checkup**.
- **Customization:** Privacy-safe bank CSV parser scaffolding (`./setup.sh customize inspect-csv|scaffold|dry-run`), `data/custom_prompt.md`, and category/business config (`apply-config`).
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app spending --json`).
