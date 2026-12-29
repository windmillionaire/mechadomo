<p><img src="app/static/icon.svg" width="44" height="44" alt="Picks icon" /></p>

# Picks

Interactive, taste-driven Book & Movie discovery PWA with verified covers, trailers, deterministic library filtering, and an AI Curator drawer in the [Personal Toolbox](../../README.md) suite.

## Highlights

- **Interactive Suggestion Trails:** Start from a genre, mood prompt, `Great` anchor favorite, or "Surprise Me" for 4 tailored picks (balancing core matches with 1–2 surprising wildcards), then steer with context-aware refinement chips, custom prompts, and `More like this` breadcrumb trails.
- **Taste Profile & Deterministic Deduplication:** Distills your `Great`/`Good` anchors, `Meh`/`Bad` anti-anchors, favorite creators, and personal taste notes — deterministically excluding titles already read, watched, passed on, or sitting in your library (with an optional toggle to resurface unread/unwatched shelf items).
- **Verified Metadata & Trailers:** Books verified via Open Library (free, no key needed); movies verified via optional `TMDB_API_KEY` (posters, directors, runtimes, official YouTube trailers) with a zero-key Wikipedia/YouTube fallback.
- **AI Curator Drawer:** Collapsible split-pane advisor with 1-click Apply/Undo proposal cards to save picks, log ratings, or branch new discovery trails.
- **Import, Export & Upgrade-Safe External Sync:** Built-in Goodreads/Letterboxd/generic CSV import and JSON/CSV export, plus optional gitignored `data/custom_sync_hook.py` support for debounced write-back when marking titles Read/Watched.

## Details

- **Catalog key / port:** `picks` (`127.0.0.1:8200`)
- **Optional secrets:** `TMDB_API_KEY` (rich movie posters/trailers), `YOUTUBE_API_KEY` (trailer lookup).
- **Customization:** `data/custom_prompt.md` and gitignored external connectors under `data/custom_<slug>/` or `data/custom_sync_hook.py`.
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app picks --json`).
