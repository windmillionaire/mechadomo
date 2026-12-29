<p><img src="app/static/icon.svg" width="44" height="44" alt="Portfolio Planner icon" /></p>

# Portfolio Planner

Privacy-first asset allocation, tax-aware rebalancing, What-If / flyer sizing, and AI Portfolio Advisor in the [Personal Toolbox](../../README.md) suite.

## Highlights

- **100% Local Statement Ingestion & Dated Snapshots:** Drag-and-drop brokerage CSVs (Fidelity, Vanguard, Schwab, E*TRADE, generic, or custom `data/custom_parsers.py` hooks) parse locally without an LLM. Digital PDFs scrub PII locally before extraction and land in a staged **Review & Confirm** reconciliation table with one-click raw-file purge.
- **Flexible Targets, Look-Through Splits & Guardrails:** Flat or nested asset-class buckets, weighted look-through splits for balanced/target-date funds, drift bands (absolute ±% / relative ±%), and configurable caps for Flyers / Individual Stocks, single stocks, and sectors.
- **Statement-First + Optional Live Quotes & Treasury Curves:** Reconciles cleanly to brokerage statements by default, with on-demand price refreshes (`TIINGO_API_KEY` primary + `yfinance` fallback for quotes, 3-year volatility/drawdown, and ETF overlap) plus official U.S. Treasury nominal & TIPS daily yield curves.
- **Legacy Holdings, DAF Gifting & Tax-Aware Rebalancing:** Tag concentrated low-basis positions as **Legacy / Attrition-Only** (preferred for tax-free DAF gifting + cash-swap rebalancing), mark robo accounts as **Auto-Rebalancing**, and switch between Buy-Only, Tax-Advantaged-Only, and Full Tax-Aware checklists with 30-day wash-sale callouts and `.ics` cadence reminders.
- **What-If / Flyer Sizing Lab & AI Portfolio Advisor:** Interactive sizing slider with indirect ETF/sector overlap and dollar stress tests, paired with a collapsible split-pane AI Advisor offering 1-click Apply/Undo proposal cards for targets, policy/IPS notes, classifications, What-Ifs, and checklist actions.

## Details

- **Catalog key / port:** `portfolio` (`127.0.0.1:8100`)
- **Cross-app bridges:** Provides read-only context (`/internal/context`) to **Spending Tracker**, **Giving Planner**, and **Tax Checkup**.
- **Optional secrets:** `TIINGO_API_KEY` (delayed quotes fall back to `yfinance` when unset).
- **Customization:** Drop-in brokerage CSV parsers (`./setup.sh customize`), `data/custom_prompt.md`, and IPS/target config (`apply-config`).
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app portfolio --json`).
