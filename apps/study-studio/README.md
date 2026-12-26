# Study Studio

Study Studio is a private, self-hosted study and research workbench for families, students, and individual learners, backed by sandboxed [Antigravity CLI (`agy`)](https://antigravity.google) containers as part of the [Personal Toolbox](../../README.md) monorepo.

If you have monthly Google AI Studio API credits (such as the developer credits included with Google AI Ultra) that mostly sit unused, Study Studio turns them into a clean, multi-user web app your household can actually use — on a laptop or a phone — with real Python math verification, photo-friendly exam review, first-class practice tests, and interactive HTML study tools.

## What it does

- **Graded exam & homework photo review:** Snap photos from a phone (including iPhone HEIC/HEIF auto-conversion and EXIF orientation fixes) or upload PDFs, slides, and notes. The tutor reads the work, verifies algebra and derivations with Python (`sympy`, `numpy`, `scipy`, `matplotlib`, `pandas`), diagnoses the underlying conceptual gap, and coaches one question at a time.
- **First-class Practice Tests with handwritten photo grading:** Generate structured practice tests tailored to the conversation and student level. Answer keys and rubrics stay hidden server-side until submission, free-response questions accept photos of handwritten notebook work, and graded results show strengths, focus areas, worked KaTeX solutions, and one-click targeted follow-up tests.
- **Interactive HTML study tools with live chat awareness:** Visualizers, flashcards, error breakdowns, and formula explorers run in a separate origin with zero build step. A lightweight `postMessage` bridge lets buttons inside a tool ask follow-up questions and automatically shares the student's current slider/tab/quiz state with the tutor on the next message.
- **Per-topic study levels:** Choose between `Elementary`, `Jr High / Middle School`, `High School`, `College`, and `Grad / Research` per topic (remembered per user and adjustable mid-conversation) so vocabulary, rigor, and practice tests match the student.
- **Household allowlist & usage tracking:** Gate sign-in with Google Identity Services and an email allowlist (`ADMIN_EMAILS` / `MEMBER_EMAILS` or `ALLOWLIST_FILE`), isolate every user's workspaces and files on disk, inspect monthly token and estimated API cost totals from the admin **Usage** dialog, and optionally set per-member or app-wide monthly caps.
- **Upgrade-safe customization:** Place global tutor instructions in `data/custom_prompt.md`, and add topic-specific notes below `<!-- toolbox:user-notes -->` in a topic workspace's `AGENTS.md` — both survive app updates and workspace syncs.

## Installation & Operations

Study Studio is installed, configured, backed up, and operated via the unified root Personal Toolbox CLI (`./setup.sh`) and monorepo documentation (`docs/`):

- **AI-assisted installation (zero secrets in chat):** See [`../../docs/INSTALL_WITH_AI.md`](../../docs/INSTALL_WITH_AI.md) and [`../../AGENTS.md`](../../AGENTS.md).
- **Interactive setup & day-to-day CLI:** Run `./setup.sh` from the repository root (`./setup.sh users`, `./setup.sh doctor`, `./setup.sh secrets`, `./setup.sh backup`, `./setup.sh build-image`).
- **Hosting, Wake Portal & Backups:** See [`../../docs/WAKE_PORTAL.md`](../../docs/WAKE_PORTAL.md), [`../../docs/BACKUPS.md`](../../docs/BACKUPS.md), and [`../../docs/CUSTOMIZATION.md`](../../docs/CUSTOMIZATION.md).

## Architecture & Security Model

- **Main Studio app (`127.0.0.1:8080` → `https://study.example.com`):** FastAPI app with Google Identity Services sign-in, strict email allowlist, CSRF origin checks, SQLite storage, HEIC/image upload pipeline, and SSE streaming turns.
- **Isolated Artifact Preview server (`127.0.0.1:8081` → `https://artifacts.example.com`):** Serves generated HTML artifacts and topic uploads from a **separate origin** with HMAC-signed scoped tokens and strict CSP (`frame-ancestors`, `nosniff`, `no-referrer`) so untrusted JS inside an artifact can never read the main session cookie or call Studio APIs.
- **Sandboxed Agent Runner (`study-agent:latest` on `study_sandbox_net`):** Runs each `agy` turn inside an unprivileged container (`--cap-drop=ALL`, `--security-opt=no-new-privileges`, `2g` RAM, `1.5` CPU, `256` PIDs — overridable via `TOOLBOX_SANDBOX_*` env vars) with isolated per-topic OAuth credentials and egress firewall rules (`../../host/setup-firewall.sh`).

## Development & Verification

```bash
.venv/bin/ruff check app tests
node --check app/static/markdown.js && node --check app/static/app.js
.venv/bin/pytest -v
```

## License

MIT License — see [LICENSE](LICENSE).
