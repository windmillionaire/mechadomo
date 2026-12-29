<p><img src="app/static/icon.svg" width="44" height="44" alt="Portfolio Planner icon" /></p>

# Portfolio Planner

Privacy-first asset allocation, tax-aware rebalancing, What-If / flyer sizing, and AI Portfolio Advisor in the [Personal Toolbox](../../README.md) suite.

## Highlights

- **100% Local Statement Ingestion & Screenshot Autofill:** Drag-and-drop brokerage CSVs (Fidelity, Vanguard, Schwab, E*TRADE, generic, or custom `data/custom_broker_parsers.py` hooks) parse locally without an LLM. Digital PDFs scrub PII locally before extraction, while Quick Paste and multimodal Screenshot Autofill feed the same **Review & Confirm** reconciliation table with snapshot diffs and one-click raw-file purge.
- **Flexible Targets, Look-Through Splits & Guardrails:** Flat or nested asset-class buckets, weighted look-through splits for balanced/target-date funds, drift bands (absolute ±% / relative ±%), and configurable caps for Flyers / Individual Stocks, single stocks, and sectors.
- **Statement-First + Optional Live Quotes & Treasury Curves:** Reconciles cleanly to brokerage statements by default, with on-demand price refreshes (`TIINGO_API_KEY` primary + `yfinance` fallback for quotes, 3-year volatility/drawdown, and ETF overlap), U.S. Treasury nominal & TIPS daily yield curves, an **Asset-Location Matrix**, and a **Fixed-Income Maturity Ladder** with ≤90-day rollover alerts.
- **Legacy Holdings, Taxable Opportunities & Trade Checklists:** Tag concentrated low-basis lots as **Legacy / Attrition-Only** and robo accounts as **Auto-Rebalancing**; review **Taxable Opportunities** (tax-loss harvesting lots with a cross-account same-ticker loss heuristic for wash-sale awareness—not full 30-day tax-lot tracking—plus top DAF gift candidates); and manage Rebalance To-Do checklists created via AI Advisor (**Plan Trades**), promoted from What-If Lab, or added manually, with interim snapshot apply and `.ics` cadence reminders.
- **What-If / Flyer Sizing Lab & AI Portfolio Advisor:** Interactive sizing slider with indirect ETF/sector overlap and dollar stress tests, paired with a collapsible split-pane AI Advisor offering 1-click Apply/Undo proposal cards for targets, policy/IPS notes, classifications, What-Ifs, and trade checklists.

## Details

- **Catalog key / port:** `portfolio` (`127.0.0.1:8100`)
- **Cross-app bridges:** Provides read-only context (`/internal/context`) to **Spending Tracker**, **Giving Planner**, and any local `apps-local/` consumers.
- **Optional secrets:** `TIINGO_API_KEY` (delayed quotes fall back to `yfinance` when unset).
- **Customization:** Drop-in brokerage CSV parsers (`./setup.sh customize` → `data/custom_broker_parsers.py`), in-app Targets & Policy settings, and `data/custom_prompt.md`.
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app portfolio --json`).
