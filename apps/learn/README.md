<p><img src="app/static/icon.svg" width="44" height="44" alt="Learn icon" /></p>

# Learn

Mobile-first curiosity and rabbit-hole micro-learning PWA with structured AI lessons, inline deep-dives, FSRS flashcards, searchable Atlas & Reading/Watch Shelf, and an AI Guide in the [Personal Toolbox](../../README.md) suite.

## Highlights

- **Serendipitous Discovery Loop:** Randomized broad domains, Shuffle, "Surprise Me" instant start, and custom topic prompts — dealing 3–4 fresh topic ideas at a time while automatically avoiding topics you have already explored.
- **Structured Editorial Reader & Two-Gear Rabbit Holes:** Topic-adaptive college-level lessons with KaTeX math, a **Go Deeper** lesson expander, inline **Expand on this** section continuations, structured **Related** / **More to explore** rows that branch into linked child lessons with breadcrumbs, and cross-user copy-on-open sharing with trail cloning.
- **Illustration Studio, Reference Visuals & Isolated Interactive Artifacts:** Cached Wikimedia Commons reference images with attribution, sanitized inline SVG diagrams, a promptable **Illustration Studio** (`Diagram`, `Drawing`, `Painting`, `Photorealistic`), and interactive HTML visuals served on the shared isolated `artifacts.<domain>/learn` origin.
- **AI Guide Split-Pane Drawer:** Collapsible sandboxed AI Guide with 1-click Apply proposal cards (with 10s Undo for cards, shelf items, child lesson branches, and new illustrations) plus interactive HTML artifact generation.
- **FSRS-4.5 Flashcards, Quick Quiz, Atlas & Reading/Watch Shelf:** Draft 3–5 selectable cards via lesson-level **Generate Cards**, tap **Remember** on Quick Quiz items, or use multimodal **Autofill** with offline PWA review queuing — paired with a searchable **Atlas** of explored topic trails and a **Reading & Watch Shelf** stocked with verified Open Library book & YouTube picks.

## Details

- **Catalog key / ports:** `learn` (`127.0.0.1:8190` main app, `127.0.0.1:8191` isolated artifact preview server)
- **Optional secrets:** `YOUTUBE_API_KEY` (for verified YouTube recommendations; zero-key fallback included).
- **Customization:** In-app Customize Domains modal, optional gitignored `data/custom_domains.json`, `data/custom_prompt.md`, and workspace notes below `<!-- toolbox:user-notes -->` in `AGENTS.md`.
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app learn --json`).
