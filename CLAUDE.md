# Personal Toolbox (Claude Code Guide)

Read [`AGENTS.md`](AGENTS.md) and [`catalog.json`](catalog.json) first — they are the canonical entrypoint and app registry for this monorepo.

Bundled project skills live in [`.agents/skills/`](.agents/skills/) (also symlinked at `.claude/skills/`) and always-on rules live in [`.agents/rules/toolbox-rules.md`](.agents/rules/toolbox-rules.md):

- `toolbox-install` — Guided multi-app setup, secret-safe localhost browser vault, and diagnostics (`./setup.sh --agent`)
- `toolbox-customize` — Privacy-safe bank/broker/DAF CSV customization (`./setup.sh customize inspect-csv`), drop-in hooks, agent feedback review (`./setup.sh feedback`), and adding new apps
- `toolbox-ux` — Editorial Jewel design tokens, `⊞` Suite Switcher, split-pane layout, zero-leak proposal streaming, and accessibility contract
- `toolbox-hosting` — Host architecture, localhost-only app contract, Cloudflare Tunnel, optional Wake Portal, and backups

**Hard safety reminder:** NEVER ask for or print `GEMINI_API_KEY`, `APP_SECRET_KEY`, `TIINGO_API_KEY`, `YOUTUBE_API_KEY`, `PUSH_API_TOKEN`, `VAPID_PRIVATE_KEY`, `SYNC_TOKEN`, Sentry DSNs, Google OAuth JSON, or `.env` contents in chat, CLI arguments, `.setup/answers.json`, or tracked files.
