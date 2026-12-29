"""Scaffold thin, battery-powered Personal Toolbox apps (`advisor` | `studio` | `minimal`)."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any

from suite.catalog import APP_KEY_RE, load_catalog

_RESERVED_APP_KEYS = frozenset(
    {"admin", "api", "internal", "static", "healthz", "auth", "feedback", "wake"}
)
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
VALID_TEMPLATES: tuple[str, ...] = ("advisor", "studio", "minimal")

# Fresh Editorial Jewel palette — 100% unused by all 12 built-in catalog.json apps;
# every pair verified >= 6.5:1 WCAG AA/AAA on #ffffff, #f8f7f4, #1b1e23, and dark_fg.
_JEWEL_PALETTE: tuple[tuple[str, str, str, str], ...] = (
    ("Slate Teal", "#2b5b6c", "#84c5db", "#0a1e26"),
    ("Burgundy Fig", "#7d2948", "#eb92b2", "#290915"),
    ("Spruce Emerald", "#146350", "#66d4b8", "#06241c"),
    ("Amethyst Royal", "#63358f", "#c89df2", "#1e0b30"),
    ("Midnight Cobalt", "#23478a", "#89b0f5", "#0a1730"),
    ("Copper Rose", "#8c3353", "#f094b4", "#2b0a17"),
    ("Moss Jade", "#366334", "#92d48f", "#0e240d"),
    ("Marine Petrol", "#175973", "#6fc6e8", "#051d26"),
    ("Cinnamon Clay", "#8f411b", "#f0a078", "#2b1105"),
    ("Storm Indigo", "#3c478f", "#9aa6f2", "#101430"),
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
        light = (accent_light or "#2b5b6c").strip()
        dark = (accent_dark or "#84c5db").strip()
        if not _HEX_COLOR_RE.match(light):
            raise ValueError(f"accent_light must be a 6-digit hex color (#RRGGBB), got {light!r}.")
        if not _HEX_COLOR_RE.match(dark):
            raise ValueError(f"accent_dark must be a 6-digit hex color (#RRGGBB), got {dark!r}.")
        return (accent_name or "Custom Jewel").strip(), light.lower(), dark.lower(), "#0d1117"

    for name, light, dark, dark_fg in _JEWEL_PALETTE:
        if light.lower() not in used_lights and dark.lower() not in used_darks:
            return name, light, dark, dark_fg
    return _JEWEL_PALETTE[0]


def _py_docstring(text: str) -> str:
    """Render a valid single-line triple-quoted Python docstring literal for arbitrary text."""
    clean = " ".join(text.replace("\\", "\\\\").replace('"""', r'\"\"\"').splitlines())
    if clean.endswith('"'):
        clean = clean[:-1] + r'\"'
    return f'"""{clean}"""'


def _render_pyproject(key: str, name: str) -> str:
    desc_literal = json.dumps(f"{name} — Personal Toolbox app", ensure_ascii=False)
    return (
        '[build-system]\nrequires = ["setuptools>=68"]\nbuild-backend = "setuptools.build_meta"\n\n'
        f'[project]\nname = "toolbox-{key}"\nversion = "0.1.0"\n'
        f'description = {desc_literal}\nrequires-python = ">=3.12"\n'
        'dependencies = [\n'
        '    "fastapi>=0.115.0,<1.0", "uvicorn[standard]>=0.30.0,<1.0",\n'
        '    "python-dotenv>=1.0.1,<2.0", "itsdangerous>=2.2.0,<3.0",\n'
        '    "google-auth>=2.35.0,<3.0", "requests>=2.32.0,<3.0",\n'
        '    "personal-toolbox-core>=0.1.0",\n'
        ']\n\n'
        '[project.optional-dependencies]\ndev = ["pytest>=8.0", "httpx>=0.27.0,<1.0", "ruff>=0.6.0"]\n\n'
        '[tool.uv.sources]\npersonal-toolbox-core = { path = "../../packages/toolbox-core", editable = true }\n\n'
        '[tool.setuptools.packages.find]\ninclude = ["app*"]\n\n'
        '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n\n'
        '[tool.ruff]\nline-length = 110\ntarget-version = "py312"\n'
        '[tool.ruff.lint]\nselect = ["E", "F", "B", "I", "UP"]\nignore = ["E501"]\n'
        '[tool.ruff.lint.flake8-bugbear]\nextend-immutable-calls = ["fastapi.Depends"]\n'
    )


def _render_env_example(key: str, env_prefix: str, port: int, *, include_ai: bool) -> str:
    ai_line = "GEMINI_API_KEY=\n" if include_ai else ""
    return (
        f"# {key} configuration (copy to .env with chmod 600 — never commit .env!)\n"
        f"{env_prefix}_ORIGIN=http://127.0.0.1:{port}\n"
        f"{env_prefix}_PORT={port}\n"
        "APP_SECRET_KEY=replace-with-64-hex-chars\n"
        f"GOOGLE_OAUTH_CLIENT_ID=\n{ai_line}"
        "ADMIN_EMAILS=admin@example.com\nMEMBER_EMAILS=\nALLOWLIST_FILE=\n"
        "ADMIN_AUTH_MODE=api_key\nADMIN_GEMINI_DIR=\n"
        f"{env_prefix}_AGENT_IMAGE=study-agent:latest\n"
        f"{env_prefix}_SANDBOX_NETWORK=study_sandbox_net\n"
        f"WAKE_ORIGIN=\nBASE_DOMAIN=\n{env_prefix}_DEV_BYPASS_EMAIL=\n{env_prefix}_ACTIVITY_FILE=\n"
    )


def _render_config_py(
    key: str, name: str, tagline: str, env_prefix: str, port: int, *, include_ai: bool
) -> str:
    doc = _py_docstring(f"Configuration loader for {name} (backed by toolbox_core).")
    ai_field = '    gemini_api_key: str = ""\n' if include_ai else ""
    ai_arg = '        gemini_api_key=os.environ.get("GEMINI_API_KEY", "").strip(),\n' if include_ai else ""
    return f'''{doc}

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from toolbox_core.config import AllowlistPolicyCache, default_activity_file, validate_https_runtime

APP_KEY, APP_NAME, APP_TAGLINE, ENV_PREFIX = {key!r}, {name!r}, {tagline!r}, {env_prefix!r}


def _csv(raw: str | None) -> frozenset[str]:
    return frozenset(s.strip().lower() for s in (raw or "").split(",") if s.strip())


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
    admin_auth_mode: str = "api_key"
    admin_gemini_dir: Path | None = None
    agent_image: str = "study-agent:latest"
    sandbox_network: str = "study_sandbox_net"
    users_dir: Path | None = None
{ai_field}
    @property
    def secure_cookies(self) -> bool:
        return self.origin.startswith("https://")

    def validate_runtime(self) -> None:
        validate_https_runtime(
            self.app_secret_key, self.secure_cookies, self.dev_bypass_email,
            dev_bypass_env_name=f"{{ENV_PREFIX}}_DEV_BYPASS_EMAIL",
        )

    def build_policy_cache(self) -> AllowlistPolicyCache:
        return AllowlistPolicyCache(
            self.allowlist_file, fallback_admins=self.admin_emails, fallback_members=self.member_emails
        )


def load_settings(app_dir: Path | None = None) -> Settings:
    base = (app_dir or Path(__file__).resolve().parents[1]).resolve()
    if (base / ".env").is_file():
        load_dotenv(base / ".env", override=False)
    try:
        port = int(os.environ.get(f"{{ENV_PREFIX}}_PORT", "{port}").strip())
    except ValueError:
        port = {port}
    data_dir = Path(os.environ.get(f"{{ENV_PREFIX}}_DATA_DIR") or os.environ.get("DATA_DIR") or str(base / "data")).expanduser()
    db_path = Path(os.environ.get(f"{{ENV_PREFIX}}_DB_PATH") or os.environ.get("DB_PATH") or str(data_dir / f"{{APP_KEY}}.db")).expanduser()
    al_raw, act_raw = os.environ.get("ALLOWLIST_FILE", "").strip(), os.environ.get(f"{{ENV_PREFIX}}_ACTIVITY_FILE", "").strip()
    admin_gemini_raw = os.environ.get("ADMIN_GEMINI_DIR", "").strip()
    return Settings(
        app_key=APP_KEY, app_name=APP_NAME, tagline=APP_TAGLINE, port=port,
        origin=os.environ.get(f"{{ENV_PREFIX}}_ORIGIN", f"http://127.0.0.1:{{port}}").strip().rstrip("/"),
        app_secret_key=os.environ.get("APP_SECRET_KEY", "dev-insecure-change-me").strip(),
        google_oauth_client_id=os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip(),
        admin_emails=_csv(os.environ.get("ADMIN_EMAILS")), member_emails=_csv(os.environ.get("MEMBER_EMAILS")),
        allowlist_file=Path(al_raw).expanduser() if al_raw else None,
        wake_origin=os.environ.get("WAKE_ORIGIN", "").strip().rstrip("/"),
        base_domain=os.environ.get("BASE_DOMAIN", "").strip().lower(),
        dev_bypass_email=(os.environ.get(f"{{ENV_PREFIX}}_DEV_BYPASS_EMAIL") or os.environ.get("DEV_BYPASS_EMAIL") or "").strip().lower(),
        data_dir=data_dir, db_path=db_path,
        activity_file=Path(act_raw).expanduser() if act_raw else default_activity_file(APP_KEY),
        admin_auth_mode=os.environ.get("ADMIN_AUTH_MODE", "api_key").strip().lower() or "api_key",
        admin_gemini_dir=Path(admin_gemini_raw).expanduser() if admin_gemini_raw else None,
        agent_image=os.environ.get(f"{{ENV_PREFIX}}_AGENT_IMAGE", "study-agent:latest").strip() or "study-agent:latest",
        sandbox_network=os.environ.get(f"{{ENV_PREFIX}}_SANDBOX_NETWORK", "study_sandbox_net").strip() or "study_sandbox_net",
        users_dir=data_dir / "users",
{ai_arg}    )
'''


def _render_prompts_py(key: str, name: str) -> str:
    doc = _py_docstring(f"Canonical ProposalRegistry and prompt builder for {name}.")
    advisor_intro = f"You are the {name} AI Advisor. Help the user manage their entries clearly and propose structured changes when helpful."
    return f'''{doc}

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from toolbox_core.proposals import ProposalRegistry

FENCE_TAG = "{key}-proposal"


class AddItemPayload(BaseModel):
    text: str = Field(min_length=1, max_length=500, description="Entry text to save.")


def build_proposal_registry(db_path: Path) -> ProposalRegistry:
    registry = ProposalRegistry(app_key={key!r}, fence_tag=FENCE_TAG)

    @registry.action("add_item", schema=AddItemPayload, description="Save a new entry.", refresh_hints=("items",))
    def apply_add_item(payload: AddItemPayload, ctx: dict[str, Any]) -> dict[str, Any]:
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with sqlite3.connect(db_path, timeout=30.0) as conn:
            cur = conn.execute(
                "INSERT INTO items (user_email, text, created_at) VALUES (?, ?, ?)",
                (ctx["user_email"], payload.text.strip()[:500], now),
            )
            item_id = int(cur.lastrowid or 0)
        return {{"summary": f"Saved #{{item_id}}", "result": {{"id": item_id}}, "undo_payload": {{"item_id": item_id}}}}

    @registry.register_undo("add_item")
    def undo_add_item(undo_payload: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
        item_id = int(undo_payload.get("item_id") or 0)
        with sqlite3.connect(db_path, timeout=30.0) as conn:
            conn.execute("DELETE FROM items WHERE id = ? AND user_email = ?", (item_id, ctx["user_email"]))
        return {{"summary": f"Reverted #{{item_id}}"}}

    return registry


def build_system_prompt() -> str:
    return {advisor_intro!r}
'''


def _render_main_py(key: str, name: str, template: str) -> str:
    doc = _py_docstring(f"FastAPI entrypoint for {name} ({template} template powered by toolbox_core).")
    is_advisor = template == "advisor"
    is_studio = template == "studio"
    include_advisor_css = is_advisor or is_studio

    hashlib_import = "import hashlib\n" if is_advisor else ""
    abc_import = "AsyncIterator, Callable" if (is_advisor or is_studio) else "Callable"
    resp_import = (
        "FileResponse, HTMLResponse, JSONResponse, StreamingResponse"
        if (is_advisor or is_studio)
        else "FileResponse, HTMLResponse, JSONResponse"
    )
    runner_import = (
        "from toolbox_core.agent_runner import ToolboxAgentRunner, format_sse_event\n"
        if (is_advisor or is_studio)
        else ""
    )
    advisor_core_imports = (
        "from toolbox_core.gemini_extract import register_extract_endpoint\n"
        "from toolbox_core.proposals import ProposalError\n"
        if is_advisor
        else ""
    )
    prompts_import = (
        "\nfrom app.prompts import build_proposal_registry, build_system_prompt"
        if is_advisor
        else ""
    )

    extra_models = ""
    if is_advisor:
        extra_models = (
            'EXTRACT_SCHEMA: dict[str, Any] = {"type": "OBJECT", "properties": {"text": {"type": "STRING"}}, "required": ["text"]}\n'
            "class AdvisorPromptPayload(BaseModel):\n    message: str\n    model: str = 'gemini-helium-medium'\n"
            "class ProposalActionPayload(BaseModel):\n    proposal: dict[str, Any]\n"
        )
    elif is_studio:
        extra_models = (
            "class StudioTurnPayload(BaseModel):\n    message: str\n    model: str = 'gemini-helium-medium'\n"
        )

    table_name = "workspaces" if is_studio else "items"
    col_name = "title" if is_studio else "text"
    caps_expr = (
        '{"advisor": True, "autofill": True, "proposals_undo": True, "pwa": True}'
        if is_advisor
        else ('{"studio": True, "pwa": True}' if is_studio else '{"advisor": False, "pwa": True}')
    )

    kernel_setup = ""
    if is_advisor:
        kernel_setup = (
            "    registry = build_proposal_registry(cfg.db_path)\n"
            "    runner = ToolboxAgentRunner(app_key=cfg.app_key, settings=cfg, proposal_registry=registry, enable_feedback=True, inject_proposal_instructions=True)\n"
            "    app.state.proposal_registry, app.state.runner = registry, runner\n"
        )
    elif is_studio:
        kernel_setup = (
            "    runner = ToolboxAgentRunner(app_key=cfg.app_key, settings=cfg, enable_feedback=True)\n"
            "    app.state.runner = runner\n"
        )

    extract_setup = (
        '    register_extract_endpoint(\n'
        '        app, "/api/items/extract", schema=EXTRACT_SCHEMA,\n'
        '        system_prompt="Extract one concise entry summary.",\n'
        '        get_current_user=current_user, api_key=cfg.gemini_api_key,\n'
        '    )\n'
        if is_advisor
        else ""
    )

    domain_routes = (
        f'''    @app.get("/api/{table_name}")
    def list_records(user: dict[str, str] = Depends(current_user)) -> dict[str, Any]:
        with sqlite3.connect(cfg.db_path, timeout=30.0) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT id, {col_name}, created_at FROM {table_name} WHERE user_email = ? ORDER BY id DESC LIMIT 100",
                (user["email"],),
            ).fetchall()
        return {{"{table_name}": [dict(r) for r in rows]}}

    @app.post("/api/{table_name}")
    def create_record(body: CreateRecordPayload, user: dict[str, str] = Depends(current_user)) -> dict[str, Any]:
        val = body.{col_name}.strip()[:500]
        if not val:
            raise HTTPException(status_code=400, detail="Value is required.")
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with sqlite3.connect(cfg.db_path, timeout=30.0) as conn:
            cur = conn.execute(
                "INSERT INTO {table_name} (user_email, {col_name}, created_at) VALUES (?, ?, ?)",
                (user["email"], val, now),
            )
            rec_id = int(cur.lastrowid or 0)
        return {{"{table_name[:-1]}": {{"id": rec_id, "{col_name}": val, "created_at": now}}}}

    @app.delete("/api/{table_name}/{{record_id}}")
    def delete_record(record_id: int, user: dict[str, str] = Depends(current_user)) -> dict[str, bool]:
        with sqlite3.connect(cfg.db_path, timeout=30.0) as conn:
            conn.execute("DELETE FROM {table_name} WHERE id = ? AND user_email = ?", (record_id, user["email"]))
        return {{"ok": True}}
'''
    )

    ai_routes = ""
    if is_advisor:
        ai_routes = '''
    @app.post("/api/advisor/proposals/apply")
    def apply_proposal(body: ProposalActionPayload, user: dict[str, str] = Depends(current_user)) -> dict[str, Any]:
        try:
            return registry.apply_one(body.proposal, context={"user_email": user["email"]})
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.post("/api/advisor/proposals/undo")
    def undo_proposal(body: ProposalActionPayload, user: dict[str, str] = Depends(current_user)) -> dict[str, Any]:
        try:
            return registry.undo_applied(body.proposal, context={"user_email": user["email"]})
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @app.post("/api/advisor/stream")
    async def stream_advisor(body: AdvisorPromptPayload, user: dict[str, str] = Depends(current_user)) -> StreamingResponse:
        prompt = f"{build_system_prompt()}\\n\\nUser: {body.message.strip()}"
        ws_slug = hashlib.sha256(user["email"].encode("utf-8")).hexdigest()[:16]
        ws_dir = cfg.data_dir / "advisor-workspaces" / ws_slug
        ws_dir.mkdir(parents=True, exist_ok=True)

        async def _events() -> AsyncIterator[str]:
            async for ev in runner.stream_turn(
                prompt=prompt,
                scope_id=f"{user['email']}:advisor",
                user_id=user["email"],
                user_role=user["role"],
                workspace_dir=ws_dir,
                model=body.model,
            ):
                yield format_sse_event(ev)

        return StreamingResponse(
            _events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/advisor/cancel")
    async def cancel_advisor(user: dict[str, str] = Depends(current_user)) -> dict[str, bool]:
        return {"ok": True, "cancelled": await runner.cancel(f"{user['email']}:advisor")}
'''
    elif is_studio:
        ai_routes = '''
    def _require_workspace(workspace_id: int, user_email: str) -> dict[str, Any]:
        with sqlite3.connect(cfg.db_path, timeout=30.0) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT id, title, created_at FROM workspaces WHERE id = ? AND user_email = ?",
                (workspace_id, user_email),
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Workspace not found.")
        return dict(row)

    @app.post("/api/workspaces/{workspace_id}/turns")
    async def stream_turn(workspace_id: int, body: StudioTurnPayload, user: dict[str, str] = Depends(current_user)) -> StreamingResponse:
        _require_workspace(workspace_id, user["email"])
        ws_dir = cfg.data_dir / "workspaces" / str(workspace_id)
        ws_dir.mkdir(parents=True, exist_ok=True)

        async def _events() -> AsyncIterator[str]:
            async for ev in runner.stream_turn(
                prompt=body.message.strip(),
                workspace_dir=ws_dir,
                scope_id=f"{user['email']}:ws:{workspace_id}",
                user_id=user["email"],
                user_role=user["role"],
                model=body.model,
            ):
                yield format_sse_event(ev)

        return StreamingResponse(
            _events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/workspaces/{workspace_id}/cancel")
    async def cancel_turn(workspace_id: int, user: dict[str, str] = Depends(current_user)) -> dict[str, bool]:
        _require_workspace(workspace_id, user["email"])
        return {"ok": True, "cancelled": await runner.cancel(f"{user['email']}:ws:{workspace_id}")}
'''

    return f'''{doc}

from __future__ import annotations

{hashlib_import}import sqlite3
from collections.abc import {abc_import}
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import {resp_import}
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
{runner_import}from toolbox_core.auth import (
    AuthError,
    TokenSigner,
    healthz_response,
    install_origin_csrf_middleware,
    is_dev_bypass_allowed,
    verify_google_id_token,
)
from toolbox_core.bootstrap import register_bootstrap_routes
from toolbox_core.config import build_suite_switcher_payload, touch_activity
{advisor_core_imports}from toolbox_core.ui import mount_toolbox_ui, sw_response, toolbox_ui_head_tags

from app.config import Settings, load_settings{prompts_import}

STATIC_DIR = Path(__file__).resolve().parent / "static"


class GoogleAuthPayload(BaseModel):
    credential: str


class CreateRecordPayload(BaseModel):
    {col_name}: str


{extra_models}
def _init_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path, timeout=30.0) as conn:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS {table_name} ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, user_email TEXT NOT NULL, "
            "{col_name} TEXT NOT NULL, created_at TEXT NOT NULL)"
        )


def create_app(
    *,
    settings: Settings | None = None,
    google_verifier: Callable[[str, str], dict[str, str]] | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    cfg.validate_runtime()
    _init_db(cfg.db_path)

    policy_cache = cfg.build_policy_cache()
    signer = TokenSigner(cfg.app_secret_key, cookie_name=f"{{cfg.app_key}}_session", salt=f"{{cfg.app_key}}-v1")
    verifier = google_verifier or verify_google_id_token

    app = FastAPI(title=cfg.app_name, docs_url=None, redoc_url=None)
{kernel_setup}    mount_toolbox_ui(app)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    install_origin_csrf_middleware(app, get_allowed_origins=[cfg.origin], exempt_prefixes=("/healthz",))

    def current_user(request: Request, response: Response) -> dict[str, str]:
        claims = signer.read_session_from_request(request)
        if claims:
            role = policy_cache.role_for_email(claims["email"])
            if role:
                touch_activity(cfg.activity_file, data_dir=cfg.data_dir)
                return {{"email": claims["email"], "name": str(claims.get("name") or claims["email"].split("@")[0]), "role": role}}
            signer.clear_session_cookie(response, secure=cfg.secure_cookies)
        if is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies):
            email = cfg.dev_bypass_email
            role = policy_cache.role_for_email(email) or "admin"
            touch_activity(cfg.activity_file, data_dir=cfg.data_dir)
            return {{"email": email, "name": email.split("@")[0], "role": role}}
        raise HTTPException(status_code=401, detail="Sign in required.")

    register_bootstrap_routes(
        app, app_key=cfg.app_key, get_current_user=current_user, capabilities={caps_expr},
        allowlist_file=cfg.allowlist_file, wake_origin=cfg.wake_origin, base_domain=cfg.base_domain,
    )
{extract_setup}
    @app.get("/healthz")
    def healthz() -> JSONResponse:
        return healthz_response(cfg.app_key, cfg.wake_origin)

    @app.get("/")
    def index_page() -> HTMLResponse:
        raw = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        head = toolbox_ui_head_tags(cfg.app_key, include_advisor={include_advisor_css!r})
        return HTMLResponse(raw.replace("<!-- toolbox:ui-head -->", head), headers={{"Cache-Control": "no-store"}})

    @app.get("/manifest.json")
    def manifest() -> FileResponse:
        return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")

    @app.get("/sw.js")
    def service_worker() -> Response:
        return sw_response(cfg.app_key, app_static_dir=STATIC_DIR)

    @app.get("/api/public-config")
    def public_config() -> dict[str, Any]:
        return {{
            "app_key": cfg.app_key, "app_name": cfg.app_name, "tagline": cfg.tagline,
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
        token = signer.sign_session(profile["email"], profile["email"], role, name=profile.get("name") or "")
        signer.set_session_cookie(response, token, secure=cfg.secure_cookies)
        suite = build_suite_switcher_payload(
            profile["email"], cfg.app_key, allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin, base_domain=cfg.base_domain, user_role=role,
        )
        return {{"user": {{"email": profile["email"], "name": profile["name"], "role": role}}, "suite": suite}}

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, bool]:
        signer.clear_session_cookie(response, secure=cfg.secure_cookies)
        return {{"ok": True}}

{domain_routes}{ai_routes}
    return app


app = create_app()
'''


def _render_run_server_py(name: str) -> str:
    doc = _py_docstring(f"Loopback uvicorn launcher for {name}.")
    return f'''{doc}

from __future__ import annotations

from toolbox_core.runtime import run_uvicorn

from app.config import load_settings


def main() -> None:
    run_uvicorn("app.main:app", host="127.0.0.1", port=load_settings().port)


if __name__ == "__main__":
    main()
'''


def _render_manifest_json(name: str, tagline: str) -> str:
    return json.dumps(
        {
            "name": name,
            "short_name": name[:16],
            "description": tagline or f"Private {name} workspace",
            "start_url": "/",
            "display": "standalone",
            "background_color": "#f8f7f4",
            "theme_color": "#f8f7f4",
        },
        indent=2,
    ) + "\n"


def _render_index_html_minimal(name: str, tagline: str) -> str:
    safe_name = html.escape(name)
    safe_subtitle = html.escape(tagline or f"Private {name} workspace")
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="color-scheme" content="light dark">
  <meta name="theme-color" content="#f8f7f4" media="(prefers-color-scheme: light)">
  <meta name="theme-color" content="#131518" media="(prefers-color-scheme: dark)">
  <title>{safe_name}</title>
  <link rel="manifest" href="/manifest.json">
  <!-- toolbox:ui-head -->
  <link rel="stylesheet" href="/static/styles.css">
  <script src="https://accounts.google.com/gsi/client" async defer></script>
  <script type="module" src="/static/app.js"></script>
</head>
<body>
  <div id="auth-gate" class="auth-gate" hidden>
    <main class="auth-card">
      <h1 id="auth-title">{safe_name}</h1>
      <p class="muted">{safe_subtitle}</p>
      <div id="google-signin-slot" class="google-slot"></div>
      <div id="auth-error" class="banner banner-error" role="alert" hidden></div>
    </main>
  </div>
  <div id="app-shell" class="app-shell" hidden>
    <header class="topbar">
      <div class="topbar-left"><h1 class="brand-name">{safe_name}</h1></div>
      <div class="topbar-right"><tb-suite-menu id="suite-menu"></tb-suite-menu></div>
    </header>
    <main class="minimal-main">
      <section class="card">
        <h2>Quick Note</h2>
        <form id="note-form" class="note-form" autocomplete="off">
          <input id="note-input" type="text" class="tb-input" placeholder="Add an entry…" maxlength="500" required
                 autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other">
          <button type="submit" class="btn btn-primary"><span>Add</span></button>
        </form>
        <ul id="items-list" class="items-list" aria-label="Saved items"></ul>
      </section>
    </main>
  </div>
  <tb-toast-host id="toast-host"></tb-toast-host>
</body>
</html>
"""


def _render_index_html_advisor(name: str, tagline: str) -> str:
    safe_name = html.escape(name)
    safe_subtitle = html.escape(tagline or f"Private {name} workspace")
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="color-scheme" content="light dark">
  <meta name="theme-color" content="#f8f7f4" media="(prefers-color-scheme: light)">
  <meta name="theme-color" content="#131518" media="(prefers-color-scheme: dark)">
  <title>{safe_name}</title>
  <link rel="manifest" href="/manifest.json">
  <!-- toolbox:ui-head -->
  <link rel="stylesheet" href="/static/styles.css">
  <script src="https://accounts.google.com/gsi/client" async defer></script>
  <script type="module" src="/static/app.js"></script>
</head>
<body>
  <div id="auth-gate" class="auth-gate" hidden>
    <main class="auth-card">
      <h1 id="auth-title">{safe_name}</h1>
      <p class="muted">{safe_subtitle}</p>
      <div id="google-signin-slot" class="google-slot"></div>
      <div id="auth-error" class="banner banner-error" role="alert" hidden></div>
    </main>
  </div>
  <div id="app-shell" class="app-shell" hidden>
    <header class="topbar">
      <div class="topbar-left">
        <button id="toggle-advisor-btn" type="button" class="btn-icon advisor-toggle-btn"
                aria-expanded="true" aria-label="Toggle AI Advisor" title="AI Advisor (Ctrl/Cmd+.)">
          <tb-icon name="robot" size="18"></tb-icon>
        </button>
        <h1 class="brand-name">{safe_name}</h1>
      </div>
      <div class="topbar-right">
        <button id="add-item-btn" type="button" class="btn-icon" aria-label="Add entry with Autofill" title="Add entry">
          <tb-icon name="plus"></tb-icon>
        </button>
        <tb-suite-menu id="suite-menu"></tb-suite-menu>
      </div>
    </header>
    <div id="workspace-layout" class="workspace-layout">
      <aside id="advisor-pane" class="advisor-pane" aria-label="AI Advisor">
        <div class="advisor-head">
          <span class="advisor-title"><tb-icon name="robot"></tb-icon><span>AI Advisor</span></span>
          <button id="advisor-close-btn" type="button" class="btn-icon btn-icon-ghost" aria-label="Close AI Advisor">
            <tb-icon name="close"></tb-icon>
          </button>
        </div>
        <div id="advisor-messages" class="chat-messages"></div>
        <form id="advisor-form" class="chat-composer" autocomplete="off">
          <textarea id="advisor-input" class="chat-input" rows="2" placeholder="Ask AI Advisor…"
                    autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other"></textarea>
          <button id="advisor-send-btn" type="submit" class="btn btn-primary btn-sm"><span>Send</span></button>
          <button id="advisor-stop-btn" type="button" class="btn btn-ghost btn-sm" hidden><span>Stop</span></button>
        </form>
      </aside>
      <div id="advisor-resizer" class="pane-resizer" role="separator" aria-orientation="vertical" tabindex="0"></div>
      <div id="advisor-scrim" class="drawer-scrim" hidden></div>
      <main class="workspace-main">
        <section class="card main-card">
          <h2>Entries</h2>
          <form id="note-form" class="note-form" autocomplete="off">
            <input id="note-input" type="text" class="tb-input" placeholder="Quick entry…" maxlength="500" required
                   autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other">
            <button type="submit" class="btn btn-primary"><span>Add</span></button>
          </form>
          <ul id="items-list" class="items-list" aria-label="Saved items"></ul>
        </section>
      </main>
    </div>
  </div>
  <tb-autofill-modal id="item-modal" modal-title="Add Entry" endpoint="/api/items/extract" save-label="Save Entry">
    <template data-slot="manual">
      <label class="tb-field">
        <span>Entry text</span>
        <input id="modal-item-text" name="text" type="text" class="tb-input" maxlength="500" required
               autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other">
      </label>
    </template>
  </tb-autofill-modal>
  <tb-toast-host id="toast-host"></tb-toast-host>
</body>
</html>
"""


def _render_index_html_studio(name: str, tagline: str) -> str:
    safe_name = html.escape(name)
    safe_subtitle = html.escape(tagline or f"Private {name} Studio")
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <meta name="color-scheme" content="light dark">
  <meta name="theme-color" content="#f8f7f4" media="(prefers-color-scheme: light)">
  <meta name="theme-color" content="#131518" media="(prefers-color-scheme: dark)">
  <title>{safe_name}</title>
  <link rel="manifest" href="/manifest.json">
  <!-- toolbox:ui-head -->
  <link rel="stylesheet" href="/static/styles.css">
  <script src="https://accounts.google.com/gsi/client" async defer></script>
  <script type="module" src="/static/app.js"></script>
</head>
<body>
  <div id="auth-gate" class="auth-gate" hidden>
    <main class="auth-card">
      <h1 id="auth-title">{safe_name}</h1>
      <p class="muted">{safe_subtitle}</p>
      <div id="google-signin-slot" class="google-slot"></div>
      <div id="auth-error" class="banner banner-error" role="alert" hidden></div>
    </main>
  </div>
  <div id="app-shell" class="app-shell" hidden>
    <header class="topbar">
      <div class="topbar-left">
        <button id="sidebar-toggle-btn" type="button" class="btn-icon" aria-expanded="true"
                aria-label="Toggle workspaces sidebar" title="Toggle sidebar (Ctrl/Cmd+B)">
          <tb-icon name="sidebar"></tb-icon>
        </button>
        <h1 class="brand-name">{safe_name}</h1>
      </div>
      <div class="topbar-right"><tb-suite-menu id="suite-menu"></tb-suite-menu></div>
    </header>
    <div id="studio-workspace" class="workspace">
      <aside id="sidebar" class="studio-sidebar" aria-label="Workspaces">
        <form id="workspace-form" class="note-form" autocomplete="off">
          <input id="workspace-title-input" type="text" class="tb-input" placeholder="New workspace…" maxlength="200" required
                 autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other">
          <button type="submit" class="btn btn-primary btn-sm"><span>New</span></button>
        </form>
        <ul id="workspace-list" class="items-list" aria-label="Workspaces"></ul>
      </aside>
      <section class="studio-chat-pane" aria-label="Studio Conversation">
        <div id="studio-messages" class="chat-messages"></div>
        <form id="studio-form" class="chat-composer" autocomplete="off">
          <textarea id="studio-input" class="chat-input" rows="2" placeholder="Ask Studio…"
                    autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other"></textarea>
          <button id="studio-send-btn" type="submit" class="btn btn-primary btn-sm"><span>Send</span></button>
          <button id="studio-stop-btn" type="button" class="btn btn-ghost btn-sm" hidden><span>Stop</span></button>
        </form>
      </section>
      <div id="pane-resizer" class="pane-resizer" role="separator" aria-orientation="vertical" tabindex="0"></div>
      <section id="artifact-pane" class="studio-right-pane" aria-label="Artifacts">
        <div class="card"><h2>Artifacts</h2><p class="muted">Generated workspace tools appear here.</p></div>
      </section>
    </div>
  </div>
  <tb-toast-host id="toast-host"></tb-toast-host>
</body>
</html>
"""


def _render_styles_css(accent_light: str, accent_dark: str, accent_dark_fg: str, template: str) -> str:
    extra = (
        "  .studio-sidebar { padding: 0.75rem; background: var(--surface); border-right: 1px solid var(--border); overflow-y: auto; }\n"
        "  .studio-chat-pane { display: flex; flex-direction: column; min-block-size: 0; background: var(--bg); }\n"
        "  .studio-right-pane { padding: 1rem; overflow-y: auto; background: var(--surface); }\n"
        '  .workspace-select-btn { flex: 1; justify-content: flex-start; text-align: left; }\n'
        '  .workspace-select-btn[aria-current="true"] { font-weight: 600; color: var(--accent); }\n'
        if template == "studio"
        else "  .minimal-main, .main-card { max-inline-size: 760px; inline-size: 100%; margin: 1.5rem auto; padding-inline: 1rem; }\n"
        "  .advisor-head { display: flex; align-items: center; justify-content: space-between; padding: 0.65rem 0.85rem; border-bottom: 1px solid var(--border); }\n"
        "  .advisor-title { display: inline-flex; align-items: center; gap: 0.4rem; font-weight: 600; }\n"
        "  .chat-proposals { display: flex; flex-direction: column; gap: 0.5rem; margin-top: 0.5rem; }\n"
    )
    return f"""/* App-specific styles layered cleanly over @layer toolbox.* */
@layer app {{
  :root {{ --accent-light: {accent_light}; --accent-dark: {accent_dark}; --accent-fg-light: #ffffff; --accent-fg-dark: {accent_dark_fg}; }}
  .note-form {{ display: flex; gap: 0.5rem; margin-block: 0.75rem 1rem; }}
  .items-list {{ list-style: none; margin: 0; padding: 0; }}
  .items-list li {{ display: flex; align-items: center; justify-content: space-between; gap: 0.5rem; padding: 0.55rem 0.25rem; border-top: 1px solid var(--border); }}
{extra}}}
"""


_SSE_READER_JS = """async function readSSEStream(response, onEvent) {
  const reader = response.body?.getReader();
  if (!reader) return;
  const decoder = new TextDecoder();
  let buffer = "";
  let eventName = "";
  let dataLines = [];
  const dispatch = () => {
    if (!dataLines.length) { eventName = ""; return; }
    const raw = dataLines.join("\\n");
    dataLines = [];
    const typeHint = eventName;
    eventName = "";
    try {
      const parsed = JSON.parse(raw);
      onEvent(parsed.type || typeHint || "message", parsed);
    } catch {
      onEvent(typeHint || "message", { text: raw });
    }
  };
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split(/\\r?\\n/);
    buffer = lines.pop() ?? "";
    for (const line of lines) {
      if (line === "") dispatch();
      else if (line.startsWith("event:")) eventName = line.slice(6).trim();
      else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
    }
  }
  if (buffer.trim() && buffer.startsWith("data:")) dataLines.push(buffer.slice(5).trimStart());
  dispatch();
}
"""


def _render_app_js(key: str, template: str) -> str:
    if template == "studio":
        return f"""const uiBase = document.querySelector('meta[name="toolbox-ui-base"]')?.content || "/_toolbox/ui";
const $ = (id) => document.getElementById(id);

{_SSE_READER_JS}
async function boot() {{
  const ui = await import(`${{uiBase}}/ui.js`);
  let publicConfig = null;
  let activeWorkspaceId = null;
  let studioStreaming = false;
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {{}});

  ui.initPaneResizer?.({{ resizer: $("pane-resizer"), container: $("studio-workspace"), mode: "percent", cssVar: "--chat-pane-pct" }});
  $("sidebar-toggle-btn")?.addEventListener("click", () => {{
    const collapsed = $("studio-workspace").classList.toggle("sidebar-collapsed");
    $("sidebar-toggle-btn").setAttribute("aria-expanded", String(!collapsed));
  }});

  const showAuthGate = () => {{
    $("app-shell").hidden = true;
    $("auth-gate").hidden = false;
    ui.initGoogleSignIn({{
      slot: $("google-signin-slot"),
      clientId: publicConfig?.google_oauth_client_id || "",
      onCredential: async (credential) => {{
        $("auth-error").hidden = true;
        const r = await fetch("/api/auth/google", {{
          method: "POST", credentials: "same-origin",
          headers: {{ "Content-Type": "application/json" }}, body: JSON.stringify({{ credential }}),
        }});
        if (!r.ok) {{ $("auth-error").textContent = (await r.json().catch(() => ({{}}))).detail || "Sign-in failed."; $("auth-error").hidden = false; return; }}
        await enterApp(await r.json());
      }},
    }});
  }};

  const loadWorkspaces = async () => {{
    const r = await fetch("/api/workspaces", {{ credentials: "same-origin", cache: "no-store" }});
    if (!r.ok) return;
    const workspaces = (await r.json()).workspaces || [];
    if (!workspaces.some((w) => w.id === activeWorkspaceId)) {{
      activeWorkspaceId = workspaces.length ? workspaces[0].id : null;
    }}
    $("workspace-list").textContent = "";
    for (const ws of workspaces) {{
      const li = document.createElement("li");
      const selBtn = document.createElement("button");
      selBtn.type = "button";
      selBtn.className = "btn btn-ghost btn-sm workspace-select-btn";
      selBtn.textContent = ws.title;
      if (ws.id === activeWorkspaceId) selBtn.setAttribute("aria-current", "true");
      selBtn.addEventListener("click", () => {{
        activeWorkspaceId = ws.id;
        $("studio-messages").textContent = "";
        for (const btn of $("workspace-list").querySelectorAll(".workspace-select-btn")) {{
          btn.removeAttribute("aria-current");
        }}
        selBtn.setAttribute("aria-current", "true");
      }});
      const del = document.createElement("button");
      del.type = "button";
      del.className = "btn-icon btn-icon-ghost btn-icon-danger";
      del.setAttribute("aria-label", `Delete ${{ws.title}}`);
      del.append(ui.tbIcon("close"));
      del.addEventListener("click", () => {{
        li.remove();
        if (activeWorkspaceId === ws.id) activeWorkspaceId = null;
        ui.showUndoToast("Workspace removed", {{
          onUndo: () => loadWorkspaces(),
          onCommit: () => fetch(`/api/workspaces/${{ws.id}}`, {{ method: "DELETE", credentials: "same-origin", keepalive: true }}),
        }});
      }});
      li.append(selBtn, del);
      $("workspace-list").append(li);
    }}
  }};

  const enterApp = async (payload) => {{
    $("suite-menu")?.setSuite?.(payload.suite, payload.user);
    $("auth-gate").hidden = true;
    $("app-shell").hidden = false;
    await loadWorkspaces();
  }};

  $("suite-menu")?.addEventListener("tb-logout", async () => {{
    await fetch("/api/auth/logout", {{ method: "POST", credentials: "same-origin" }}).catch(() => {{}});
    showAuthGate();
  }});
  $("workspace-form").addEventListener("submit", async (e) => {{
    e.preventDefault();
    const title = $("workspace-title-input").value.trim();
    if (!title) return;
    const r = await fetch("/api/workspaces", {{ method: "POST", credentials: "same-origin", headers: {{ "Content-Type": "application/json" }}, body: JSON.stringify({{ title }}) }});
    if (r.ok) {{
      const created = await r.json();
      if (created?.workspace?.id) activeWorkspaceId = created.workspace.id;
      $("workspace-title-input").value = "";
      ui.showToast("Workspace created", {{ tone: "ok" }});
      await loadWorkspaces();
    }}
  }});
  $("studio-stop-btn").addEventListener("click", async () => {{
    if (!activeWorkspaceId) return;
    await fetch(`/api/workspaces/${{activeWorkspaceId}}/cancel`, {{ method: "POST", credentials: "same-origin" }}).catch(() => {{}});
  }});
  $("studio-form").addEventListener("submit", async (e) => {{
    e.preventDefault();
    if (studioStreaming) return;
    const msg = $("studio-input").value.trim();
    if (!msg) return;
    if (!activeWorkspaceId) {{
      ui.showToast("Create or select a workspace first.", {{ tone: "warn" }});
      return;
    }}
    const userBubble = document.createElement("div");
    userBubble.className = "chat-msg chat-msg-user";
    userBubble.textContent = msg;
    const assistantBubble = document.createElement("div");
    assistantBubble.className = "chat-msg chat-msg-assistant";
    const bodyEl = document.createElement("div");
    bodyEl.className = "chat-body";
    assistantBubble.append(bodyEl);
    $("studio-messages").append(userBubble, assistantBubble);
    $("studio-input").value = "";

    studioStreaming = true;
    $("studio-send-btn").disabled = true;
    $("studio-stop-btn").hidden = false;
    let fullText = "";
    try {{
      const resp = await fetch(`/api/workspaces/${{activeWorkspaceId}}/turns`, {{
        method: "POST",
        credentials: "same-origin",
        headers: {{ "Content-Type": "application/json" }},
        body: JSON.stringify({{ message: msg }}),
      }});
      if (!resp.ok) {{
        const detail = (await resp.json().catch(() => ({{}}))).detail || "Studio turn failed.";
        bodyEl.textContent = detail;
        ui.showToast(detail, {{ tone: "danger" }});
        return;
      }}
      await readSSEStream(resp, (evType, ev) => {{
        if (evType === "text_delta") {{
          fullText += String(ev.text || "");
          ui.renderMarkdown(bodyEl, fullText);
        }} else if (evType === "done") {{
          const finalTxt = ev.clean_text ?? ev.content ?? fullText;
          if (finalTxt) ui.renderMarkdown(bodyEl, finalTxt);
        }} else if (evType === "error") {{
          const errMsg = ev.message || ev.error || "Studio turn failed.";
          bodyEl.textContent = errMsg;
          ui.showToast(errMsg, {{ tone: "danger" }});
        }} else if (evType === "status" && ev.status === "cancelled" && !fullText) {{
          bodyEl.textContent = "Stopped.";
        }}
      }});
    }} catch {{
      bodyEl.textContent = "Connection error while streaming.";
      ui.showToast("Connection error while streaming.", {{ tone: "danger" }});
    }} finally {{
      studioStreaming = false;
      $("studio-send-btn").disabled = false;
      $("studio-stop-btn").hidden = true;
    }}
  }});

  const cfgResp = await fetch("/api/public-config", {{ cache: "no-store" }}).catch(() => null);
  if (cfgResp?.ok) {{ publicConfig = await cfgResp.json(); document.title = publicConfig.app_name; $("auth-title").textContent = publicConfig.app_name; }}
  const bootPayload = await ui.fetchBootstrap();
  if (bootPayload?.authenticated) await enterApp(bootPayload);
  else showAuthGate();
}}
boot();
"""

    sse_helper = f"\n{_SSE_READER_JS}" if template == "advisor" else ""
    advisor_wire = (
        f"""  let advisorStreaming = false;
  ui.initAdvisorDrawer?.({{
    layout: $("workspace-layout"), pane: $("advisor-pane"), scrim: $("advisor-scrim"),
    toggleBtn: $("toggle-advisor-btn"), closeBtn: $("advisor-close-btn"),
    appShell: $("app-shell"), storageKeyOpen: "{key}.advisorOpen",
  }});
  ui.initPaneResizer?.({{ resizer: $("advisor-resizer"), container: $("workspace-layout"), storageKey: "{key}.advisorWidthPx" }});
  const shortcutsCtrl = ui.initShortcutsDialog?.({{
    appShell: $("app-shell"),
    shortcuts: [{{ keys: ["Ctrl/Cmd", "."], label: "Toggle AI Advisor" }}, {{ keys: ["?"], label: "Keyboard shortcuts" }}],
  }});
  $("item-modal")?.configure?.({{
    endpoint: "/api/items/extract",
    onExtracted: (data) => {{
      const fields = data?.fields || data;
      const inp = $("item-modal").querySelector('input[name="text"]');
      if (inp && fields?.text) {{ inp.value = String(fields.text); return [inp]; }}
      return [];
    }},
  }});
  $("add-item-btn")?.addEventListener("click", () => $("item-modal")?.open?.({{ mode: "autofill" }}));
  $("item-modal")?.querySelector("form")?.addEventListener("submit", async (e) => {{
    e.preventDefault();
    const inp = $("item-modal").querySelector('input[name="text"]');
    if (!inp?.value.trim()) return;
    const r = await fetch("/api/items", {{ method: "POST", credentials: "same-origin", headers: {{ "Content-Type": "application/json" }}, body: JSON.stringify({{ text: inp.value.trim() }}) }});
    if (r.ok) {{ inp.value = ""; $("item-modal").close(); ui.showToast("Saved", {{ tone: "ok" }}); await loadItems(); }}
  }});
  $("suite-menu")?.addEventListener("tb-shortcuts", () => shortcutsCtrl?.open?.());
  $("advisor-stop-btn")?.addEventListener("click", async () => {{
    await fetch("/api/advisor/cancel", {{ method: "POST", credentials: "same-origin" }}).catch(() => {{}});
  }});
  $("advisor-form")?.addEventListener("submit", async (e) => {{
    e.preventDefault();
    if (advisorStreaming) return;
    const msg = $("advisor-input").value.trim();
    if (!msg) return;
    const userBubble = document.createElement("div");
    userBubble.className = "chat-msg chat-msg-user";
    userBubble.textContent = msg;
    const assistantBubble = document.createElement("div");
    assistantBubble.className = "chat-msg chat-msg-assistant";
    const bodyEl = document.createElement("div");
    bodyEl.className = "chat-body";
    const proposalsEl = document.createElement("div");
    proposalsEl.className = "chat-proposals";
    assistantBubble.append(bodyEl, proposalsEl);
    $("advisor-messages").append(userBubble, assistantBubble);
    $("advisor-input").value = "";

    advisorStreaming = true;
    $("advisor-send-btn").disabled = true;
    $("advisor-stop-btn").hidden = false;
    let fullText = "";
    let buildingCard = null;
    try {{
      const resp = await fetch("/api/advisor/stream", {{
        method: "POST",
        credentials: "same-origin",
        headers: {{ "Content-Type": "application/json" }},
        body: JSON.stringify({{ message: msg }}),
      }});
      if (!resp.ok) {{
        const detail = (await resp.json().catch(() => ({{}}))).detail || "Advisor request failed.";
        bodyEl.textContent = detail;
        ui.showToast(detail, {{ tone: "danger" }});
        return;
      }}
      await readSSEStream(resp, (evType, ev) => {{
        if (evType === "text_delta") {{
          fullText += String(ev.text || "");
          ui.renderMarkdown(bodyEl, fullText);
        }} else if (evType === "proposal_building") {{
          if (buildingCard) {{ buildingCard.remove(); buildingCard = null; }}
          if (ev.building) {{
            buildingCard = ui.renderProposalCard({{ state: "building", title: (ev.titles || [])[0] || "" }});
            proposalsEl.append(buildingCard);
          }}
        }} else if (evType === "proposals") {{
          if (buildingCard) {{ buildingCard.remove(); buildingCard = null; }}
          for (const prop of ev.items || []) {{
            const card = ui.renderProposalCard(prop, {{
              onApply: async (p) => {{
                const r = await fetch("/api/advisor/proposals/apply", {{
                  method: "POST",
                  credentials: "same-origin",
                  headers: {{ "Content-Type": "application/json" }},
                  body: JSON.stringify({{ proposal: p }}),
                }});
                const data = await r.json().catch(() => ({{}}));
                if (!r.ok) {{
                  ui.showToast(data.detail || "Apply failed", {{ tone: "danger" }});
                  throw new Error(data.detail || "Apply failed");
                }}
                if (data.proposal) Object.assign(p, data.proposal);
                ui.showToast(data.summary || "Applied", {{ tone: "ok" }});
                await loadItems();
              }},
              onUndo: async (p) => {{
                const r = await fetch("/api/advisor/proposals/undo", {{
                  method: "POST",
                  credentials: "same-origin",
                  headers: {{ "Content-Type": "application/json" }},
                  body: JSON.stringify({{ proposal: p }}),
                }});
                const data = await r.json().catch(() => ({{}}));
                if (!r.ok) {{
                  ui.showToast(data.detail || "Undo failed", {{ tone: "danger" }});
                  throw new Error(data.detail || "Undo failed");
                }}
                ui.showToast(data.summary || "Reverted", {{ tone: "ok" }});
                await loadItems();
              }},
            }});
            proposalsEl.append(card);
          }}
          for (const rawBad of ev.malformed || []) {{
            proposalsEl.append(ui.renderProposalCard({{ state: "malformed", malformedRaw: rawBad }}));
          }}
        }} else if (evType === "done") {{
          if (buildingCard) {{ buildingCard.remove(); buildingCard = null; }}
          const finalTxt = ev.clean_text ?? ev.content ?? fullText;
          if (finalTxt) ui.renderMarkdown(bodyEl, finalTxt);
        }} else if (evType === "error") {{
          if (buildingCard) {{ buildingCard.remove(); buildingCard = null; }}
          const errMsg = ev.message || ev.error || "Advisor request failed.";
          bodyEl.textContent = errMsg;
          ui.showToast(errMsg, {{ tone: "danger" }});
        }} else if (evType === "status" && ev.status === "cancelled" && !fullText) {{
          bodyEl.textContent = "Stopped.";
        }}
      }});
    }} catch {{
      bodyEl.textContent = "Connection error while streaming.";
      ui.showToast("Connection error while streaming.", {{ tone: "danger" }});
    }} finally {{
      advisorStreaming = false;
      $("advisor-send-btn").disabled = false;
      $("advisor-stop-btn").hidden = true;
    }}
  }});
"""
        if template == "advisor"
        else ""
    )

    return f"""const uiBase = document.querySelector('meta[name="toolbox-ui-base"]')?.content || "/_toolbox/ui";
const $ = (id) => document.getElementById(id);
{sse_helper}
async function boot() {{
  const ui = await import(`${{uiBase}}/ui.js`);
  let publicConfig = null;
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {{}});

  const showAuthGate = () => {{
    $("app-shell").hidden = true;
    $("auth-gate").hidden = false;
    ui.initGoogleSignIn({{
      slot: $("google-signin-slot"),
      clientId: publicConfig?.google_oauth_client_id || "",
      onCredential: async (credential) => {{
        $("auth-error").hidden = true;
        const r = await fetch("/api/auth/google", {{
          method: "POST", credentials: "same-origin",
          headers: {{ "Content-Type": "application/json" }}, body: JSON.stringify({{ credential }}),
        }});
        if (!r.ok) {{ $("auth-error").textContent = (await r.json().catch(() => ({{}}))).detail || "Sign-in failed."; $("auth-error").hidden = false; return; }}
        await enterApp(await r.json());
      }},
    }});
  }};

  const loadItems = async () => {{
    const r = await fetch("/api/items", {{ credentials: "same-origin", cache: "no-store" }});
    if (!r.ok) return;
    $("items-list").textContent = "";
    for (const item of (await r.json()).items || []) {{
      const li = document.createElement("li");
      const span = document.createElement("span");
      span.textContent = item.text;
      const del = document.createElement("button");
      del.type = "button";
      del.className = "btn-icon btn-icon-ghost btn-icon-danger";
      del.setAttribute("aria-label", `Delete ${{item.text}}`);
      del.append(ui.tbIcon("close"));
      del.addEventListener("click", () => {{
        li.remove();
        ui.showUndoToast("Entry removed", {{
          onUndo: () => loadItems(),
          onCommit: () => fetch(`/api/items/${{item.id}}`, {{ method: "DELETE", credentials: "same-origin", keepalive: true }}),
        }});
      }});
      li.append(span, del);
      $("items-list").append(li);
    }}
  }};

  const enterApp = async (payload) => {{
    $("suite-menu")?.setSuite?.(payload.suite, payload.user);
    $("auth-gate").hidden = true;
    $("app-shell").hidden = false;
    await loadItems();
  }};

{advisor_wire}  $("suite-menu")?.addEventListener("tb-logout", async () => {{
    await fetch("/api/auth/logout", {{ method: "POST", credentials: "same-origin" }}).catch(() => {{}});
    showAuthGate();
  }});
  $("note-form").addEventListener("submit", async (e) => {{
    e.preventDefault();
    const text = $("note-input").value.trim();
    if (!text) return;
    const r = await fetch("/api/items", {{ method: "POST", credentials: "same-origin", headers: {{ "Content-Type": "application/json" }}, body: JSON.stringify({{ text }}) }});
    if (r.ok) {{ $("note-input").value = ""; ui.showToast("Saved", {{ tone: "ok" }}); await loadItems(); }}
  }});

  const cfgResp = await fetch("/api/public-config", {{ cache: "no-store" }}).catch(() => null);
  if (cfgResp?.ok) {{ publicConfig = await cfgResp.json(); document.title = publicConfig.app_name; $("auth-title").textContent = publicConfig.app_name; }}
  const bootPayload = await ui.fetchBootstrap();
  if (bootPayload?.authenticated) await enterApp(bootPayload);
  else showAuthGate();
}}
boot();
"""


def _render_test_app_py(key: str, name: str, port: int, template: str) -> str:
    doc = _py_docstring(f"Starter contract and endpoint tests for {name}.")
    require_ai = template in {"advisor", "studio"}
    extra_stdlib_top = "from collections.abc import AsyncIterator\n" if require_ai else ""
    extra_stdlib_bot = "from typing import Any\n" if require_ai else ""
    crud = (
        '    r = client.post("/api/workspaces", json={"title": "Starter"})\n'
        '    assert r.status_code == 200 and len(client.get("/api/workspaces").json()["workspaces"]) == 1\n'
        if template == "studio"
        else '    r = client.post("/api/items", json={"text": "Hello Toolbox"})\n'
        '    assert r.status_code == 200 and len(client.get("/api/items").json()["items"]) == 1\n'
        '    assert client.delete(f"/api/items/{r.json()[\'item\'][\'id\']}").status_code == 200\n'
    )
    extra_tests = ""
    if template == "advisor":
        extra_tests = (
            '\n\ndef test_proposal_apply_and_10s_undo(tmp_path: Path) -> None:\n'
            '    client = TestClient(create_app(settings=_make_settings(tmp_path, dev_bypass_email="admin@example.com")))\n'
            '    res = client.post("/api/advisor/proposals/apply", json={"proposal": {"title": "Save", "action": "add_item", "payload": {"text": "AI"}}}).json()\n'
            '    assert res["ok"] is True and res["undoable"] is True and len(client.get("/api/items").json()["items"]) == 1\n'
            '    assert client.post("/api/advisor/proposals/undo", json={"proposal": res["proposal"]}).json()["ok"] is True\n'
            '    assert client.get("/api/items").json()["items"] == []\n'
            '\n\ndef test_advisor_stream_and_cancel(tmp_path: Path) -> None:\n'
            '    app = create_app(settings=_make_settings(tmp_path, dev_bypass_email="admin@example.com"))\n'
            '    seen: dict[str, Any] = {}\n'
            '\n'
            '    async def _fake_stream_turn(**kwargs: Any) -> AsyncIterator[dict[str, Any]]:\n'
            '        seen.update(kwargs)\n'
            '        yield {"type": "text_delta", "text": "Hello"}\n'
            '        yield {"type": "done", "clean_text": "Hello", "proposals": []}\n'
            '\n'
            '    app.state.runner.stream_turn = _fake_stream_turn\n'
            '    client = TestClient(app)\n'
            '    resp = client.post("/api/advisor/stream", json={"message": "Plan my day"})\n'
            '    assert resp.status_code == 200\n'
            '    assert "event: text_delta" in resp.text and "event: done" in resp.text\n'
            '    assert seen["user_id"] == "admin@example.com" and seen["user_role"] == "admin"\n'
            '    assert seen["workspace_dir"] is not None\n'
            '    assert "user_email" not in seen\n'
            '    assert client.post("/api/advisor/cancel").json() == {"ok": True, "cancelled": False}\n'
        )
    elif template == "studio":
        extra_tests = (
            '\n\ndef test_studio_stream_cancel_and_cross_user_ownership(tmp_path: Path) -> None:\n'
            '    shared_admins = frozenset({"admin@example.com", "other@example.com"})\n'
            '    app_owner = create_app(settings=_make_settings(tmp_path, admin_emails=shared_admins, dev_bypass_email="admin@example.com"))\n'
            '    seen: dict[str, Any] = {}\n'
            '\n'
            '    async def _fake_stream_turn(**kwargs: Any) -> AsyncIterator[dict[str, Any]]:\n'
            '        seen.update(kwargs)\n'
            '        yield {"type": "text_delta", "text": "Studio reply"}\n'
            '        yield {"type": "done", "clean_text": "Studio reply", "proposals": []}\n'
            '\n'
            '    app_owner.state.runner.stream_turn = _fake_stream_turn\n'
            '    owner_client = TestClient(app_owner)\n'
            '    ws_id = owner_client.post("/api/workspaces", json={"title": "Private WS"}).json()["workspace"]["id"]\n'
            '    turn_resp = owner_client.post(f"/api/workspaces/{ws_id}/turns", json={"message": "Build tool"})\n'
            '    assert turn_resp.status_code == 200\n'
            '    assert "event: text_delta" in turn_resp.text and "event: done" in turn_resp.text\n'
            '    assert seen["user_id"] == "admin@example.com" and seen["user_role"] == "admin"\n'
            '    assert seen["workspace_dir"] is not None\n'
            '    assert "user_email" not in seen\n'
            '    assert owner_client.post(f"/api/workspaces/{ws_id}/cancel").json() == {"ok": True, "cancelled": False}\n'
            '\n'
            '    other_app = create_app(settings=_make_settings(tmp_path, admin_emails=shared_admins, dev_bypass_email="other@example.com"))\n'
            '    other_client = TestClient(other_app)\n'
            '    assert other_client.post(f"/api/workspaces/{ws_id}/turns", json={"message": "Hijack"}).status_code == 404\n'
            '    assert other_client.post(f"/api/workspaces/{ws_id}/cancel").status_code == 404\n'
        )
    return f'''{doc}

from __future__ import annotations

{extra_stdlib_top}from pathlib import Path
{extra_stdlib_bot}
from fastapi.testclient import TestClient
from toolbox_core.testing import assert_toolbox_app_contract, assert_ux_and_autofill_hygiene

from app.config import Settings
from app.main import create_app

APP_DIR = Path(__file__).resolve().parents[1]


def _make_settings(tmp_path: Path, **overrides) -> Settings:
    cfg = {{
        "app_key": {key!r}, "app_name": {name!r}, "tagline": "Test workspace",
        "origin": "http://127.0.0.1:{port}", "port": {port}, "app_secret_key": "a" * 64,
        "google_oauth_client_id": "test-client.apps.googleusercontent.com",
        "admin_emails": frozenset({{"admin@example.com"}}), "member_emails": frozenset(),
        "allowlist_file": None, "wake_origin": "", "base_domain": "", "dev_bypass_email": "",
        "data_dir": tmp_path / "data", "db_path": tmp_path / "data" / "{key}.db",
        "activity_file": tmp_path / "data" / ".last-active",
    }}
    cfg.update(overrides)
    return Settings(**cfg)


def test_toolbox_app_contract() -> None:
    assert_ux_and_autofill_hygiene(APP_DIR)
    assert_toolbox_app_contract(
        APP_DIR, app_key={key!r}, strict_ui_chassis=True,
        require_advisor={require_ai!r}, require_pwa=True, require_feedback={require_ai!r}, allow_manual_v=False,
    )


def test_healthz_chassis_and_auth_boundary(tmp_path: Path) -> None:
    client = TestClient(create_app(settings=_make_settings(tmp_path)))
    assert client.get("/healthz").json() == {{"ok": True, "app": {key!r}}}
    assert client.get("/api/public-config").json()["app_key"] == {key!r}
    assert client.get("/api/bootstrap").status_code == 401 and client.get("/api/me").status_code == 401
    assert "/_toolbox/ui/v/" in client.get("/").text
    assert client.get("/_toolbox/ui/manifest.json").status_code == 200
    assert client.get("/sw.js").status_code == 200 and client.get("/manifest.json").status_code == 200


def test_dev_bypass_bootstrap_and_crud(tmp_path: Path) -> None:
    client = TestClient(create_app(settings=_make_settings(tmp_path, dev_bypass_email="admin@example.com")))
    boot = client.get("/api/bootstrap").json()
    assert boot["authenticated"] is True and boot["user"]["email"] == "admin@example.com" and "suite_apps" in boot["suite"]
{crud}{extra_tests}'''


_APPS_LOCAL_GITIGNORE = """# Local private Toolbox apps (safe to `git init` this folder as a private repo)
.venv/
__pycache__/
*.pyc
.pytest_cache/
.ruff_cache/
*.egg-info/
.env
.env.*
!.env.example
.setup/
data/
ops/generated/
*/.venv/
*/.env
*/.env.*
!*/.env.example
*/.setup/
*/data/
*/ops/generated/
*/.pytest_cache/
*/.ruff_cache/
*/*.egg-info/
.DS_Store
"""


def _ensure_apps_local_gitignore(root: Path) -> None:
    """Create a secret-safe `.gitignore` inside `apps-local/` if absent (for optional private Git repos)."""
    apps_local_dir = root / "apps-local"
    apps_local_dir.mkdir(parents=True, exist_ok=True)
    gi_path = apps_local_dir / ".gitignore"
    if not gi_path.exists():
        gi_path.write_text(_APPS_LOCAL_GITIGNORE, encoding="utf-8")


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
    template: str = "advisor",
    tracked: bool = False,
) -> dict[str, Any]:
    """Scaffold a new toolbox_core-backed app under `apps-local/<key>/` (or `apps/<key>/` if `tracked=True`) and register in `catalog.local.json`."""
    root = root_dir.resolve()
    norm_key = key.strip().lower()
    if not APP_KEY_RE.match(norm_key) or norm_key in _RESERVED_APP_KEYS:
        raise ValueError(
            f"Invalid or reserved app key {key!r}. Use 1-32 lowercase letters, digits, or hyphens."
        )
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("App display name (--name) is required.")

    norm_template = (template or "advisor").strip().lower()
    if norm_template not in VALID_TEMPLATES:
        raise ValueError(f"Unsupported template {template!r}. Choose one of: {', '.join(VALID_TEMPLATES)}.")

    cat = load_catalog(root)
    if norm_key in cat.apps:
        raise ValueError(f"App key {norm_key!r} already exists in the catalog.")

    base_folder = "apps" if tracked else "apps-local"
    rel_app_path = f"{base_folder}/{norm_key}"
    app_dir = root / base_folder / norm_key
    if app_dir.exists():
        raise ValueError(f"App directory already exists: {app_dir}")
    if not tracked:
        _ensure_apps_local_gitignore(root)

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
        used_lights, used_darks, accent_light=accent_light, accent_dark=accent_dark, accent_name=accent_name
    )

    env_prefix = re.sub(r"[^A-Z0-9]+", "_", norm_key.upper()).strip("_") or "APP"
    if env_prefix in used_prefixes:
        env_prefix = f"{env_prefix}_APP"
    clean_tagline = (tagline or f"Private {clean_name} workspace").strip()
    clean_category = (category or "personal").strip().lower()
    include_ai = norm_template in {"advisor", "studio"}

    html_src = (
        _render_index_html_minimal(clean_name, clean_tagline)
        if norm_template == "minimal"
        else (_render_index_html_studio(clean_name, clean_tagline) if norm_template == "studio" else _render_index_html_advisor(clean_name, clean_tagline))
    )

    files_to_write: dict[Path, str] = {
        app_dir / "pyproject.toml": _render_pyproject(norm_key, clean_name),
        app_dir / ".env.example": _render_env_example(norm_key, env_prefix, chosen_port, include_ai=include_ai),
        app_dir / "app" / "__init__.py": f"{_py_docstring(f'{clean_name} package.')}\n",
        app_dir / "app" / "config.py": _render_config_py(
            norm_key, clean_name, clean_tagline, env_prefix, chosen_port, include_ai=include_ai
        ),
        app_dir / "app" / "main.py": _render_main_py(norm_key, clean_name, norm_template),
        app_dir / "app" / "run_server.py": _render_run_server_py(clean_name),
        app_dir / "app" / "static" / "index.html": html_src,
        app_dir / "app" / "static" / "styles.css": _render_styles_css(chosen_light, chosen_dark, dark_fg, norm_template),
        app_dir / "app" / "static" / "app.js": _render_app_js(norm_key, norm_template),
        app_dir / "app" / "static" / "manifest.json": _render_manifest_json(clean_name, clean_tagline),
        app_dir / "tests" / "test_app.py": _render_test_app_py(norm_key, clean_name, chosen_port, norm_template),
    }
    if norm_template == "advisor":
        files_to_write[app_dir / "app" / "prompts.py"] = _render_prompts_py(norm_key, clean_name)

    created_files: list[str] = []
    for path, content in files_to_write.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        created_files.append(str(path.relative_to(root)))

    catalog_entry: dict[str, Any] = {
        "name": clean_name,
        "tagline": clean_tagline,
        "category": clean_category,
        "path": rel_app_path,
        "group": "studio" if norm_template == "studio" else "advisor",
        "accent": {"name": chosen_accent_name, "light": chosen_light, "dark": chosen_dark},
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
        "secrets_needed": ["GEMINI_API_KEY", "GOOGLE_OAUTH_CLIENT_ID"] if include_ai else ["GOOGLE_OAUTH_CLIENT_ID"],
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
        local_doc = json.loads(local_catalog_path.read_text(encoding="utf-8")) if local_catalog_path.is_file() else {}
        if not isinstance(local_doc, dict):
            local_doc = {}
        apps_map = local_doc.setdefault("apps", {})
        if not isinstance(apps_map, dict):
            raise TypeError("catalog.local.json 'apps' must be a JSON object.")
        apps_map[norm_key] = catalog_entry
        local_catalog_path.write_text(json.dumps(local_doc, indent=2) + "\n", encoding="utf-8")
        load_catalog(root)
        registered = True

    return {
        "ok": True,
        "status": "ok",
        "key": norm_key,
        "name": clean_name,
        "template": norm_template,
        "tracked": tracked,
        "path": rel_app_path,
        "port": chosen_port,
        "accent": {"name": chosen_accent_name, "light": chosen_light, "dark": chosen_dark},
        "registered_in": str(local_catalog_path) if registered else "",
        "files_created": created_files,
        "next_steps": [
            f"Run `./setup.sh test --app {norm_key} --json` to verify the 13-point contract and starter endpoints.",
            "Run `./setup.sh ui-lab` to inspect shared UI primitives across Light/Dark and all jewel accents.",
        ],
    }
