<p><img src="app/static/icon.svg" width="44" height="44" alt="Radar icon" /></p>

# Radar

Personal places & events radar PWA with neighborhood-level lookup, interactive Leaflet maps, Google Places verification, Picks-compatible ratings, and AI Scout discovery in the [Personal Toolbox](../../README.md) suite.

## Highlights

- **Now View & Near Me:** On-demand browser geolocation sorting saved places & active events by distance, upcoming & closing-soon exhibit alerts, and gentle *"Did you go?"* wrap-up prompts for recently passed events.
- **Places with 3-Level Geography & Visit Logs:** Organize spots by `City → Area/Borough → Neighborhood` with coordinates, interactive Leaflet/OSM map pins, Picks' `Great`/`Good`/`Meh`/`Bad` rating scale, visit counts, optional dated visit logs, and *Recommended by* tracking.
- **Events Timeline & Smart Venue Linking:** Track single dates, multi-day runs (with automatic *Closing soon* badges), and lightweight recurring notes; export `.ics` files; and optionally link events to saved Places without cluttering your Places list.
- **Multimodal Capture & PWA Share Target:** Quick-add or paste URLs/blurbs/flyer screenshots into **Autofill** (auto-detecting Place vs. Event), or share links straight from mobile apps via the PWA Web Share Target.
- **Discover Tab & AI Scout Drawer:** Taste-grounded Places & Events discovery with Google Places API (New) open/closed verification (using free-tier-friendly Essentials/Pro field masks and zero-key OSM/Gemini fallbacks), live web-grounded event search via Gemini Search grounding, and post-stream proposal verification with 10s Undo.
- **Bridge-Ready Context Endpoint:** Exposes a loopback-protected read-only `/internal/context` bridge (`radar_context`) for future sibling app integrations.

## Details

- **Catalog key / port:** `radar` (`127.0.0.1:8210`)
- **Optional secrets:** `GOOGLE_PLACES_API_KEY` (Places API (New) autocomplete, canonical neighborhoods, coordinates, and open/closed verification).
- **Customization:** `data/custom_prompt.md` and gitignored extensions under `data/custom_*`.
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app radar --json`).
