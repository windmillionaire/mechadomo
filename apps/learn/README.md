<p><img src="app/static/icon.svg" width="44" height="44" alt="Learn icon" /></p>

# Learn

Mobile-first curiosity and rabbit-hole micro-learning PWA with structured AI lessons, inline deep-dives, FSRS flashcards, Atlas trail maps, and interactive visuals in the [Personal Toolbox](../../README.md) suite.

## Highlights

- **Serendipitous Discovery Loop:** Randomized broad domains, Shuffle, "Surprise Me" instant start, and custom topic prompts — dealing 3–4 fresh topic ideas at a time while automatically avoiding topics you have already explored.
- **Structured Editorial Reader:** Topic-adaptive college-level lessons with a Fast/Deep mode toggle, KaTeX math support, a **+ More in depth** deepener, and cross-user copy-on-open lesson sharing with trail cloning.
- **Two-Gear Rabbit Holes:** Expand focused inline **More on this** deep-dives right beneath any section, or branch clickable thread chips into linked child lessons with breadcrumb navigation.
- **Reference Visuals & Origin-Isolated Interactive Artifacts:** Cached Wikimedia Commons reference images with attribution, sanitized inline SVG diagrams, on-demand Gemini illustrations, and interactive HTML visuals served on the shared isolated `artifacts.<domain>/learn` origin.
- **FSRS-4.5 Flashcards, Quick Quiz & Atlas:** One-tap AI-drafted **"Save as card"** capture on any section or quiz item with offline PWA review queuing, collapsible Quick Quiz cards, a flat Atlas with interactive SVG Trail Map, and verified Open Library book & YouTube picks.

## Details

- **Catalog key / ports:** `learn` (`127.0.0.1:8190` main app, `127.0.0.1:8191` isolated artifact preview server)
- **Optional secrets:** `YOUTUBE_API_KEY` (for verified YouTube recommendations).
- **Customization:** Domain catalog (`./setup.sh customize`) and `data/custom_prompt.md`.
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app learn --json`).
