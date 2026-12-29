<p><img src="app/static/icon.svg" width="44" height="44" alt="Schedule icon" /></p>

# Schedule

Low-friction day-bucket scheduler with rolling multi-day guided planning, realistic capacity bars, guilt-free rollover, and an AI Schedule Advisor in the [Personal Toolbox](../../README.md) suite.

## Highlights

- **Rolling Multi-Day Horizon:** Plan Today, the next 3 days, 5 days, or a full week — built to work equally well for wide-open break days and structured school/work weeks.
- **4-Step Guided Planning Flow:** Set usable hours and buffer room, brain-dump everything on your plate via text, photo, or PDF (AI extracts tasks, time estimates, and split suggestions for big/vague items), sanity-check load against buffered capacity, and tweak a draft before locking it in.
- **Day-Buckets, Capacity Bars & Task Autofill:** Organize tasks into clean day columns with optional loose slots (`Morning`, `Afternoon`, `Evening`, `Anytime`), clear Must / Should / Want tiers, live capacity meters with built-in breathing room, and multimodal **Autofill** in the task modal.
- **Phone-First `Today` + Desktop `Days` Board:** One-tap quick-add, `Tmrw`, `Move...`, and reorder controls on mobile; drag-and-drop between days and Backlog on desktop.
- **Guilt-Free Rollover & Offline PWA:** Unfinished items gather calmly in a carryover strip (`Today`, `Tomorrow`, `Backlog`, `Drop`, or ask the AI Advisor to rebalance), while IndexedDB offline queuing syncs quick-adds, check-offs, and moves when offline or waking a sleeping host.
- **AI Schedule Advisor:** Collapsible split-pane sidebar with 1-click Apply/Undo proposal cards to add tasks, break down big projects, rebalance overstuffed days, park items to Backlog, or adjust daily capacity.

## Details

- **Catalog key / port:** `schedule` (`127.0.0.1:8180`)
- **Customization:** In-app routine presets under the **Routine** tab, plus `data/custom_prompt.md`.
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app schedule --json`).
