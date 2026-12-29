<p><img src="app/static/icon.svg" width="44" height="44" alt="Giving Planner icon" /></p>

# Giving Planner

Donor-Advised Fund (DAF) and charitable giving portfolio, keyless IRS Form 990 lookup, effectiveness audits, and AI Giving Advisor in the [Personal Toolbox](../../README.md) suite.

## Highlights

- **Local DAF & Brokerage CSV Import:** Multi-file local import for Schwab Charitable / DAFgiving360 Grant History, Contribution History (handling placeholder journaled-security dates), DAF Positions (auto-creating balance checkpoints & pool splits), Schwab Brokerage share transfers, generic CSVs with column mapping, and optional `data/custom_parsers.py` hooks.
- **Keyless IRS Form 990 Lookup:** Searches and caches multi-year filings from ProPublica Nonprofit Explorer API v2 — surfacing revenue, functional expenses, officer compensation, net assets, and months of operating reserves without any extra API key.
- **Effectiveness Audits Beyond Overhead %:** Structured 5-axis rubric (Evidence & Outcomes, Cost-Effectiveness, Room for More Funding, Financial Health & Transparency, Personal Alignment), staleness radar for unreviewed legacy orgs, and local annual report / 990 PDF storage.
- **Cause Allocation & Grant Slate Planner:** Target vs. Actual bars across custom cause buckets, DAF inflow-vs-grant payout pacing, capital gains avoided on appreciated stock gifts, and interactive Grant Slate drafting.
- **Portfolio Bridge & AI Giving Advisor:** Optional read-only bridge to **Portfolio Planner**, plus a split-pane AI Advisor with web research, exact Python arithmetic, and 1-click Apply/Undo proposal cards.

## Details

- **Catalog key / port:** `giving` (`127.0.0.1:8150`)
- **Cross-app bridges:** Consumes **Portfolio Planner**; provides read-only context (`/internal/context`) to **Tax Checkup**.
- **Customization:** Drop-in DAF CSV parser hooks (`./setup.sh customize`), `data/custom_prompt.md`, and cause buckets / giving thesis (`apply-config`).
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app giving --json`).
