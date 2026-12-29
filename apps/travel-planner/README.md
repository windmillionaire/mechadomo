<p><img src="app/static/icon.svg" width="44" height="44" alt="Travel Planner icon" /></p>

# Travel Planner

Collaborative multi-stage trip workbench with voting boards, Leaflet maps, shared AI trip chat, and an offline pocket itinerary PWA in the [Personal Toolbox](../../README.md) suite.

## Highlights

- **4 Flexible Multi-Leg Stages:** Plan single-city or multi-stop itineraries cleanly across **Destinations → Flights & Transit → Stays → Schedule**.
- **Comparison Boards, Voting & Maps:** 7 built-in structured templates with 3-way **Yes / Maybe / No** voting, per-option and board-level comments, inline **Ask AI** prompts, and interactive Leaflet/OSM maps.
- **Shared Group Chat & Per-Trip Access:** One collaborative AI thread per trip with per-trip participant access managed by the admin, monthly usage tracking, and optional per-member caps.
- **Multimodal Booking Autofill & Confirmed Plan Ingestion:** Extract reservations and decisions from pasted emails, URLs, screenshots, or PDFs via **Autofill** or turn chat confirmations into structured itinerary items (`plan_updates.json`, auto-applied for admins and queued for 1-click approval for other participants), with `.ics` calendar export.
- **Offline Pocket Itinerary (`/plan`):** Installable PWA + Service Worker that caches trips and confirmation PDFs/screenshots locally with offline checklist sync so your schedule stays accessible on flights or while a sleeping host VM wakes up.

## Details

- **Catalog key / port:** `travel` (`127.0.0.1:8090`)
- **Customization:** `data/custom_prompt.md`, plus per-trip notes preserved below `<!-- toolbox:user-notes -->` in trip `AGENTS.md` (the 7 trip board templates are built-in).
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app travel --json`).
