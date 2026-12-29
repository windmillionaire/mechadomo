<p><img src="app/static/icon.svg" width="44" height="44" alt="Tax Checkup icon" /></p>

# Tax Checkup

Deterministic Federal, California, and New York / NYC 1040 planning workbench, DAF bunching lab, residency move tracker, and AI Tax Advisor in the [Personal Toolbox](../../README.md) suite.

## Highlights

- **Deterministic Federal + CA + NY / NYC Engine (`2025`–`2027`):** Pure-Python calculations for ordinary brackets, LTCG / qualified dividend stacking, NIIT (3.8%), Additional Medicare Tax (0.9%), 2026+ SALT cap & phasedown, charitable floors/caps, CA `540`/`540NR` (including 1% Behavioral Health tax & itemized reductions), and NY `IT-201`/`IT-203` (including Form `IT-196` clawbacks and NYC resident / non-primary residence rules).
- **CA → NYC Transition & Residency Audit Shield:** Part-year `540NR` + `IT-203` income splitter, CA vs. NY statutory day counter (183-day alert), "Clean Break" proof checklist, and split Federal/CA/NY quarterly safe-harbor `.ics` reminders.
- **Itemizer & DAF Bunching Lab:** Connects read-only over localhost to **Portfolio Planner**, **Giving Planner**, and **Spending Tracker** to model annual giving vs. multi-year appreciated-stock DAF bunching across tax years and states.
- **Single-Member Hobby LLC Shield:** Verifies $0 gross LLC inflows against Spending Tracker, tracks federal-exclusion notes, and monitors CA Form 568 / $800 minimum franchise tax & cancellation deadlines vs. NY `IT-204-LL`.
- **PII-Safe Document Intake & AI Tax Advisor:** Scrubs SSNs, EINs, routing/account numbers, DOBs, and street addresses 100% locally before field extraction, never mounts raw tax PDFs into the sandbox container, and supports 1-click Apply/Undo advisor proposals.

## Details

- **Catalog key / port:** `tax` (`127.0.0.1:8160`)
- **Cross-app bridges:** Consumes **Portfolio Planner**, **Giving Planner**, and **Spending Tracker**.
- **Customization:** Upgrade-safe tax parameter overrides in `data/custom_tax_rules.json` and `data/custom_prompt.md`.
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app tax --json`).
