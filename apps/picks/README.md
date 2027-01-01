<p><img src="app/static/icon.svg" width="44" height="44" alt="Picks icon" /></p>

# Picks

Interactive, taste-driven Book & Movie discovery PWA with verified covers, trailers, deterministic library filtering, and an AI Curator drawer in the [Mechadomo](../../README.md) suite.

## Highlights

- **Interactive Suggestion Trails:** Start from a genre, mood prompt, `Great` anchor favorite, or "Surprise Me" for 4 tailored picks (balancing core matches with 1–2 surprising wildcards), then steer with upfront refiners, `Reroll 4`, context-aware refinement chips, custom prompts, and `More like this` breadcrumb trails.
- **Taste Notes, Multimodal Research & Add & Deterministic Deduplication:** Add titles in one step from a title, URL, blurb, or dropped/pasted cover/screenshot/PDF via **Research & Add**; configure Books and Movies taste notes in **Settings** while Picks distills your `Great`/`Good` anchors, `Meh`/`Bad` anti-anchors, and favorite creators and deterministically excludes titles already read, watched, passed on, or sitting in your library (with an optional toggle to resurface unread/unwatched shelf items).
- **Verified Metadata & Trailers:** Books verified via Open Library (free, no key needed); movies verified via optional `TMDB_API_KEY` (posters, directors, runtimes, official YouTube trailers) with Wikipedia + optional `YOUTUBE_API_KEY` fallback.
- **AI Curator Drawer:** Collapsible split-pane advisor with 1-click Apply proposal cards to save picks, log ratings (with 10s Undo for library/rating changes), or branch new discovery trails.
- **Import, Export & Upgrade-Safe Two-Way Sync:** Built-in Goodreads/Letterboxd/generic CSV import and JSON/CSV export, plus optional gitignored `data/custom_sync_hook.py` support for two-way sync via **Settings → External Sync** (`Pull Updates`, background `Full Backfill`, `Push Pending Now`, and debounced write-back).

## Details

- **Catalog key / port:** `picks` (`127.0.0.1:8200`)
- **Optional secrets:** `TMDB_API_KEY` (rich movie posters/trailers), `YOUTUBE_API_KEY` (optional trailer fallback when TMDB is unset or lacks a video).
- **Customization:** `data/custom_prompt.md` and gitignored external connectors under `data/custom_<slug>/` or `data/custom_sync_hook.py`.
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app picks --json`).
