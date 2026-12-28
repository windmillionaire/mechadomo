# Learn

A mobile-first curiosity and rabbit-hole micro-learning PWA in the Personal Toolbox suite (`127.0.0.1:8190` + isolated artifact preview on `127.0.0.1:8191`).

## Features

- **Serendipitous Discovery Loop:** Randomized broad domains, Shuffle, "Surprise Me" instant start, and custom topic entry — backed by fast `gemini-helium` 3–4 topic deals that avoid topics you have already explored.
- **Structured Interactive Reader:** Fixed college-educated adult voice with topic-adaptive length and structure (`gemini-4-neon`, plus a fast `gemini-helium` toggle) and a **+ More in depth** deepener.
- **Two-Gear Rabbit Holes:** Expand focused inline **More on this** deep-dives right beneath any section, or branch off clickable thread chips into linked child lessons with a breadcrumb trail.
- **Visuals & Interactive Artifacts:** Automatic Wikimedia Commons reference images (cached locally with attribution) and sanitized inline SVG diagrams, plus 1-click on-demand Gemini static illustrations and Study Studio-style interactive HTML artifacts served on the shared `artifacts.<domain>/learn/...` origin.
- **FSRS-4.5 Flashcards & Quick Quiz:** Inline 1-click AI-drafted **"Save as card"** capture on any section, expansion, or quiz item, scheduled with pure-Python FSRS-4.5 and offline PWA review queueing.
- **Atlas, Trail Map & Reading/Watch Shelf:** Domain coverage overview with nested parent → child rabbit-hole trees, an interactive SVG Trail Map toggle, on-demand verified Book (Open Library) & YouTube recommendations, and a personal Reading/Watch Shelf.

## Local Development

```bash
./setup.sh test --app learn --json
```
