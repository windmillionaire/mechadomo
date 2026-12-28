"""Scaffold a minimal toolbox_core-backed Personal Toolbox app and register it in catalog.local.json."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from suite.catalog import APP_KEY_RE, load_catalog

_RESERVED_APP_KEYS = frozenset(
    {"admin", "api", "internal", "static", "healthz", "auth", "feedback", "wake"}
)
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

# Editorial Jewel palette (unused by the 9 built-in apps; >= 4.5:1 WCAG AA contrast)
_JEWEL_PALETTE: tuple[tuple[str, str, str, str], ...] = (
    ("Cobalt Sapphire", "#1d4ed8", "#8ab4ff", "#0a1938"),
    ("Cerulean Cyan", "#0e6478", "#67d4ec", "#042029"),
    ("Warm Umber", "#7a4424", "#e8a57d", "#291408"),
    ("Deep Orchid", "#7c2d8f", "#df9bf0", "#26092e"),
    ("Slate Teal", "#2b5b6c", "#84c5db", "#0a1e26"),
    ("Burgundy Fig", "#7d2948", "#eb92b2", "#290915"),
)


def _pick_next_port(used_ports: set[int], start: int = 8170) -> int:
    candidate = start
    while candidate <= 65535 and candidate in used_ports:
        candidate += 10
    if candidate <= 65535:
        return candidate
    for p in range(start, 65536):
        if p not in used_ports:
            return p
    raise ValueError("No unused port available in range 8170-65535.")


def _pick_accent(
    used_lights: set[str],
    used_darks: set[str],
    *,
    accent_light: str | None = None,
    accent_dark: str | None = None,
    accent_name: str | None = None,
) -> tuple[str, str, str, str]:
    if accent_light or accent_dark:
        light = (accent_light or "#1d4ed8").strip()
        dark = (accent_dark or "#8ab4ff").strip()
        if not _HEX_COLOR_RE.match(light):
            raise ValueError(f"accent_light must be a 6-digit hex color (#RRGGBB), got {light!r}.")
        if not _HEX_COLOR_RE.match(dark):
            raise ValueError(f"accent_dark must be a 6-digit hex color (#RRGGBB), got {dark!r}.")
        return (accent_name or "Custom Jewel").strip(), light.lower(), dark.lower(), "#0d1117"

    for name, light, dark, dark_fg in _JEWEL_PALETTE:
        if light.lower() not in used_lights and dark.lower() not in used_darks:
            return name, light, dark, dark_fg
    return _JEWEL_PALETTE[0]


def _render_pyproject(key: str, name: str) -> str:
    return (
        "[build-system]\n"
        'requires = ["setuptools>=68"]\n'
        'build-backend = "setuptools.build_meta"\n\n'
        "[project]\n"
        f'name = "toolbox-{key}"\n'
        'version = "0.1.0"\n'
        f'description = "{name} — Personal Toolbox app"\n'
        'requires-python = ">=3.12"\n'
        "dependencies = [\n"
        '    "fastapi>=0.115.0,<1.0",\n'
        '    "uvicorn[standard]>=0.30.0,<1.0",\n'
        '    "python-dotenv>=1.0.1,<2.0",\n'
        '    "itsdangerous>=2.2.0,<3.0",\n'
        '    "google-auth>=2.35.0,<3.0",\n'
        '    "requests>=2.32.0,<3.0",\n'
        '    "personal-toolbox-core>=0.1.0",\n'
        "]\n\n"
        "[project.optional-dependencies]\n"
        "dev = [\n"
        '    "pytest>=8.0",\n'
        '    "httpx>=0.27.0,<1.0",\n'
        '    "ruff>=0.6.0",\n'
        "]\n\n"
        "[tool.uv.sources]\n"
        'personal-toolbox-core = { path = "../../packages/toolbox-core", editable = true }\n\n'
        "[tool.setuptools.packages.find]\n"
        'include = ["app*"]\n\n'
        "[tool.pytest.ini_options]\n"
        'testpaths = ["tests"]\n\n'
        "[tool.ruff]\n"
        'line-length = 110\n'
        'target-version = "py312"\n\n'
        "[tool.ruff.lint]\n"
        'select = ["E", "F", "B", "I", "UP"]\n'
        'ignore = ["E501"]\n\n'
        "[tool.ruff.lint.flake8-bugbear]\n"
        'extend-immutable-calls = ["fastapi.Depends"]\n'
    )


def _render_env_example(key: str, env_prefix: str, port: int) -> str:
    return (
        f"# {key} configuration (copy to .env with chmod 600 — never commit .env!)\n"
        f"{env_prefix}_ORIGIN=http://127.0.0.1:{port}\n"
        f"{env_prefix}_PORT={port}\n"
        "APP_SECRET_KEY=replace-with-64-hex-chars\n"
        "GOOGLE_OAUTH_CLIENT_ID=\n"
        "ADMIN_EMAILS=admin@example.com\n"
        "MEMBER_EMAILS=\n"
        "ALLOWLIST_FILE=\n"
        "WAKE_ORIGIN=\n"
        "BASE_DOMAIN=\n"
        f"{env_prefix}_DEV_BYPASS_EMAIL=\n"
        f"{env_prefix}_ACTIVITY_FILE=\n"
        "SENTRY_BACKEND_DSN=\n"
        "SENTRY_ENVIRONMENT=development\n"
    )


def _render_config_py(key: str, name: str, tagline: str, env_prefix: str, port: int) -> str:
    return f'''"""Configuration loader for {name} (backed by toolbox_core)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from toolbox_core.config import (
    AllowlistPolicyCache,
    default_activity_file,
    validate_https_runtime,
)

APP_KEY = {key!r}
APP_NAME = {name!r}
APP_TAGLINE = {tagline!r}
ENV_PREFIX = {env_prefix!r}


def _csv_emails(raw: str | None) -> frozenset[str]:
    if not raw:
        return frozenset()
    return frozenset(item.strip().lower() for item in raw.split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    app_key: str
    app_name: str
    tagline: str
    origin: str
    port: int
    app_secret_key: str
    google_oauth_client_id: str
    admin_emails: frozenset[str]
    member_emails: frozenset[str]
    allowlist_file: Path | None
    wake_origin: str
    base_domain: str
    dev_bypass_email: str
    data_dir: Path
    db_path: Path
    activity_file: Path
    sentry_backend_dsn: str = ""
    sentry_environment: str = "development"

    @property
    def secure_cookies(self) -> bool:
        return self.origin.startswith("https://")

    def validate_runtime(self) -> None:
        validate_https_runtime(
            self.app_secret_key,
            self.secure_cookies,
            self.dev_bypass_email,
            dev_bypass_env_name=f"{{ENV_PREFIX}}_DEV_BYPASS_EMAIL",
        )

    def build_policy_cache(self) -> AllowlistPolicyCache:
        return AllowlistPolicyCache(
            self.allowlist_file,
            fallback_admins=self.admin_emails,
            fallback_members=self.member_emails,
        )


def load_settings(app_dir: Path | None = None) -> Settings:
    base_dir = (app_dir or Path(__file__).resolve().parents[1]).resolve()
    env_file = base_dir / ".env"
    if env_file.is_file():
        load_dotenv(env_file, override=False)

    raw_port = os.environ.get(f"{{ENV_PREFIX}}_PORT", "{port}").strip()
    try:
        port = int(raw_port)
    except ValueError:
        port = {port}

    origin = (
        os.environ.get(f"{{ENV_PREFIX}}_ORIGIN", f"http://127.0.0.1:{{port}}").strip().rstrip("/")
    )
    data_dir = Path(
        os.environ.get(f"{{ENV_PREFIX}}_DATA_DIR")
        or os.environ.get("DATA_DIR")
        or str(base_dir / "data")
    ).expanduser()
    db_path = Path(
        os.environ.get(f"{{ENV_PREFIX}}_DB_PATH")
        or os.environ.get("DB_PATH")
        or str(data_dir / f"{{APP_KEY}}.db")
    ).expanduser()
    al_raw = os.environ.get("ALLOWLIST_FILE", "").strip()
    allowlist_file = Path(al_raw).expanduser() if al_raw else None
    act_raw = os.environ.get(f"{{ENV_PREFIX}}_ACTIVITY_FILE", "").strip()
    activity_file = Path(act_raw).expanduser() if act_raw else default_activity_file(APP_KEY)
    dev_bypass = (
        os.environ.get(f"{{ENV_PREFIX}}_DEV_BYPASS_EMAIL")
        or os.environ.get("DEV_BYPASS_EMAIL")
        or ""
    ).strip().lower()

    return Settings(
        app_key=APP_KEY,
        app_name=APP_NAME,
        tagline=APP_TAGLINE,
        origin=origin,
        port=port,
        app_secret_key=os.environ.get("APP_SECRET_KEY", "dev-insecure-change-me").strip(),
        google_oauth_client_id=os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip(),
        admin_emails=_csv_emails(os.environ.get("ADMIN_EMAILS")),
        member_emails=_csv_emails(os.environ.get("MEMBER_EMAILS")),
        allowlist_file=allowlist_file,
        wake_origin=os.environ.get("WAKE_ORIGIN", "").strip().rstrip("/"),
        base_domain=os.environ.get("BASE_DOMAIN", "").strip().lower(),
        dev_bypass_email=dev_bypass,
        data_dir=data_dir,
        db_path=db_path,
        activity_file=activity_file,
        sentry_backend_dsn=os.environ.get("SENTRY_BACKEND_DSN", "").strip(),
        sentry_environment=os.environ.get("SENTRY_ENVIRONMENT", "development").strip(),
    )
'''


def _render_main_py(key: str, name: str) -> str:
    return f'''"""FastAPI entrypoint for {name} (backed by toolbox_core)."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from toolbox_core.auth import (
    AuthError,
    TokenSigner,
    healthz_response,
    install_origin_csrf_middleware,
    is_dev_bypass_allowed,
    verify_google_id_token,
)
from toolbox_core.config import build_suite_switcher_payload, touch_activity
from toolbox_core.runtime import detect_git_release, init_sentry

from app.config import Settings, load_settings

STATIC_DIR = Path(__file__).resolve().parent / "static"


class GoogleAuthPayload(BaseModel):
    credential: str


class CreateItemPayload(BaseModel):
    text: str


def _init_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path, timeout=30.0) as conn:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_email TEXT NOT NULL,
                text TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )


def create_app(
    *,
    settings: Settings | None = None,
    google_verifier: Callable[[str, str], dict[str, str]] | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    cfg.validate_runtime()
    _init_db(cfg.db_path)

    if cfg.sentry_backend_dsn:
        init_sentry(
            cfg.sentry_backend_dsn,
            environment=cfg.sentry_environment,
            release=detect_git_release(cfg.app_key, Path(__file__).resolve().parents[1]),
        )

    policy_cache = cfg.build_policy_cache()
    signer = TokenSigner(
        cfg.app_secret_key,
        cookie_name=f"{{cfg.app_key}}_session",
        salt=f"{{cfg.app_key}}-session-v1",
    )
    verifier = google_verifier or verify_google_id_token

    app = FastAPI(title=cfg.app_name, docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    install_origin_csrf_middleware(
        app,
        get_allowed_origins=[cfg.origin],
        exempt_prefixes=("/healthz",),
    )

    def current_user(request: Request, response: Response) -> dict[str, str]:
        claims = signer.read_session_from_request(request)
        if claims:
            role = policy_cache.role_for_email(claims["email"])
            if role:
                touch_activity(cfg.activity_file, data_dir=cfg.data_dir)
                return {{
                    "email": claims["email"],
                    "name": str(claims.get("name") or claims["email"].split("@")[0]),
                    "role": role,
                }}
            signer.clear_session_cookie(response, secure=cfg.secure_cookies)

        if is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies):
            email = cfg.dev_bypass_email
            role = policy_cache.role_for_email(email) or "admin"
            touch_activity(cfg.activity_file, data_dir=cfg.data_dir)
            return {{"email": email, "name": email.split("@")[0], "role": role}}

        raise HTTPException(status_code=401, detail="Sign in required.")

    @app.get("/healthz")
    def healthz() -> JSONResponse:
        return healthz_response(cfg.app_key, cfg.wake_origin)

    @app.get("/")
    def index_page() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "index.html",
            media_type="text/html; charset=utf-8",
            headers={{"Cache-Control": "no-store"}},
        )

    @app.get("/api/public-config")
    def public_config() -> dict[str, Any]:
        return {{
            "app_key": cfg.app_key,
            "app_name": cfg.app_name,
            "tagline": cfg.tagline,
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "dev_bypass_active": is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies),
        }}

    @app.post("/api/auth/google")
    def auth_google(body: GoogleAuthPayload, response: Response) -> dict[str, Any]:
        try:
            profile = verifier(body.credential, cfg.google_oauth_client_id)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

        role = policy_cache.role_for_email(profile["email"])
        if not role:
            raise HTTPException(status_code=403, detail="This Google account is not on the allowlist.")

        token = signer.sign_session(
            profile["email"],
            profile["email"],
            role,
            name=profile.get("name") or profile["email"].split("@")[0],
        )
        signer.set_session_cookie(response, token, secure=cfg.secure_cookies)
        suite = build_suite_switcher_payload(
            profile["email"],
            cfg.app_key,
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            base_domain=cfg.base_domain,
            user_role=role,
        )
        return {{
            "user": {{"email": profile["email"], "name": profile["name"], "role": role}},
            "suite": suite,
        }}

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, bool]:
        signer.clear_session_cookie(response, secure=cfg.secure_cookies)
        return {{"ok": True}}

    @app.get("/api/me")
    def api_me(user: dict[str, str] = Depends(current_user)) -> dict[str, Any]:
        suite = build_suite_switcher_payload(
            user["email"],
            cfg.app_key,
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            base_domain=cfg.base_domain,
            user_role=user["role"],
        )
        return {{"user": user, "suite": suite}}

    @app.get("/api/items")
    def list_items(user: dict[str, str] = Depends(current_user)) -> dict[str, Any]:
        with sqlite3.connect(cfg.db_path, timeout=30.0) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT id, text, created_at FROM items WHERE user_email = ? ORDER BY id DESC LIMIT 100",
                (user["email"],),
            ).fetchall()
        return {{"items": [dict(r) for r in rows]}}

    @app.post("/api/items")
    def create_item(
        body: CreateItemPayload,
        user: dict[str, str] = Depends(current_user),
    ) -> dict[str, Any]:
        text = body.text.strip()[:500]
        if not text:
            raise HTTPException(status_code=400, detail="Item text is required.")
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with sqlite3.connect(cfg.db_path, timeout=30.0) as conn:
            cur = conn.execute(
                "INSERT INTO items (user_email, text, created_at) VALUES (?, ?, ?)",
                (user["email"], text, now),
            )
            item_id = int(cur.lastrowid or 0)
        return {{"item": {{"id": item_id, "text": text, "created_at": now}}}}

    return app


app = create_app()
'''


def _render_run_server_py(name: str) -> str:
    return f'''"""Loopback uvicorn launcher for {name}."""

from __future__ import annotations

from toolbox_core.runtime import run_uvicorn

from app.config import load_settings


def main() -> None:
    cfg = load_settings()
    run_uvicorn("app.main:app", host="127.0.0.1", port=cfg.port)


if __name__ == "__main__":
    main()
'''


def _render_index_html(key: str, name: str, tagline: str) -> str:
    subtitle = tagline or f"Private {name} workspace"
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="color-scheme" content="light dark">
  <meta name="theme-color" content="#f8f7f4" media="(prefers-color-scheme: light)">
  <meta name="theme-color" content="#131518" media="(prefers-color-scheme: dark)">
  <title>{name}</title>
  <link rel="stylesheet" href="/static/styles.css?v=1">
  <script src="https://accounts.google.com/gsi/client" async defer></script>
  <script src="/static/app.js?v=1" defer></script>
</head>
<body>
  <div id="auth-gate" class="auth-gate" hidden>
    <main class="auth-card">
      <h1 id="auth-title">{name}</h1>
      <p class="muted">{subtitle}</p>
      <div id="google-signin-slot" class="google-slot"></div>
      <div id="auth-error" class="banner banner-error" role="alert" hidden></div>
    </main>
  </div>

  <div id="app-shell" class="app-shell" hidden>
    <header class="topbar">
      <div class="topbar-left">
        <h1 class="brand-name">{name}</h1>
      </div>
      <div class="topbar-right">
        <button
          id="suite-switcher-btn"
          type="button"
          class="btn-icon suite-switcher-btn"
          popovertarget="suite-switcher-popover"
          aria-label="App menu &amp; Personal Suite"
          title="Personal Suite &amp; Account"
        >
          <svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
            <rect x="1.5" y="1.5" width="5.2" height="5.2" rx="1.2"/>
            <rect x="9.3" y="1.5" width="5.2" height="5.2" rx="1.2"/>
            <rect x="1.5" y="9.3" width="5.2" height="5.2" rx="1.2"/>
            <rect x="9.3" y="9.3" width="5.2" height="5.2" rx="1.2"/>
          </svg>
        </button>
        <nav id="suite-switcher-popover" class="suite-popover" popover="auto" aria-label="App menu and Personal Suite">
          <div id="suite-apps-section" class="suite-apps-section">
            <div class="suite-popover-header">Personal Suite</div>
            <div id="suite-switcher-list" class="suite-list"></div>
          </div>
          <div class="suite-account-section">
            <div id="suite-account-user" class="suite-account-user muted" hidden></div>
            <button id="suite-logout-btn" type="button" class="suite-logout-action">
              <span>Sign Out</span>
            </button>
          </div>
        </nav>
      </div>
    </header>

    <main class="workspace">
      <section class="card">
        <h2>Quick Note</h2>
        <form id="note-form" class="note-form" autocomplete="off">
          <input
            id="note-input"
            type="text"
            placeholder="Add an entry…"
            maxlength="500"
            required
            autocomplete="off"
            data-1p-ignore="true"
            data-lpignore="true"
            data-bwignore="true"
            data-form-type="other"
          >
          <button type="submit" class="btn btn-primary">Add</button>
        </form>
        <div id="status-banner" class="banner" role="status" hidden></div>
        <ul id="items-list" class="items-list" aria-label="Saved items"></ul>
      </section>
    </main>
  </div>
</body>
</html>
"""


def _render_styles_css(accent_light: str, accent_dark: str, accent_dark_fg: str) -> str:
    return f"""/* Personal Toolbox Editorial Jewel styles (OS prefers-color-scheme only) */
:root {{
  color-scheme: light dark;
  --bg-light: #f8f7f4;
  --bg-dark: #131518;
  --surface-light: #ffffff;
  --surface-dark: #1b1e23;
  --surface-2-light: #f0eee9;
  --surface-2-dark: #232830;
  --border-light: #dedad1;
  --border-dark: #303640;
  --scrollbar-thumb-light: #747b86;
  --scrollbar-thumb-dark: #7d8796;
  --text-light: #1a1c1e;
  --text-dark: #eceff4;
  --muted-light: #5c626b;
  --muted-dark: #9aa3b2;
  --accent-light: {accent_light};
  --accent-dark: {accent_dark};
  --accent-fg-light: #ffffff;
  --accent-fg-dark: {accent_dark_fg};
  --danger-light: #a62626;
  --danger-dark: #f08080;

  --bg: var(--bg-light);
  --surface: var(--surface-light);
  --surface-2: var(--surface-2-light);
  --border: var(--border-light);
  --scrollbar-thumb: var(--scrollbar-thumb-light);
  --text: var(--text-light);
  --muted: var(--muted-light);
  --accent: var(--accent-light);
  --accent-fg: var(--accent-fg-light);
  --danger: var(--danger-light);
  --radius-sm: 6px;
  --radius: 10px;
  --target-size: 24px;
}}

@media (prefers-color-scheme: dark) {{
  :root {{
    --bg: var(--bg-dark);
    --surface: var(--surface-dark);
    --surface-2: var(--surface-2-dark);
    --border: var(--border-dark);
    --scrollbar-thumb: var(--scrollbar-thumb-dark);
    --text: var(--text-dark);
    --muted: var(--muted-dark);
    --accent: var(--accent-dark);
    --accent-fg: var(--accent-fg-dark);
    --danger: var(--danger-dark);
  }}
}}

@supports (color: light-dark(white, black)) {{
  :root {{
    --bg: light-dark(var(--bg-light), var(--bg-dark));
    --surface: light-dark(var(--surface-light), var(--surface-dark));
    --surface-2: light-dark(var(--surface-2-light), var(--surface-2-dark));
    --border: light-dark(var(--border-light), var(--border-dark));
    --scrollbar-thumb: light-dark(var(--scrollbar-thumb-light), var(--scrollbar-thumb-dark));
    --text: light-dark(var(--text-light), var(--text-dark));
    --muted: light-dark(var(--muted-light), var(--muted-dark));
    --accent: light-dark(var(--accent-light), var(--accent-dark));
    --accent-fg: light-dark(var(--accent-fg-light), var(--accent-fg-dark));
    --danger: light-dark(var(--danger-light), var(--danger-dark));
  }}
}}

@media (pointer: coarse) {{
  :root {{
    --target-size: 44px;
  }}
}}

html {{
  font-size: 100%;
  accent-color: var(--accent);
  scrollbar-color: var(--scrollbar-thumb) transparent;
}}

*, *::before, *::after {{
  box-sizing: border-box;
}}

[hidden] {{
  display: none !important;
}}

body {{
  margin: 0;
  min-height: 100dvh;
  background: var(--bg);
  color: var(--text);
  font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  font-size: 0.9375rem;
  line-height: 1.5;
}}

:where(input:not([type="checkbox"]):not([type="radio"]):not([type="range"]), select, textarea) {{
  font-family: inherit;
  line-height: inherit;
  font-size: max(1rem, 1em);
}}

@media (pointer: fine) {{
  :where(input:not([type="checkbox"]):not([type="radio"]):not([type="range"]), select, textarea) {{
    font-size: 0.9375rem;
  }}
}}

.muted {{
  color: var(--muted);
}}

.auth-gate {{
  min-height: 100dvh;
  display: grid;
  place-items: center;
  padding: 1.5rem;
}}

.auth-card {{
  width: min(420px, 100%);
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 1.5rem;
  text-align: center;
}}

.google-slot {{
  display: flex;
  justify-content: center;
  margin: 1.25rem 0 0.75rem;
  min-height: 44px;
}}

.google-slot iframe,
#google-signin-slot iframe {{
  color-scheme: light;
  background: transparent;
}}

.topbar {{
  min-block-size: 54px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: nowrap;
  gap: 0.65rem;
  padding: 0.45rem max(0.85rem, env(safe-area-inset-right, 0px)) 0.45rem max(0.85rem, env(safe-area-inset-left, 0px));
  padding-top: max(0.45rem, env(safe-area-inset-top, 0px));
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  position: relative;
  z-index: 25;
}}

.topbar-left,
.topbar-right {{
  display: flex;
  align-items: center;
  gap: 0.5rem;
  min-width: 0;
  flex-wrap: nowrap;
}}

.brand-name {{
  margin: 0;
  font-size: 1rem;
  font-weight: 700;
  letter-spacing: -0.015em;
  color: var(--text);
  white-space: nowrap;
}}

.btn {{
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: max(36px, var(--target-size));
  padding: 0.4rem 0.85rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text);
  font-family: inherit;
  font-size: 0.875rem;
  font-weight: 600;
  cursor: pointer;
}}

.btn-primary {{
  background: var(--accent);
  color: var(--accent-fg);
  border-color: transparent;
}}

.btn-sm {{
  min-height: max(32px, var(--target-size));
  padding: 0.25rem 0.65rem;
  font-size: 0.82rem;
}}

.ui-icon {{
  width: 14px;
  height: 14px;
  flex-shrink: 0;
  display: block;
}}

.ui-icon-sm {{
  width: 12px;
  height: 12px;
}}

.btn-icon {{
  min-inline-size: max(30px, var(--target-size));
  min-block-size: max(30px, var(--target-size));
  padding: 0;
  display: inline-grid;
  place-items: center;
  line-height: 1;
  color: var(--muted);
  background: transparent;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  text-box: normal;
  flex-shrink: 0;
  cursor: pointer;
}}

.btn-icon svg {{
  display: block;
}}

.btn-icon:hover:where(:not(:disabled)) {{
  color: var(--text);
  background: var(--surface-2);
}}

.btn-icon-ghost {{
  border-color: transparent;
}}

.btn-icon-danger:hover:where(:not(:disabled)) {{
  color: var(--danger);
  background: color-mix(in srgb, var(--danger) 12%, transparent);
  border-color: color-mix(in srgb, var(--danger) 32%, var(--border));
}}

.btn-chip-close {{
  width: 20px;
  height: 20px;
  min-inline-size: 20px;
  min-block-size: 20px;
  padding: 0;
  border: 0;
  border-radius: 4px;
  display: inline-grid;
  place-items: center;
  background: transparent;
  color: var(--muted);
  text-box: normal;
  flex-shrink: 0;
  cursor: pointer;
  position: relative;
}}

.btn-chip-close svg {{
  display: block;
}}

.btn-chip-close:hover:where(:not(:disabled)) {{
  color: var(--text);
  background: var(--surface-2);
}}

.btn-chip-close.btn-icon-danger:hover:where(:not(:disabled)) {{
  color: var(--danger);
  background: color-mix(in srgb, var(--danger) 12%, transparent);
}}

@media (pointer: coarse) {{
  .btn-chip-close::after {{
    content: "";
    position: absolute;
    inset: -12px -10px;
  }}
}}

.suite-popover {{
  padding: 0.45rem;
  min-width: 220px;
  border-radius: var(--radius);
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text);
  box-shadow: 0 10px 28px rgba(0, 0, 0, 0.14);
}}

@supports (position-area: block-end) {{
  .suite-popover {{
    inset: auto;
    margin: 6px 0 0 0;
    position-area: block-end span-inline-start;
    position-try-fallbacks: flip-block, flip-inline, flip-block flip-inline;
  }}
}}

@supports not (position-area: block-end) {{
  .suite-popover:is(:popover-open, .\\:popover-open) {{
    position: fixed;
    inset: var(--suite-pop-top, 56px) var(--suite-pop-right, 12px) auto auto;
    margin: 0;
  }}
}}

.suite-popover-header {{
  padding: 0.25rem 0.55rem 0.35rem;
  font-size: 0.72rem;
  font-weight: 700;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--muted);
}}

.suite-list {{
  display: flex;
  flex-direction: column;
  gap: 0.2rem;
}}

.suite-account-section {{
  margin-top: 0.45rem;
  padding-top: 0.45rem;
  border-top: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 0.2rem;
}}

.suite-account-user {{
  padding: 0.15rem 0.55rem;
  font-size: 0.78rem;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}}

.suite-logout-action {{
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0.45rem 0.55rem;
  border-radius: var(--radius-sm);
  border: none;
  background: transparent;
  color: var(--text);
  font-family: inherit;
  font-size: 0.875rem;
  font-weight: 600;
  cursor: pointer;
}}

.suite-logout-action:hover {{
  background: var(--surface-2);
}}

.suite-link {{
  display: flex;
  align-items: center;
  gap: 0.5rem;
  padding: 0.45rem 0.65rem;
  border-radius: var(--radius-sm);
  color: var(--text);
  text-decoration: none;
  font-size: 0.875rem;
}}

.suite-link:hover,
.suite-link[aria-current="page"] {{
  background: var(--surface-2);
}}

.suite-dot {{
  width: 0.5rem;
  height: 0.5rem;
  border-radius: 50%;
  flex-shrink: 0;
}}

.workspace {{
  max-width: 760px;
  margin: 1.5rem auto;
  padding-inline: 1rem;
}}

.card {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 1.25rem;
}}

.note-form {{
  display: flex;
  gap: 0.5rem;
  margin-block-end: 1rem;
}}

.note-form input {{
  flex: 1 1 auto;
  min-width: 0;
  padding: 0.45rem 0.7rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--bg);
  color: var(--text);
}}

.items-list {{
  list-style: none;
  margin: 0;
  padding: 0;
}}

.items-list li {{
  padding: 0.6rem 0.2rem;
  border-top: 1px solid var(--border);
}}

.banner {{
  padding: 0.55rem 0.8rem;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--surface-2);
  margin-block-end: 0.85rem;
  font-size: 0.875rem;
}}

.banner-error {{
  color: var(--danger);
  border-color: color-mix(in srgb, var(--danger) 40%, var(--border));
}}
"""


def _render_app_js() -> str:
    return """(() => {
  "use strict";

  const darkMedia = window.matchMedia("(prefers-color-scheme: dark)");
  const UI_ICON_PATHS = {
    close: "M4 4l8 8M12 4l-8 8",
    "arrow-left": "M13 8H3M7 4L3 8l4 4",
    "arrow-right": "M3 8h10M9 4l4 4-4 4",
    "arrow-up-right": "M5 11L11 5M6 5h5v5",
  };

  function makeUiIcon(kind, extraClass = "") {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("class", extraClass ? `ui-icon ${extraClass}` : "ui-icon");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.85");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", UI_ICON_PATHS[kind] || UI_ICON_PATHS.close);
    svg.append(path);
    return svg;
  }

  const state = {
    publicConfig: null,
    user: null,
    suite: null,
    gsiInitialized: false,
  };

  const els = {
    authGate: document.getElementById("auth-gate"),
    authTitle: document.getElementById("auth-title"),
    googleSlot: document.getElementById("google-signin-slot"),
    authError: document.getElementById("auth-error"),
    appShell: document.getElementById("app-shell"),
    suiteBtn: document.getElementById("suite-switcher-btn"),
    suitePopover: document.getElementById("suite-switcher-popover"),
    suiteAppsSection: document.getElementById("suite-apps-section"),
    suiteList: document.getElementById("suite-switcher-list"),
    suiteAccountUser: document.getElementById("suite-account-user"),
    suiteLogoutBtn: document.getElementById("suite-logout-btn"),
    noteForm: document.getElementById("note-form"),
    noteInput: document.getElementById("note-input"),
    statusBanner: document.getElementById("status-banner"),
    itemsList: document.getElementById("items-list"),
  };

  function positionSuitePopoverFallback() {
    if (!els.suiteBtn || !els.suitePopover) return;
    const rect = els.suiteBtn.getBoundingClientRect();
    els.suitePopover.style.setProperty("--suite-pop-top", `${Math.round(rect.bottom + 6)}px`);
    els.suitePopover.style.setProperty("--suite-pop-right", `${Math.max(8, Math.round(window.innerWidth - rect.right))}px`);
  }

  if (els.suitePopover) {
    els.suitePopover.addEventListener("toggle", positionSuitePopoverFallback);
    window.addEventListener("resize", positionSuitePopoverFallback);
    if (!Object.hasOwn(HTMLElement.prototype, "popover") && els.suiteBtn) {
      els.suiteBtn.addEventListener("click", () => {
        positionSuitePopoverFallback();
        els.suitePopover.classList.toggle(":popover-open");
      });
    }
  }

  function renderGoogleSignInButton() {
    if (!window.google?.accounts?.id || els.authGate.hidden) return;
    els.googleSlot.textContent = "";
    window.google.accounts.id.renderButton(els.googleSlot, {
      theme: darkMedia.matches ? "filled_black" : "outline",
      size: "large",
      width: 280,
    });
  }

  function initGoogleSignIn() {
    const clientId = state.publicConfig?.google_oauth_client_id || "";
    if (!clientId) {
      els.authError.textContent = "Google Sign-In is not configured on this server.";
      els.authError.hidden = false;
      return;
    }
    if (!window.google?.accounts?.id) {
      if (!els.authGate.hidden) setTimeout(initGoogleSignIn, 150);
      return;
    }
    if (!state.gsiInitialized) {
      window.google.accounts.id.initialize({
        client_id: clientId,
        callback: async ({ credential }) => {
          els.authError.hidden = true;
          try {
            const resp = await fetch("/api/auth/google", {
              method: "POST",
              credentials: "same-origin",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ credential }),
            });
            if (!resp.ok) {
              const data = await resp.json().catch(() => ({}));
              els.authError.textContent = data.detail || "Sign-in failed.";
              els.authError.hidden = false;
              return;
            }
            const data = await resp.json();
            await enterApp(data);
          } catch {
            els.authError.textContent = "Network error while signing in.";
            els.authError.hidden = false;
          }
        },
      });
      state.gsiInitialized = true;
    }
    renderGoogleSignInButton();
  }

  darkMedia.addEventListener("change", () => {
    if (!els.authGate.hidden && state.gsiInitialized) {
      renderGoogleSignInButton();
    }
  });

  function showAuthGate() {
    state.user = null;
    state.suite = null;
    els.appShell.hidden = true;
    els.authGate.hidden = false;
    initGoogleSignIn();
  }

  function renderSuiteSwitcher() {
    els.suiteList.textContent = "";
    const apps = state.suite?.suite_apps || [];
    if (els.suiteAppsSection) els.suiteAppsSection.hidden = apps.length === 0;
    for (const app of apps) {
      const a = document.createElement("a");
      a.className = "suite-link";
      a.href = app.url;
      if (app.current) a.setAttribute("aria-current", "page");
      const dot = document.createElement("span");
      dot.className = "suite-dot";
      dot.style.background = darkMedia.matches ? app.accent_dark || app.accent : app.accent;
      dot.setAttribute("aria-hidden", "true");
      const label = document.createElement("span");
      label.textContent = app.name;
      a.append(dot, label);
      els.suiteList.append(a);
    }
  }

  async function loadItems() {
    const resp = await fetch("/api/items", { credentials: "same-origin", cache: "no-store" });
    if (!resp.ok) return;
    const data = await resp.json();
    els.itemsList.textContent = "";
    for (const item of data.items || []) {
      const li = document.createElement("li");
      li.textContent = item.text;
      els.itemsList.append(li);
    }
  }

  async function enterApp(payload) {
    state.user = payload.user;
    state.suite = payload.suite || null;
    if (els.suiteAccountUser) {
      els.suiteAccountUser.textContent = state.user?.email || "";
      els.suiteAccountUser.hidden = !state.user?.email;
    }
    renderSuiteSwitcher();
    els.authGate.hidden = true;
    els.appShell.hidden = false;
    await loadItems();
  }

  els.noteForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = els.noteInput.value.trim();
    if (!text) return;
    const resp = await fetch("/api/items", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    });
    if (resp.ok) {
      els.noteInput.value = "";
      els.statusBanner.textContent = "Saved.";
      els.statusBanner.hidden = false;
      await loadItems();
    }
  });

  els.suiteLogoutBtn.addEventListener("click", async () => {
    try { els.suitePopover?.hidePopover?.(); } catch {}
    await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" }).catch(() => {});
    showAuthGate();
  });

  async function init() {
    const cfgResp = await fetch("/api/public-config", { cache: "no-store" }).catch(() => null);
    if (cfgResp?.ok) {
      state.publicConfig = await cfgResp.json();
      document.title = state.publicConfig.app_name;
      els.authTitle.textContent = state.publicConfig.app_name;
    }
    const meResp = await fetch("/api/me", { credentials: "same-origin", cache: "no-store" }).catch(() => null);
    if (meResp?.ok) {
      await enterApp(await meResp.json());
      return;
    }
    showAuthGate();
  }

  init();
})();
"""


def _render_test_app_py(key: str, name: str, port: int) -> str:
    return f'''"""Starter tests for {name} (UX/autofill hygiene + core endpoints)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from toolbox_core.testing import assert_ux_and_autofill_hygiene

from app.config import Settings
from app.main import create_app

APP_DIR = Path(__file__).resolve().parents[1]


def _make_settings(tmp_path: Path, **overrides) -> Settings:
    defaults = {{
        "app_key": {key!r},
        "app_name": {name!r},
        "tagline": "Test workspace",
        "origin": "http://127.0.0.1:{port}",
        "port": {port},
        "app_secret_key": "a" * 64,
        "google_oauth_client_id": "test-client.apps.googleusercontent.com",
        "admin_emails": frozenset({{"admin@example.com"}}),
        "member_emails": frozenset(),
        "allowlist_file": None,
        "wake_origin": "",
        "base_domain": "",
        "dev_bypass_email": "",
        "data_dir": tmp_path / "data",
        "db_path": tmp_path / "data" / "{key}.db",
        "activity_file": tmp_path / "data" / ".last-active",
    }}
    defaults.update(overrides)
    return Settings(**defaults)


def test_ux_and_autofill_hygiene() -> None:
    assert_ux_and_autofill_hygiene(APP_DIR)


def test_healthz_public_config_and_me_auth_boundary(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    client = TestClient(app)

    hz = client.get("/healthz")
    assert hz.status_code == 200
    assert hz.json() == {{"ok": True, "app": {key!r}}}

    pub = client.get("/api/public-config")
    assert pub.status_code == 200
    assert pub.json()["app_key"] == {key!r}
    assert pub.json()["app_name"] == {name!r}

    assert client.get("/api/me").status_code == 401


def test_dev_bypass_me_and_items_crud(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path, dev_bypass_email="admin@example.com"))
    client = TestClient(app)

    me = client.get("/api/me")
    assert me.status_code == 200
    body = me.json()
    assert body["user"]["email"] == "admin@example.com"
    assert "suite" in body and "suite_apps" in body["suite"]

    created = client.post("/api/items", json={{"text": "Hello Toolbox"}})
    assert created.status_code == 200
    assert created.json()["item"]["text"] == "Hello Toolbox"

    listed = client.get("/api/items")
    assert listed.status_code == 200
    assert len(listed.json()["items"]) == 1
'''


def scaffold_app(
    root_dir: Path,
    key: str,
    name: str,
    *,
    tagline: str = "",
    category: str = "personal",
    port: int | None = None,
    accent_light: str | None = None,
    accent_dark: str | None = None,
    accent_name: str | None = None,
    register_local: bool = True,
) -> dict[str, Any]:
    """Scaffold a new toolbox_core-backed app under apps/<key>/ and register in catalog.local.json."""
    root = root_dir.resolve()
    norm_key = key.strip().lower()
    if not APP_KEY_RE.match(norm_key) or norm_key in _RESERVED_APP_KEYS:
        raise ValueError(
            f"Invalid or reserved app key {key!r}. Use 1-32 lowercase letters, digits, or hyphens."
        )
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("App display name (--name) is required.")

    cat = load_catalog(root)
    if norm_key in cat.apps:
        raise ValueError(f"App key {norm_key!r} already exists in the catalog.")

    app_dir = root / "apps" / norm_key
    if app_dir.exists():
        raise ValueError(f"App directory already exists: {app_dir}")

    used_ports: set[int] = set()
    used_lights: set[str] = set()
    used_darks: set[str] = set()
    used_prefixes: set[str] = set()
    for spec in cat.apps.values():
        used_ports.update(spec.all_ports())
        if spec.accent_light:
            used_lights.add(spec.accent_light.lower())
        if spec.accent_dark:
            used_darks.add(spec.accent_dark.lower())
        used_prefixes.add(spec.env_prefix.upper())

    if port is None:
        chosen_port = _pick_next_port(used_ports, start=8170)
    else:
        if not (1 <= int(port) <= 65535):
            raise ValueError(f"Port out of range (1-65535): {port}")
        if int(port) in used_ports:
            raise ValueError(f"Port {port} is already allocated in the catalog.")
        chosen_port = int(port)

    chosen_accent_name, chosen_light, chosen_dark, dark_fg = _pick_accent(
        used_lights,
        used_darks,
        accent_light=accent_light,
        accent_dark=accent_dark,
        accent_name=accent_name,
    )

    env_prefix = re.sub(r"[^A-Z0-9]+", "_", norm_key.upper()).strip("_") or "APP"
    if env_prefix in used_prefixes:
        env_prefix = f"{env_prefix}_APP"
    clean_tagline = (tagline or f"Private {clean_name} workspace").strip()
    clean_category = (category or "personal").strip().lower()

    files_to_write: dict[Path, str] = {
        app_dir / "pyproject.toml": _render_pyproject(norm_key, clean_name),
        app_dir / ".env.example": _render_env_example(norm_key, env_prefix, chosen_port),
        app_dir / "app" / "__init__.py": f'"""{clean_name} package."""\n',
        app_dir / "app" / "config.py": _render_config_py(
            norm_key, clean_name, clean_tagline, env_prefix, chosen_port
        ),
        app_dir / "app" / "main.py": _render_main_py(norm_key, clean_name),
        app_dir / "app" / "run_server.py": _render_run_server_py(clean_name),
        app_dir / "app" / "static" / "index.html": _render_index_html(norm_key, clean_name, clean_tagline),
        app_dir / "app" / "static" / "styles.css": _render_styles_css(chosen_light, chosen_dark, dark_fg),
        app_dir / "app" / "static" / "app.js": _render_app_js(),
        app_dir / "tests" / "test_app.py": _render_test_app_py(norm_key, clean_name, chosen_port),
    }

    created_files: list[str] = []
    for path, content in files_to_write.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        created_files.append(str(path.relative_to(root)))

    catalog_entry: dict[str, Any] = {
        "name": clean_name,
        "tagline": clean_tagline,
        "category": clean_category,
        "path": f"apps/{norm_key}",
        "group": "advisor",
        "accent": {
            "name": chosen_accent_name,
            "light": chosen_light,
            "dark": chosen_dark,
        },
        "ports": {"main": chosen_port},
        "subdomains": {"main": norm_key},
        "env_prefix": env_prefix,
        "origin_env": f"{env_prefix}_ORIGIN",
        "port_env": f"{env_prefix}_PORT",
        "run_module": "app.run_server",
        "service_name": norm_key,
        "runtime_dir": norm_key,
        "activity_env": f"{env_prefix}_ACTIVITY_FILE",
        "dev_bypass_env": f"{env_prefix}_DEV_BYPASS_EMAIL",
        "agent_image_env": f"{env_prefix}_AGENT_IMAGE",
        "sandbox_network_env": f"{env_prefix}_SANDBOX_NETWORK",
        "secrets_needed": ["GEMINI_API_KEY", "GOOGLE_OAUTH_CLIENT_ID"],
        "optional_secrets": [],
        "backup": {
            "sqlite_db": f"data/{norm_key}.db",
            "include_globs": ["data/custom_*"],
            "exclude_globs": ["data/users/**"],
        },
        "customization_hooks": [],
    }

    local_catalog_path = root / "catalog.local.json"
    registered = False
    if register_local:
        if local_catalog_path.is_file():
            local_doc = json.loads(local_catalog_path.read_text(encoding="utf-8"))
            if not isinstance(local_doc, dict):
                local_doc = {}
        else:
            local_doc = {}
        apps_map = local_doc.setdefault("apps", {})
        if not isinstance(apps_map, dict):
            raise TypeError("catalog.local.json 'apps' must be a JSON object.")
        apps_map[norm_key] = catalog_entry
        local_catalog_path.write_text(json.dumps(local_doc, indent=2) + "\n", encoding="utf-8")
        # Validate merged catalog immediately
        load_catalog(root)
        registered = True

    return {
        "ok": True,
        "status": "ok",
        "key": norm_key,
        "name": clean_name,
        "path": f"apps/{norm_key}",
        "port": chosen_port,
        "accent": {
            "name": chosen_accent_name,
            "light": chosen_light,
            "dark": chosen_dark,
        },
        "registered_in": str(local_catalog_path) if registered else "",
        "files_created": created_files,
        "next_steps": [
            f"Run `./setup.sh test --app {norm_key} --json` to verify UX/autofill hygiene and starter endpoints.",
            f"Run `./setup.sh dev {norm_key}` to preview locally with an ephemeral DB.",
        ],
    }
