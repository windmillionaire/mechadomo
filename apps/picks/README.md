# Picks

Interactive, taste-driven Book & Movie discovery PWA in the Personal Toolbox suite (`127.0.0.1:8200`).

## Features

- **Interactive Suggestions:** Start from a genre, mood prompt, Great favorite, or "Surprise Me" to get 4 tailored picks, then refine with context-aware steering chips, custom prompts, and `More like this` branching with clickable breadcrumbs.
- **Taste Profile & Deterministic Deduplication:** Distills your `Great`/`Good` anchors, `Meh`/`Bad` anti-anchors, favorite creators, and personal taste notes — and deterministically excludes titles already read, watched, or passed on (with an optional toggle to surface unread/unwatched items from your own shelf).
- **Verified Metadata:** Books verified via Open Library (free, no key needed); movies verified via optional `TMDB_API_KEY` (posters, directors, runtimes, official YouTube trailers) with a zero-key Wikipedia/YouTube search fallback.
- **AI Curator Drawer:** Collapsible, resizable left split-pane advisor with zero-leak `picks-proposal` cards to save picks, log ratings, or spin up new trails.
- **CSV Import/Export & Upgrade-Safe External Sync Hook:** Built-in Goodreads/Letterboxd/generic CSV import & JSON/CSV export, plus optional gitignored `data/custom_sync_hook.py` support for immediate debounced write-back when marking titles Read/Watched.

## Testing

```bash
./setup.sh test --app picks --json
```
