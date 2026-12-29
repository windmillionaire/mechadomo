<p><img src="app/static/icon.svg" width="44" height="44" alt="Health Tracker icon" /></p>

# Health Tracker

Offline-capable PWA health logger, lab PDF & consent-gated screenshot extractor, lag-aware correlation explorer, N-of-1 habits & experiments, and AI Health Advisor in the [Personal Toolbox](../../README.md) suite.

## Highlights

- **Universal Omni-Log + Lab PDF & Consent-Gated Screenshot Extraction:** Log freeform text (`"French dip sandwich, afternoon latte, half hour walk, BP 128/82"`), attach screenshots/bloodwork PDFs, or share phone screenshots directly via **Web Share Target**. For digital lab PDFs with extractable text, text is extracted and locally regex-scrubbed (SSN, phone, email, MRN, DOB) before calling Gemini so zero raw PDF bytes leave the host; raw medical screenshots, photos, and scanned (image-only) PDFs cannot be text-scrubbed locally and require explicit user consent (`allow_raw_image=true`) before being sent to Gemini. Non-lab uploads are auto-purged after extraction, with opt-in lab PDF retention.
- **Offline Mobile PWA & Optional Web Push Reminders:** IndexedDB offline capture queue syncs text and pasted screenshots once online or after a sleeping host VM wakes up, paired with optional evening rundown/check-in and morning BP/weigh-in/meds Web Push reminders via the Toolbox Cloudflare Worker.
- **Habits & N-of-1 Experiments:** Run interventions under **Active**, graduate winners to **Proven** habits with automatic **Regression Watch** drift alerts and 1-tap daily check-offs, and keep dead ends in **Archived** so the AI won't re-suggest them.
- **Medications, Labs, Correlations & Doctor Summary:** Daily, weekly (by day of week), and PRN medication & supplement schedules with chart markers, responsive **Lab Results** table, sample-size-guarded lag-aware correlations (e.g., late caffeine → sleep, walks/sodium → next-morning BP), urgent BP safety alerts (`≥180/120`), and a printable **90-Day Doctor Visit Summary**.
- **AI Health Advisor & Guided Evening Check-In:** Collapsible split-pane advisor running Python over your workspace with guided **Evening Check-In**, 1-click Weekly Reviews, and 1-click Apply/Undo proposal cards for experiments, habits, medications, doctor questions, and health notes.

## Details

- **Catalog key / port:** `health` (`127.0.0.1:8120`)
- **Optional secrets:** `PUSH_API_TOKEN` (+ `PUSH_WORKER_URL` / `VAPID_PUBLIC_KEY` via `./setup.sh push-setup`) for Web Push reminders.
- **Customization:** Profile targets, habits/interventions, protocols, and meds (`./setup.sh customize apply-config`), plus `data/custom_prompt.md`.
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app health --json`).
