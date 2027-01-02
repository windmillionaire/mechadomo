"""Scaffold thin, battery-powered Mechadomo apps (`advisor` | `studio` | `minimal`)."""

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

# Fresh Editorial Jewel palette — 100% unused by all 14 built-in catalog.json apps;
# every pair verified >= 6.5:1 WCAG AA/AAA on #ffffff, #f8f7f4, #1b1e23, and dark_fg.
_JEWEL_PALETTE: tuple[tuple[str, str, str, str], ...] = (
    ("Slate Teal", "#2b5b6c", "#84c5db", "#0a1e26"),
    ("Burgundy Fig", "#7d2948", "#eb92b2", "#290915"),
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
    desc_literal = json.dumps(f"{name} — Mechadomo app", ensure_ascii=False)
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
    del include_ai  # BaseToolboxSettings already carries gemini_api_key + sandbox/auth_mode fields.
    doc = _py_docstring(f"Configuration loader for {name} (backed by toolbox_core.BaseToolboxSettings).")
    return f'''{doc}

from __future__ import annotations

from pathlib import Path

from toolbox_core.config import BaseToolboxSettings, load_base_settings_kwargs

APP_KEY, APP_NAME, APP_TAGLINE, ENV_PREFIX = {key!r}, {name!r}, {tagline!r}, {env_prefix!r}

Settings = BaseToolboxSettings


def load_settings(app_dir: Path | None = None) -> Settings:
    base = (app_dir or Path(__file__).resolve().parents[1]).resolve()
    return Settings(
        **load_base_settings_kwargs(
            APP_KEY,
            APP_NAME,
            APP_TAGLINE,
            ENV_PREFIX,
            {port},
            app_dir=base,
            default_admin_auth_mode="api_key",
        )
    )
'''


def _render_db_py(key: str, name: str, template: str) -> str:
    del key
    is_advisor = template == "advisor"
    is_studio = template == "studio"
    doc = _py_docstring(f"SQLite persistence layer for {name} (backed by toolbox_core.sqlite.SQLiteDatabase).")

    if is_studio:
        return f'''{doc}

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from toolbox_core.sqlite import Migration, SQLiteDatabase, run_migrations

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS workspaces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_email TEXT NOT NULL,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_workspaces_user_id
ON workspaces (user_email, id DESC);
"""

MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "initial_baseline", lambda _conn: None),
)


class AppDB(SQLiteDatabase):
    """Thread-safe WAL SQLite store for Studio workspaces."""

    def __init__(self, db_path: Path | str) -> None:
        super().__init__(db_path)
        run_migrations(self, MIGRATIONS, baseline_sql=SCHEMA_SQL)

    def list_workspaces(self, user_email: str, *, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, title, created_at FROM workspaces "
                "WHERE user_email = ? ORDER BY id DESC LIMIT ?",
                (user_email, max(1, int(limit))),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_workspace(self, workspace_id: int, user_email: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, title, created_at FROM workspaces WHERE id = ? AND user_email = ?",
                (workspace_id, user_email),
            ).fetchone()
        return dict(row) if row is not None else None

    def create_workspace(self, user_email: str, title: str) -> dict[str, Any]:
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO workspaces (user_email, title, created_at) VALUES (?, ?, ?)",
                (user_email, title, now),
            )
            rec_id = int(cur.lastrowid or 0)
        return {{"id": rec_id, "title": title, "created_at": now}}

    def delete_workspace(self, workspace_id: int, user_email: str) -> bool:
        with self.transaction() as conn:
            cur = conn.execute(
                "DELETE FROM workspaces WHERE id = ? AND user_email = ?",
                (workspace_id, user_email),
            )
        return cur.rowcount > 0
'''

    advisor_imports = (
        "from toolbox_core.advisor_store import (\n"
        "    AdvisorStoreConfig,\n"
        "    AdvisorStoreMixin,\n"
        "    build_advisor_schema_sql,\n"
        ")\n"
        if is_advisor
        else ""
    )
    advisor_schema_block = (
        'ADVISOR_CONFIG = AdvisorStoreConfig(\n'
        '    owner_col="user_email",\n'
        '    threads_table="advisor_threads",\n'
        '    messages_table="advisor_messages",\n'
        '    proposals_mode="table",\n'
        '    proposals_table="advisor_proposals",\n'
        '    usage_table="ai_usage",\n'
        '    default_thread_title="AI Advisor",\n'
        ')\n\n'
        'SCHEMA_SQL = (\n'
        '    """\n'
        'CREATE TABLE IF NOT EXISTS items (\n'
        '    id INTEGER PRIMARY KEY AUTOINCREMENT,\n'
        '    user_email TEXT NOT NULL,\n'
        '    text TEXT NOT NULL,\n'
        '    created_at TEXT NOT NULL\n'
        ');\n'
        'CREATE INDEX IF NOT EXISTS idx_items_user_id\n'
        'ON items (user_email, id DESC);\n'
        '"""\n'
        '    + "\\n"\n'
        '    + build_advisor_schema_sql(ADVISOR_CONFIG)\n'
        ')\n'
        if is_advisor
        else 'SCHEMA_SQL = """\n'
        'CREATE TABLE IF NOT EXISTS items (\n'
        '    id INTEGER PRIMARY KEY AUTOINCREMENT,\n'
        '    user_email TEXT NOT NULL,\n'
        '    text TEXT NOT NULL,\n'
        '    created_at TEXT NOT NULL\n'
        ');\n'
        'CREATE INDEX IF NOT EXISTS idx_items_user_id\n'
        'ON items (user_email, id DESC);\n'
        '"""\n'
    )
    base_cls = "AdvisorStoreMixin, SQLiteDatabase" if is_advisor else "SQLiteDatabase"
    advisor_cfg_attr = "\n    ADVISOR_STORE_CONFIG = ADVISOR_CONFIG\n" if is_advisor else ""

    return f'''{doc}

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

{advisor_imports}from toolbox_core.sqlite import Migration, SQLiteDatabase, run_migrations

{advisor_schema_block}
MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "initial_baseline", lambda _conn: None),
)


class AppDB({base_cls}):
    """Thread-safe WAL SQLite store backed by toolbox_core.sqlite.SQLiteDatabase."""
{advisor_cfg_attr}
    def __init__(self, db_path: Path | str) -> None:
        super().__init__(db_path)
        run_migrations(self, MIGRATIONS, baseline_sql=SCHEMA_SQL)

    def list_items(self, user_email: str, *, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, text, created_at FROM items "
                "WHERE user_email = ? ORDER BY id DESC LIMIT ?",
                (user_email, max(1, int(limit))),
            ).fetchall()
        return [dict(r) for r in rows]

    def create_item(self, user_email: str, text: str) -> dict[str, Any]:
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO items (user_email, text, created_at) VALUES (?, ?, ?)",
                (user_email, text, now),
            )
            rec_id = int(cur.lastrowid or 0)
        return {{"id": rec_id, "text": text, "created_at": now}}

    def delete_item(self, item_id: int, user_email: str) -> bool:
        with self.transaction() as conn:
            cur = conn.execute(
                "DELETE FROM items WHERE id = ? AND user_email = ?",
                (item_id, user_email),
            )
        return cur.rowcount > 0
'''


def _render_prompts_py(key: str, name: str) -> str:
    doc = _py_docstring(f"Canonical ProposalRegistry and prompt builder for {name}.")
    advisor_intro = f"You are the {name} AI Advisor. Help the user manage their entries clearly and propose structured changes when helpful."
    return f'''{doc}

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from toolbox_core.proposals import ProposalRegistry

from app.db import AppDB

FENCE_TAG = "{key}-proposal"


class AddItemPayload(BaseModel):
    text: str = Field(min_length=1, max_length=500, description="Entry text to save.")


def build_proposal_registry(db: AppDB) -> ProposalRegistry:
    registry = ProposalRegistry(app_key={key!r}, fence_tag=FENCE_TAG)

    @registry.action("add_item", schema=AddItemPayload, description="Save a new entry.", refresh_hints=("items",))
    def apply_add_item(payload: AddItemPayload, ctx: dict[str, Any]) -> dict[str, Any]:
        rec = db.create_item(ctx["user_email"], payload.text.strip()[:500])
        item_id = int(rec["id"])
        return {{"summary": f"Saved #{{item_id}}", "result": {{"id": item_id}}, "undo_payload": {{"item_id": item_id}}}}

    @registry.register_undo("add_item")
    def undo_add_item(undo_payload: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
        item_id = int(undo_payload.get("item_id") or 0)
        db.delete_item(item_id, ctx["user_email"])
        return {{"summary": f"Reverted #{{item_id}}"}}

    return registry


def build_system_prompt() -> str:
    return {advisor_intro!r}
'''


def _render_routes_deps_py(name: str) -> str:
    doc = _py_docstring(f"Shared FastAPI route dependencies for {name}.")
    return f'''{doc}

from __future__ import annotations

from typing import Any

from fastapi import Request, Response


def get_current_user(request: Request, response: Response) -> dict[str, Any]:
    return request.app.state.current_user(request, response)
'''


def _render_domain_router_py(name: str, template: str) -> str:
    is_studio = template == "studio"
    if is_studio:
        doc = _py_docstring(f"Workspaces and Studio streaming routes for {name}.")
        return f'''{doc}

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from toolbox_core.agent_runner import format_sse_event

from app.db import AppDB
from app.routes.deps import get_current_user

router = APIRouter(prefix="/api/workspaces")


class CreateWorkspacePayload(BaseModel):
    title: str


class StudioTurnPayload(BaseModel):
    message: str
    model: str = "gemini-helium-medium"


def _require_workspace(db: AppDB, workspace_id: int, user_email: str) -> dict[str, Any]:
    row = db.get_workspace(workspace_id, user_email)
    if row is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    return row


@router.get("")
def list_workspaces(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db: AppDB = request.app.state.db
    return {{"workspaces": db.list_workspaces(user["email"])}}


@router.post("")
def create_workspace(
    body: CreateWorkspacePayload,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    val = body.title.strip()[:500]
    if not val:
        raise HTTPException(status_code=400, detail="Value is required.")
    db: AppDB = request.app.state.db
    return {{"workspace": db.create_workspace(user["email"], val)}}


@router.delete("/{{workspace_id}}")
def delete_workspace(
    workspace_id: int,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    db: AppDB = request.app.state.db
    db.delete_workspace(workspace_id, user["email"])
    return {{"ok": True}}


@router.post("/{{workspace_id}}/turns")
async def stream_turn(
    workspace_id: int,
    body: StudioTurnPayload,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    db: AppDB = request.app.state.db
    await asyncio.to_thread(_require_workspace, db, workspace_id, user["email"])
    cfg = request.app.state.settings
    runner = request.app.state.runner
    ws_dir = cfg.data_dir / "workspaces" / str(workspace_id)
    await asyncio.to_thread(ws_dir.mkdir, parents=True, exist_ok=True)

    async def _events() -> AsyncIterator[str]:
        async for ev in runner.stream_turn(
            prompt=body.message.strip(),
            workspace_dir=ws_dir,
            scope_id=f"{{user['email']}}:ws:{{workspace_id}}",
            user_id=user["email"],
            user_role=user["role"],
            model=body.model,
        ):
            yield format_sse_event(ev)

    return StreamingResponse(
        _events(),
        media_type="text/event-stream",
        headers={{"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}},
    )


@router.post("/{{workspace_id}}/cancel")
async def cancel_turn(
    workspace_id: int,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    db: AppDB = request.app.state.db
    await asyncio.to_thread(_require_workspace, db, workspace_id, user["email"])
    runner = request.app.state.runner
    return {{"ok": True, "cancelled": await runner.cancel(f"{{user['email']}}:ws:{{workspace_id}}")}}
'''

    doc = _py_docstring(f"Items CRUD router for {name}.")
    return f'''{doc}

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.db import AppDB
from app.routes.deps import get_current_user

router = APIRouter(prefix="/api/items")


class CreateItemPayload(BaseModel):
    text: str


@router.get("")
def list_items(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db: AppDB = request.app.state.db
    return {{"items": db.list_items(user["email"])}}


@router.post("")
def create_item(
    body: CreateItemPayload,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    val = body.text.strip()[:500]
    if not val:
        raise HTTPException(status_code=400, detail="Value is required.")
    db: AppDB = request.app.state.db
    return {{"item": db.create_item(user["email"], val)}}


@router.delete("/{{record_id}}")
def delete_item(
    record_id: int,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    db: AppDB = request.app.state.db
    db.delete_item(record_id, user["email"])
    return {{"ok": True}}
'''


def _render_main_py(key: str, name: str, template: str) -> str:
    del key
    doc = _py_docstring(f"FastAPI entrypoint for {name} ({template} template powered by toolbox_core).")
    is_advisor = template == "advisor"
    is_studio = template == "studio"
    include_advisor_css = is_advisor or is_studio

    router_mod = "workspaces" if is_studio else "items"
    caps_expr = (
        '{"advisor": True, "autofill": True, "proposals_undo": True, "pwa": True}'
        if is_advisor
        else ('{"studio": True, "pwa": True}' if is_studio else '{"advisor": False, "pwa": True}')
    )

    extra_core_imports = ""
    if is_advisor:
        extra_core_imports = (
            "from toolbox_core.agent_runner import ToolboxAgentRunner\n"
            "from toolbox_core.app_routes import (\n"
            "    make_current_user_dependency,\n"
            "    register_advisor_routes,\n"
            "    register_auth_routes,\n"
            "    register_settings_routes,\n"
            "    register_shell_routes,\n"
            ")\n"
            "from toolbox_core.auth import TokenSigner, install_origin_csrf_middleware\n"
            "from toolbox_core.gemini_extract import register_extract_endpoint\n"
        )
    elif is_studio:
        extra_core_imports = (
            "from toolbox_core.agent_runner import ToolboxAgentRunner\n"
            "from toolbox_core.app_routes import (\n"
            "    make_current_user_dependency,\n"
            "    register_auth_routes,\n"
            "    register_settings_routes,\n"
            "    register_shell_routes,\n"
            ")\n"
            "from toolbox_core.auth import TokenSigner, install_origin_csrf_middleware\n"
        )
    else:
        extra_core_imports = (
            "from toolbox_core.app_routes import (\n"
            "    make_current_user_dependency,\n"
            "    register_auth_routes,\n"
            "    register_settings_routes,\n"
            "    register_shell_routes,\n"
            ")\n"
            "from toolbox_core.auth import TokenSigner, install_origin_csrf_middleware\n"
        )

    prompts_import = (
        "from app.prompts import build_proposal_registry, build_system_prompt\n"
        if is_advisor
        else ""
    )
    typing_import = "from collections.abc import Callable, Mapping\nfrom pathlib import Path\nfrom typing import Any\n" if is_advisor else "from collections.abc import Callable\nfrom pathlib import Path\n"
    extract_schema = (
        '\nEXTRACT_SCHEMA: dict[str, Any] = {\n'
        '    "type": "OBJECT",\n'
        '    "properties": {"text": {"type": "STRING"}},\n'
        '    "required": ["text"],\n'
        '}\n'
        if is_advisor
        else ""
    )

    ai_wiring = ""
    if is_advisor:
        ai_wiring = (
            "    registry = build_proposal_registry(db)\n"
            "    runner = ToolboxAgentRunner(\n"
            "        app_key=cfg.app_key,\n"
            "        settings=cfg,\n"
            "        proposal_registry=registry,\n"
            "        enable_feedback=True,\n"
            "        inject_proposal_instructions=True,\n"
            "    )\n"
            "    app.state.proposal_registry = registry\n"
            "    app.state.runner = runner\n\n"
            "    def _record_advisor_usage(\n"
            "        user: dict[str, Any],\n"
            "        model: str,\n"
            "        usage: Mapping[str, Any],\n"
            '        auth_mode: str = "api_key",\n'
            "    ) -> None:\n"
            "        db.record_ai_usage(\n"
            '            user["email"],\n'
            '            workflow="advisor",\n'
            "            model=model,\n"
            "            usage=usage,\n"
            "            auth_mode=auth_mode,\n"
            "        )\n\n"
            "    def _record_extract_usage(\n"
            "        user: dict[str, Any],\n"
            "        model: str,\n"
            "        usage: Mapping[str, Any],\n"
            "    ) -> None:\n"
            "        db.record_ai_usage(\n"
            '            user["email"],\n'
            '            workflow="extract",\n'
            "            model=model,\n"
            "            usage=usage,\n"
            '            auth_mode="api_key",\n'
            "        )\n\n"
            "    register_advisor_routes(\n"
            "        app,\n"
            "        settings=cfg,\n"
            "        get_current_user=current_user,\n"
            "        runner=runner,\n"
            "        proposal_registry=registry,\n"
            "        store=db,\n"
            "        system_prompt_builder=build_system_prompt,\n"
            "        get_monthly_usage=db.get_monthly_usage,\n"
            "        record_usage=_record_advisor_usage,\n"
            "    )\n"
            "    register_extract_endpoint(\n"
            '        app,\n'
            '        "/api/items/extract",\n'
            "        schema=EXTRACT_SCHEMA,\n"
            '        system_prompt="Extract one concise entry summary.",\n'
            "        get_current_user=current_user,\n"
            "        record_usage=_record_extract_usage,\n"
            "        api_key=cfg.gemini_api_key,\n"
            "    )\n"
        )
    elif is_studio:
        ai_wiring = (
            "    runner = ToolboxAgentRunner(app_key=cfg.app_key, settings=cfg, enable_feedback=True)\n"
            "    app.state.runner = runner\n"
        )

    return f'''{doc}

from __future__ import annotations

{typing_import}
from fastapi import FastAPI
{extra_core_imports}
from app.config import Settings, load_settings
from app.db import AppDB
{prompts_import}from app.routes.{router_mod} import router as domain_router

STATIC_DIR = Path(__file__).resolve().parent / "static"
{extract_schema}

def create_app(
    *,
    settings: Settings | None = None,
    google_verifier: Callable[[str, str], dict[str, str]] | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    cfg.validate_runtime()
    db = AppDB(cfg.db_path)

    signer = TokenSigner(cfg.app_secret_key, cookie_name=f"{{cfg.app_key}}_session", salt=f"{{cfg.app_key}}-v1")
    current_user = make_current_user_dependency(cfg, signer)

    app = FastAPI(title=cfg.app_name, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = cfg
    app.state.db = db
    app.state.current_user = current_user

    install_origin_csrf_middleware(app, get_allowed_origins=[cfg.origin], exempt_prefixes=("/healthz",))
    register_shell_routes(
        app,
        settings=cfg,
        static_dir=STATIC_DIR,
        include_advisor={include_advisor_css!r},
        extra_precache=["/", "/manifest.json", "/static/icon.svg"],
    )
    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=current_user,
        google_verifier=google_verifier,
        capabilities={caps_expr},
    )
    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=current_user,
    )
{ai_wiring}    app.include_router(domain_router)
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


def _render_icon_svg(accent_light: str, accent_dark: str) -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" fill="none">\n'
        f'  <rect width="64" height="64" rx="16" fill="{accent_light}"/>\n'
        '  <rect x="14" y="16" width="36" height="32" rx="6" fill="#ffffff" fill-opacity="0.95"/>\n'
        f'  <rect x="20" y="23" width="24" height="4.5" rx="2.25" fill="{accent_light}"/>\n'
        f'  <rect x="20" y="31.5" width="16" height="4.5" rx="2.25" fill="{accent_dark}"/>\n'
        f'  <circle cx="42" cy="34" r="3.2" fill="{accent_light}"/>\n'
        "</svg>\n"
    )


def _render_manifest_json(name: str, tagline: str, accent_light: str) -> str:
    return json.dumps(
        {
            "name": name,
            "short_name": name[:16],
            "description": tagline or f"Private {name} workspace",
            "start_url": "/",
            "scope": "/",
            "display": "standalone",
            "background_color": "#f8f7f4",
            "theme_color": accent_light,
            "icons": [
                {
                    "src": "/static/icon.svg",
                    "sizes": "any",
                    "type": "image/svg+xml",
                    "purpose": "any maskable",
                }
            ],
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
  <link rel="icon" type="image/svg+xml" href="/static/icon.svg">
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
  <tb-settings-modal id="settings-modal"></tb-settings-modal>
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
  <link rel="icon" type="image/svg+xml" href="/static/icon.svg">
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
        <div id="advisor-activity" class="chat-live-activity" hidden></div>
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
  <dialog id="item-modal" class="tb-dialog" closedby="any" aria-labelledby="item-modal-title">
    <form id="item-modal-form" class="tb-dialog-shell" autocomplete="off">
      <div class="tb-dialog-head">
        <h2 id="item-modal-title" class="tb-dialog-title">Add Entry</h2>
        <button type="button" class="btn-icon" aria-label="Close dialog" command="close" commandfor="item-modal">
          <tb-icon name="close"></tb-icon>
        </button>
      </div>
      <div class="tb-dialog-body">
        <div class="tb-segmented" role="group" aria-label="Entry mode">
          <button type="button" data-autofill-mode="autofill" data-ai aria-pressed="true">
            <tb-icon name="robot"></tb-icon><span>Autofill</span>
          </button>
          <button type="button" data-autofill-mode="manual" aria-pressed="false">
            <span>Manual</span>
          </button>
        </div>
        <p class="autofill-status" data-autofill-status="true" role="status" hidden></p>
        <div class="tb-modal-pane" data-pane="autofill">
          <label class="tb-field">
            <span>Paste text, URL, or screenshot</span>
            <textarea class="tb-textarea" rows="3" placeholder="Receipt, confirmation, or link…" data-autofill-text="true"
                      autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other"></textarea>
          </label>
          <div class="autofill-dropzone">
            <span>Drop an image or PDF</span>
            <button type="button" class="btn btn-secondary btn-sm" data-autofill-pick="true">
              <tb-icon name="upload" size="sm"></tb-icon><span>Choose File</span>
            </button>
            <input type="file" hidden data-autofill-file="true"
                   accept="image/png,image/jpeg,image/webp,image/gif,image/heic,image/heif,application/pdf,.png,.jpg,.jpeg,.webp,.gif,.heic,.heif,.pdf">
          </div>
          <div data-autofill-chip-slot="true" hidden></div>
        </div>
        <div class="tb-modal-pane" data-pane="manual" hidden>
          <label class="tb-field">
            <span>Entry text</span>
            <input id="modal-item-text" name="text" type="text" class="tb-input" maxlength="500" required
                   autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other">
          </label>
        </div>
      </div>
      <div class="tb-dialog-foot">
        <button type="button" class="btn btn-ghost" command="close" commandfor="item-modal"><span>Cancel</span></button>
        <button type="button" class="btn btn-primary btn-loadable" data-pane-action="autofill" data-autofill-submit="true">
          <span class="btn-content"><tb-icon name="robot"></tb-icon><span>Extract &amp; Fill</span></span>
          <progress class="tb-spinner tb-spinner-sm" aria-label="Extracting"></progress>
        </button>
        <button type="submit" class="btn btn-primary" data-pane-action="manual" hidden><span>Save Entry</span></button>
      </div>
    </form>
  </dialog>
  <tb-settings-modal id="settings-modal"></tb-settings-modal>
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
  <link rel="icon" type="image/svg+xml" href="/static/icon.svg">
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
  <tb-settings-modal id="settings-modal"></tb-settings-modal>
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


def _render_dom_js() -> str:
    return """import { getTimezoneHeaders } from "toolbox-ui";

/** @param {string} id @returns {any} */
export const $ = (id) => document.getElementById(id);

/**
 * @param {string} url
 * @param {Record<string, any>} [options]
 * @returns {Promise<any>}
 */
export async function apiJson(url, options = {}) {
  /** @type {RequestInit} */
  const opts = { credentials: "same-origin", cache: "no-store", ...options };
  opts.headers = { ...getTimezoneHeaders(), ...opts.headers };
  if (opts.body && typeof opts.body === "object" && !(opts.body instanceof FormData)) {
    opts.headers = { "Content-Type": "application/json", ...opts.headers };
    opts.body = JSON.stringify(opts.body);
  }
  const resp = await fetch(url, opts);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(data.detail || `Request failed (${resp.status})`);
  return data;
}
"""


def _render_items_js(*, include_autofill: bool) -> str:
    tb_imports = "attachAutofillPane, showToast, showUndoToast, tbIcon" if include_autofill else "showToast, showUndoToast, tbIcon"
    autofill_block = (
        """  const itemModalCtrl = attachAutofillPane($("item-modal"), {
    endpoint: "/api/items/extract",
    onExtracted: (data) => {
      const fields = data?.fields || data;
      const inp = /** @type {HTMLInputElement | null} */ ($("modal-item-text"));
      if (inp && fields?.text) {
        inp.value = String(fields.text);
        return [inp];
      }
      return [];
    },
  });
  $("add-item-btn")?.addEventListener("click", () => {
    itemModalCtrl.reset();
    itemModalCtrl.open({ mode: "autofill" });
  });
  $("item-modal-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const inp = /** @type {HTMLInputElement | null} */ ($("modal-item-text"));
    if (!inp?.value.trim()) return;
    await apiJson("/api/items", { method: "POST", body: { text: inp.value.trim() } });
    inp.value = "";
    itemModalCtrl.close();
    showToast("Saved", { tone: "ok" });
    await loadItems();
  });
"""
        if include_autofill
        else ""
    )
    return f"""import {{ {tb_imports} }} from "toolbox-ui";
import {{ $, apiJson }} from "./dom.js";

export async function loadItems() {{
  const data = await apiJson("/api/items").catch(() => null);
  if (!data) return;
  $("items-list").textContent = "";
  for (const item of data.items || []) {{
    const li = document.createElement("li");
    const span = document.createElement("span");
    span.textContent = item.text;
    const del = document.createElement("button");
    del.type = "button";
    del.className = "btn-icon btn-icon-ghost btn-icon-danger";
    del.setAttribute("aria-label", `Delete ${{item.text}}`);
    del.append(tbIcon("close"));
    del.addEventListener("click", () => {{
      li.remove();
      showUndoToast("Entry removed", {{
        onUndo: () => loadItems(),
        onCommit: () =>
          fetch(`/api/items/${{item.id}}`, {{
            method: "DELETE",
            credentials: "same-origin",
            keepalive: true,
          }}),
      }});
    }});
    li.append(span, del);
    $("items-list").append(li);
  }}
}}

export function wireItemsUI() {{
  $("note-form").addEventListener("submit", async (e) => {{
    e.preventDefault();
    const text = $("note-input").value.trim();
    if (!text) return;
    await apiJson("/api/items", {{ method: "POST", body: {{ text }} }});
    $("note-input").value = "";
    showToast("Saved", {{ tone: "ok" }});
    await loadItems();
  }});
{autofill_block}}}
"""


def _render_advisor_js(key: str) -> str:
    return f"""import {{
  createAdvisorController,
  initAdvisorDrawer,
  initPaneResizer,
  initShortcutsDialog,
}} from "toolbox-ui";
import {{ $ }} from "./dom.js";

/** @param {{{{ onDataChanged?: (() => any) | null }}}} [options] */
export function initAdvisor({{ onDataChanged = null }} = {{}}) {{
  initAdvisorDrawer({{
    layout: $("workspace-layout"),
    pane: $("advisor-pane"),
    scrim: $("advisor-scrim"),
    toggleBtn: $("toggle-advisor-btn"),
    closeBtn: $("advisor-close-btn"),
    appShell: $("app-shell"),
    storageKeyOpen: "{key}.advisorOpen",
  }});
  initPaneResizer({{
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    storageKey: "{key}.advisorWidthPx",
  }});
  const shortcutsCtrl = initShortcutsDialog({{
    appShell: $("app-shell"),
    shortcuts: [
      {{ keys: ["Ctrl/Cmd", "."], label: "Toggle AI Advisor" }},
      {{ keys: [","], label: "Settings" }},
      {{ keys: ["?"], label: "Keyboard shortcuts" }},
    ],
  }});
  $("suite-menu")?.addEventListener("tb-shortcuts", () => shortcutsCtrl?.open?.());

  return createAdvisorController({{
    messagesEl: $("advisor-messages"),
    formEl: $("advisor-form"),
    inputEl: $("advisor-input"),
    sendBtn: $("advisor-send-btn"),
    stopBtn: $("advisor-stop-btn"),
    activityEl: $("advisor-activity"),
    fenceTag: "{key}-proposal",
    useThreads: true,
    onDataChanged,
  }});
}}
"""


def _render_workspaces_js() -> str:
    return """import {
  initPaneResizer,
  readSSEStream,
  renderMarkdown,
  showToast,
  showUndoToast,
  tbIcon,
} from "toolbox-ui";
import { $, apiJson } from "./dom.js";

let activeWorkspaceId = null;
let studioStreaming = false;

export async function loadWorkspaces() {
  const data = await apiJson("/api/workspaces").catch(() => null);
  if (!data) return;
  const workspaces = data.workspaces || [];
  if (!workspaces.some((w) => w.id === activeWorkspaceId)) {
    activeWorkspaceId = workspaces.length ? workspaces[0].id : null;
  }
  $("workspace-list").textContent = "";
  for (const ws of workspaces) {
    const li = document.createElement("li");
    const selBtn = document.createElement("button");
    selBtn.type = "button";
    selBtn.className = "btn btn-ghost btn-sm workspace-select-btn";
    selBtn.textContent = ws.title;
    if (ws.id === activeWorkspaceId) selBtn.setAttribute("aria-current", "true");
    selBtn.addEventListener("click", () => {
      activeWorkspaceId = ws.id;
      $("studio-messages").textContent = "";
      for (const btn of $("workspace-list").querySelectorAll(".workspace-select-btn")) {
        btn.removeAttribute("aria-current");
      }
      selBtn.setAttribute("aria-current", "true");
    });
    const del = document.createElement("button");
    del.type = "button";
    del.className = "btn-icon btn-icon-ghost btn-icon-danger";
    del.setAttribute("aria-label", `Delete ${ws.title}`);
    del.append(tbIcon("close"));
    del.addEventListener("click", () => {
      li.remove();
      if (activeWorkspaceId === ws.id) activeWorkspaceId = null;
      showUndoToast("Workspace removed", {
        onUndo: () => loadWorkspaces(),
        onCommit: () =>
          fetch(`/api/workspaces/${ws.id}`, {
            method: "DELETE",
            credentials: "same-origin",
            keepalive: true,
          }),
      });
    });
    li.append(selBtn, del);
    $("workspace-list").append(li);
  }
}

export function wireStudioUI() {
  initPaneResizer({
    resizer: $("pane-resizer"),
    container: $("studio-workspace"),
    mode: "percent",
    cssVar: "--chat-pane-pct",
  });
  $("sidebar-toggle-btn")?.addEventListener("click", () => {
    const collapsed = $("studio-workspace").classList.toggle("sidebar-collapsed");
    $("sidebar-toggle-btn").setAttribute("aria-expanded", String(!collapsed));
  });
  $("workspace-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const title = $("workspace-title-input").value.trim();
    if (!title) return;
    const created = await apiJson("/api/workspaces", { method: "POST", body: { title } });
    if (created?.workspace?.id) activeWorkspaceId = created.workspace.id;
    $("workspace-title-input").value = "";
    showToast("Workspace created", { tone: "ok" });
    await loadWorkspaces();
  });
  $("studio-stop-btn").addEventListener("click", async () => {
    if (!activeWorkspaceId) return;
    await fetch(`/api/workspaces/${activeWorkspaceId}/cancel`, {
      method: "POST",
      credentials: "same-origin",
    }).catch(() => {});
  });
  $("studio-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (studioStreaming) return;
    const msg = $("studio-input").value.trim();
    if (!msg) return;
    if (!activeWorkspaceId) {
      showToast("Create or select a workspace first.", { tone: "warn" });
      return;
    }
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
    try {
      const resp = await fetch(`/api/workspaces/${activeWorkspaceId}/turns`, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: msg }),
      });
      if (!resp.ok) {
        const detail = (await resp.json().catch(() => ({}))).detail || "Studio turn failed.";
        bodyEl.textContent = detail;
        showToast(detail, { tone: "danger" });
        return;
      }
      await readSSEStream(resp, (evType, ev) => {
        if (evType === "text_delta") {
          fullText += String(ev.text || "");
          renderMarkdown(bodyEl, fullText);
        } else if (evType === "done") {
          const finalTxt = ev.clean_text ?? ev.content ?? fullText;
          if (finalTxt) renderMarkdown(bodyEl, finalTxt);
        } else if (evType === "error") {
          const errMsg = ev.message || ev.error || "Studio turn failed.";
          bodyEl.textContent = errMsg;
          showToast(errMsg, { tone: "danger" });
        } else if (evType === "status" && ev.status === "cancelled" && !fullText) {
          bodyEl.textContent = "Stopped.";
        }
      });
    } catch {
      bodyEl.textContent = "Connection error while streaming.";
      showToast("Connection error while streaming.", { tone: "danger" });
    } finally {
      studioStreaming = false;
      $("studio-send-btn").disabled = false;
      $("studio-stop-btn").hidden = true;
    }
  });
}
"""


def _render_app_js(key: str, template: str) -> str:
    del key
    if template == "studio":
        return """import {
  fetchBootstrap,
  initGoogleSignIn,
  initSettingsModal,
  initToolboxTimezone,
} from "toolbox-ui";
import { $ } from "./js/dom.js";
import { loadWorkspaces, wireStudioUI } from "./js/workspaces.js";

async function boot() {
  let publicConfig = null;
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  wireStudioUI();
  initSettingsModal({
    onSuiteSaved: (prefs) => {
      initToolboxTimezone(prefs);
    },
    onDataChanged: () => loadWorkspaces(),
  });

  const enterApp = async (payload) => {
    initToolboxTimezone(payload.suite_prefs);
    $("suite-menu")?.setSuite?.(payload.suite, payload.user);
    $("auth-gate").hidden = true;
    $("app-shell").hidden = false;
    await loadWorkspaces();
  };

  const showAuthGate = () => {
    $("app-shell").hidden = true;
    $("auth-gate").hidden = false;
    initGoogleSignIn({
      slot: $("google-signin-slot"),
      clientId: publicConfig?.google_oauth_client_id || "",
      onCredential: async (credential) => {
        $("auth-error").hidden = true;
        const r = await fetch("/api/auth/google", {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ credential }),
        });
        if (!r.ok) {
          $("auth-error").textContent = (await r.json().catch(() => ({}))).detail || "Sign-in failed.";
          $("auth-error").hidden = false;
          return;
        }
        await enterApp(await r.json());
      },
    });
  };

  $("suite-menu")?.addEventListener("tb-logout", async () => {
    await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" }).catch(() => {});
    showAuthGate();
  });

  const cfgResp = await fetch("/api/public-config", { cache: "no-store" }).catch(() => null);
  if (cfgResp?.ok) {
    publicConfig = await cfgResp.json();
    document.title = publicConfig.app_name;
    $("auth-title").textContent = publicConfig.app_name;
  }
  const bootPayload = await fetchBootstrap();
  if (bootPayload?.authenticated) await enterApp(bootPayload);
  else showAuthGate();
}

boot();
"""

    advisor_import = 'import { initAdvisor } from "./js/advisor.js";\n' if template == "advisor" else ""
    advisor_init = "  const advisorCtrl = initAdvisor({ onDataChanged: () => loadItems() });\n" if template == "advisor" else ""
    advisor_load = "    await advisorCtrl?.ensureLoaded?.();\n" if template == "advisor" else ""
    return f"""import {{
  fetchBootstrap,
  initGoogleSignIn,
  initSettingsModal,
  initToolboxTimezone,
}} from "toolbox-ui";
{advisor_import}import {{ $ }} from "./js/dom.js";
import {{ loadItems, wireItemsUI }} from "./js/items.js";

async function boot() {{
  let publicConfig = null;
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {{}});
  wireItemsUI();
  initSettingsModal({{
    onSuiteSaved: (prefs) => {{
      initToolboxTimezone(prefs);
    }},
    onDataChanged: () => loadItems(),
  }});
{advisor_init}
  const enterApp = async (payload) => {{
    initToolboxTimezone(payload.suite_prefs);
    $("suite-menu")?.setSuite?.(payload.suite, payload.user);
    $("auth-gate").hidden = true;
    $("app-shell").hidden = false;
    await loadItems();
{advisor_load}  }};

  const showAuthGate = () => {{
    $("app-shell").hidden = true;
    $("auth-gate").hidden = false;
    initGoogleSignIn({{
      slot: $("google-signin-slot"),
      clientId: publicConfig?.google_oauth_client_id || "",
      onCredential: async (credential) => {{
        $("auth-error").hidden = true;
        const r = await fetch("/api/auth/google", {{
          method: "POST",
          credentials: "same-origin",
          headers: {{ "Content-Type": "application/json" }},
          body: JSON.stringify({{ credential }}),
        }});
        if (!r.ok) {{
          $("auth-error").textContent = (await r.json().catch(() => ({{}}))).detail || "Sign-in failed.";
          $("auth-error").hidden = false;
          return;
        }}
        await enterApp(await r.json());
      }},
    }});
  }};

  $("suite-menu")?.addEventListener("tb-logout", async () => {{
    await fetch("/api/auth/logout", {{ method: "POST", credentials: "same-origin" }}).catch(() => {{}});
    showAuthGate();
  }});

  const cfgResp = await fetch("/api/public-config", {{ cache: "no-store" }}).catch(() => null);
  if (cfgResp?.ok) {{
    publicConfig = await cfgResp.json();
    document.title = publicConfig.app_name;
    $("auth-title").textContent = publicConfig.app_name;
  }}
  const bootPayload = await fetchBootstrap();
  if (bootPayload?.authenticated) await enterApp(bootPayload);
  else showAuthGate();
}}

boot();
"""


def _render_test_app_py(key: str, name: str, port: int, template: str) -> str:
    doc = _py_docstring(f"Starter contract and endpoint tests for {name}.")
    is_advisor = template == "advisor"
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
    if is_advisor:
        extra_tests = (
            '\n\ndef test_proposal_apply_and_10s_undo(tmp_path: Path) -> None:\n'
            '    client = TestClient(create_app(settings=_make_settings(tmp_path, dev_bypass_email="admin@example.com")))\n'
            '    res = client.post("/api/advisor/proposals/apply", json={"proposal": {"title": "Save", "action": "add_item", "payload": {"text": "AI"}}}).json()\n'
            '    assert res["ok"] is True and res["undoable"] is True and len(client.get("/api/items").json()["items"]) == 1\n'
            '    assert client.post("/api/advisor/proposals/undo", json={"proposal": res["proposal"]}).json()["ok"] is True\n'
            '    assert client.get("/api/items").json()["items"] == []\n'
            '\n\ndef test_advisor_stream_threads_persistence_and_cancel(tmp_path: Path) -> None:\n'
            '    app = create_app(settings=_make_settings(tmp_path, dev_bypass_email="admin@example.com"))\n'
            '    seen: dict[str, Any] = {}\n'
            '\n'
            '    async def _fake_stream_turn(**kwargs: Any) -> AsyncIterator[dict[str, Any]]:\n'
            '        seen.update(kwargs)\n'
            '        yield {"type": "text_delta", "text": "Hello"}\n'
            '        yield {\n'
            '            "type": "done",\n'
            '            "clean_text": "Hello",\n'
            '            "proposals": [],\n'
            '            "usage": {"input_tokens": 25, "output_tokens": 15, "cached_tokens": 0},\n'
            '        }\n'
            '\n'
            '    app.state.runner.stream_turn = _fake_stream_turn\n'
            '    client = TestClient(app)\n'
            '    assert client.get("/api/advisor/threads/missing-thread/messages").status_code == 404\n'
            '    assert client.get("/api/advisor/threads").json()["threads"] == []\n'
            '    resp = client.post("/api/advisor/stream", json={"message": "Plan my day"})\n'
            '    assert resp.status_code == 200\n'
            '    assert "event: text_delta" in resp.text and "event: done" in resp.text\n'
            '    assert seen["user_id"] == "admin@example.com" and seen["user_role"] == "admin"\n'
            '    assert seen["workspace_dir"] is not None\n'
            '    assert "user_email" not in seen\n'
            '    threads = client.get("/api/advisor/threads").json()["threads"]\n'
            '    assert len(threads) == 1\n'
            '    msgs = client.get(f"/api/advisor/threads/{threads[0][\'id\']}/messages").json()["messages"]\n'
            '    assert [m["role"] for m in msgs] == ["user", "assistant"]\n'
            '    assert app.state.db.get_monthly_usage("admin@example.com")["total_tokens"] == 40\n'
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
        "suite_prefs_db": tmp_path / "suite_prefs.db",
    }}
    cfg.update(overrides)
    return Settings(**cfg)


def test_toolbox_app_contract(tmp_path: Path) -> None:
    assert_ux_and_autofill_hygiene(APP_DIR)
    assert_toolbox_app_contract(
        APP_DIR,
        app_key={key!r},
        strict_ui_chassis=True,
        require_advisor={require_ai!r},
        require_pwa=True,
        require_feedback={require_ai!r},
        allow_manual_v=False,
        strict_auth_csrf=True,
        strict_sqlite_chassis=True,
        strict_advisor_chassis={is_advisor!r},
        strict_multipart_uploads=True,
        strict_runtime_security=True,
        strict_settings_contract=True,
        app=create_app(settings=_make_settings(tmp_path)),
    )


def test_healthz_chassis_and_auth_boundary(tmp_path: Path) -> None:
    client = TestClient(create_app(settings=_make_settings(tmp_path)))
    assert client.get("/healthz").json() == {{"ok": True, "app": {key!r}}}
    assert client.get("/api/public-config").json()["app_key"] == {key!r}
    assert client.get("/api/bootstrap").status_code == 401 and client.get("/api/me").status_code == 401
    home = client.get("/")
    assert "/_toolbox/ui/v/" in home.text and "/icon.svg" in home.text
    assert client.get("/_toolbox/ui/manifest.json").status_code == 200
    sw_resp = client.get("/sw.js")
    assert sw_resp.status_code == 200 and "/js/dom.js" in sw_resp.text
    manifest = client.get("/manifest.json")
    assert manifest.status_code == 200 and manifest.json()["icons"][0]["src"].endswith("/icon.svg")


def test_dev_bypass_bootstrap_and_crud(tmp_path: Path) -> None:
    client = TestClient(create_app(settings=_make_settings(tmp_path, dev_bypass_email="admin@example.com")))
    boot = client.get("/api/bootstrap").json()
    assert boot["authenticated"] is True and boot["user"]["email"] == "admin@example.com" and "suite_apps" in boot["suite"]
    assert "suite_prefs" in boot
    settings_resp = client.get("/api/suite/settings")
    assert settings_resp.status_code == 200 and "suite_prefs" in settings_resp.json()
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

    domain_router_file = "workspaces.py" if norm_template == "studio" else "items.py"
    files_to_write: dict[Path, str] = {
        app_dir / "pyproject.toml": _render_pyproject(norm_key, clean_name),
        app_dir / ".env.example": _render_env_example(norm_key, env_prefix, chosen_port, include_ai=include_ai),
        app_dir / "app" / "__init__.py": f"{_py_docstring(f'{clean_name} package.')}\n",
        app_dir / "app" / "config.py": _render_config_py(
            norm_key, clean_name, clean_tagline, env_prefix, chosen_port, include_ai=include_ai
        ),
        app_dir / "app" / "db.py": _render_db_py(norm_key, clean_name, norm_template),
        app_dir / "app" / "routes" / "__init__.py": f"{_py_docstring(f'{clean_name} API routers.')}\n",
        app_dir / "app" / "routes" / "deps.py": _render_routes_deps_py(clean_name),
        app_dir / "app" / "routes" / domain_router_file: _render_domain_router_py(clean_name, norm_template),
        app_dir / "app" / "main.py": _render_main_py(norm_key, clean_name, norm_template),
        app_dir / "app" / "run_server.py": _render_run_server_py(clean_name),
        app_dir / "app" / "static" / "index.html": html_src,
        app_dir / "app" / "static" / "icon.svg": _render_icon_svg(chosen_light, chosen_dark),
        app_dir / "app" / "static" / "styles.css": _render_styles_css(chosen_light, chosen_dark, dark_fg, norm_template),
        app_dir / "app" / "static" / "app.js": _render_app_js(norm_key, norm_template),
        app_dir / "app" / "static" / "js" / "dom.js": _render_dom_js(),
        app_dir / "app" / "static" / "manifest.json": _render_manifest_json(clean_name, clean_tagline, chosen_light),
        app_dir / "tests" / "test_app.py": _render_test_app_py(norm_key, clean_name, chosen_port, norm_template),
    }
    if norm_template == "studio":
        files_to_write[app_dir / "app" / "static" / "js" / "workspaces.js"] = _render_workspaces_js()
    else:
        files_to_write[app_dir / "app" / "static" / "js" / "items.js"] = _render_items_js(
            include_autofill=(norm_template == "advisor")
        )
    if norm_template == "advisor":
        files_to_write[app_dir / "app" / "prompts.py"] = _render_prompts_py(norm_key, clean_name)
        files_to_write[app_dir / "app" / "static" / "js" / "advisor.js"] = _render_advisor_js(norm_key)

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
        **(
            {
                "consumes_bridges": [
                    {
                        "from_app": "memory",
                        "url_env": "MEMORY_BRIDGE_URL",
                        "token_env": "MEMORY_BRIDGE_TOKEN",
                    }
                ]
            }
            if include_ai
            else {}
        ),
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
            f"Run `./setup.sh test --app {norm_key} --json` to verify the 20-point contract and starter endpoints.",
            "Run `./setup.sh ui-lab` to inspect shared UI primitives across Light/Dark and all jewel accents.",
        ],
    }
