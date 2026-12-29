<p><img src="app/static/icon.svg" width="44" height="44" alt="Study Studio icon" /></p>

# Study Studio

Private family & student AI tutor with Python math verification, photo-graded practice tests, and isolated interactive HTML study tools in the [Personal Toolbox](../../README.md) suite.

## Highlights

- **Exam & Homework Photo Review + Highlight-to-Ask:** Snap phone photos (automatic iPhone HEIC/HEIF conversion & EXIF orientation fix) or upload PDFs, notes, spreadsheets, and documents. The tutor verifies algebra and derivations with Python (`sympy`, `numpy`, `scipy`, `matplotlib`, `pandas`), diagnoses conceptual gaps, and supports **Highlight-to-Ask** (`Explain simpler`, `Example`, `Quiz me`, `Quote`) directly on any explanation.
- **Practice Tests with Handwritten Photo Grading:** Generate practice tests matched to the conversation and student level. Answer keys stay hidden server-side until graded, free-response items accept photos of notebook work, and graded results show strengths, weak areas, worked KaTeX solutions, and one-click **Retake Missed** or weak-concept follow-up drills.
- **Origin-Isolated Interactive HTML Study Tools:** Visualizers, flashcards, and formula explorers run in a sandboxed iframe on a separate origin (`127.0.0.1:8081` → `artifacts.<domain>`) with HMAC-scoped tokens and `frame-ancestors` CSP so untrusted JS can never access the session cookie. A lightweight `postMessage` bridge shares slider/quiz state back to the tutor.
- **Per-Topic Study Levels:** Choose `Elementary`, `Jr High / Middle School`, `High School`, `College`, or `Grad / Research` per topic so rigor, vocabulary, and practice tests fit each learner.
- **Household Allowlist & Usage Caps:** Google Sign-In with isolated per-user workspaces, monthly token/cost tracking in the admin Usage dialog, and optional per-member or app-wide caps.

## Details

- **Catalog key / ports:** `study` (`127.0.0.1:8080` main app, `127.0.0.1:8081` isolated artifact preview server)
- **Customization:** Global tutor rules in `data/custom_prompt.md`, plus per-topic notes preserved below `<!-- toolbox:user-notes -->` in topic `AGENTS.md`.
- **Install, run & test:** Managed via the root [`./setup.sh`](../../README.md) CLI (`./setup.sh test --app study --json`).
