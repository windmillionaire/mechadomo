<p><img src="app/static/icon.svg" width="44" height="44" alt="Language Lab icon" /></p>

# Language Lab

Mobile-first AI language learning PWA with dialect-asymmetric profiles, FSRS flashcards, two-pass Gemini accent coaching, YouTube shadowing, and an AI Tutor in the [Personal Toolbox](../../README.md) suite.

## Highlights

- **Dialect-Asymmetric Profiles & 3-Min Placement Check:** Configure separate spoken dialect (e.g., Mexican/neutral Spanish) and listening dialect (e.g., Spain/Barcelona Spanish), an optional secondary survival track (e.g., Catalan street signs & greetings), and a trip/goal countdown — starting from 4 built-in presets or a **3-minute AI Placement Check** that calibrates CEFR level and daily pace.
- **Offline-Capable FSRS-4.5 Flashcards & Multimodal Autofill:** Pure-Python FSRS spaced repetition across 5 card types (`recall`, `cloze`, `listen`, `speak`, `sign`), cached Gemini TTS audio (`Listen` & `Slow`), multimodal photo/screenshot/PDF **Autofill** for cards and speaking drills, inline accent checks, and Wake-Portal-resilient offline review queuing.
- **Blind Two-Pass Gemini Accent Grader:** Evaluates iOS Safari (`audio/mp4`) and Chrome (`audio/webm`) voice recordings directly: Pass 1 transcribes strictly what is heard without seeing the target phrase to avoid confirmation bias; Pass 2 grades intelligibility, highlights 1–2 concrete mouth/stress fixes, and updates your **Accent Trouble Log** (with an optional Fast toggle for rapid drills).
- **Curated YouTube Immersion & Shadowing:** Optional read-only YouTube search (`YOUTUBE_API_KEY`) plus zero-key paste-any-URL support, on-demand `[MM:SS]` phrase breakdowns, embedded `youtube-nocookie.com` A–B loop shadowing, and one-tap **Mine Card** capture.
- **Sandboxed AI Tutor Drawer:** Collapsible split-pane AI Tutor with 1-click Apply/Undo proposal cards (`add_cards`, `add_speak_drill`, `queue_videos`, `update_profile`).

## Details

- **Catalog key / port:** `language` (`127.0.0.1:8140`)
- **Optional secrets:** `YOUTUBE_API_KEY` (paste-any-URL shadowing works without a key).
- **Customization:** In-app language profiles & 4 built-in starter presets, plus `data/custom_prompt.md`.
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app language --json`).
