<p><img src="app/static/icon.svg" width="44" height="44" alt="Health Tracker icon" /></p>

# Health Tracker

Offline-capable PWA health logger, PII-scrubbed screenshot & lab PDF extractor, lag-aware correlation explorer, N-of-1 habits & experiments, and AI Health Advisor in the [Personal Toolbox](../../README.md) suite.

## Highlights

- **Universal Omni-Log + Screenshot & Lab PDF Extraction:** Log freeform text (`"French dip sandwich, afternoon latte, half hour walk, BP 128/82"`) or attach screenshots and bloodwork PDFs. Scrubs PII (SSN, phone, email, MRN, DOB) locally before extraction, estimates ballpark nutrition/vitals/lab panels, auto-purges non-lab screenshots, and supports opt-in lab PDF retention.
- **Offline Mobile PWA & Optional Web Push Reminders:** IndexedDB offline capture queue syncs text and pasted screenshots once online or after a sleeping host VM wakes up, paired with optional evening rundown and habit Web Push reminders via the Toolbox Cloudflare Worker.
- **Habits & N-of-1 Experiments:** Run interventions under **Active**, graduate winners to **Proven** habits with automatic **Regression Watch** drift alerts and 1-tap daily check-offs, and keep dead ends in **Archived** so the AI won't re-suggest them.
- **Medications, Labs, Correlations & Doctor Summary:** Daily/weekday medication schedules with chart markers, responsive **Lab Results** table, sample-size-guarded lag-aware correlations (e.g., late caffeine → sleep, walks/sodium → next-morning BP), urgent BP safety alerts (`≥180/120`), and a printable **90-Day Doctor Visit Summary**.
- **AI Health Advisor:** Collapsible split-pane advisor running Python over your workspace with 1-click Weekly Reviews and 1-click Apply/Undo proposal cards for experiments, habits, medications, doctor questions, and health notes.

## Details

- **Catalog key / port:** `health` (`127.0.0.1:8120`)
- **Optional secrets:** `PUSH_API_TOKEN` (+ `PUSH_WORKER_URL` / `VAPID_PUBLIC_KEY` via `./setup.sh push-setup`) for Web Push reminders.
- **Customization:** Daily habits & metrics (`./setup.sh customize`) and `data/custom_prompt.md`.
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app health --json`).
