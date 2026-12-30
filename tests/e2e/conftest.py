"""Ephemeral-port local uvicorn server fixtures and Playwright helpers for Layer 2 E2E smoke tests.

This module intentionally avoids top-level ``playwright`` imports so ``pytest --collect-only``
and default non-E2E test runs succeed cleanly even when the optional ``[e2e]`` extra is absent.
Each target server runs in an isolated subprocess with a sanitized environment, temp ``data_dir``,
local dev-bypass auth, and deterministic fake runners/backends — never reading ``.env``,
``.setup/``, or ``data/``.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import pytest
except ImportError:  # pragma: no cover - child app venvs may omit dev-only pytest
    pytest = None  # type: ignore[assignment]

REPO_ROOT = Path(__file__).resolve().parents[2]
CORE_DIR = REPO_ROOT / "packages" / "toolbox-core"
E2E_ADMIN_EMAIL = "e2e-admin@example.com"

# 1x1 transparent PNG used to fulfill OpenStreetMap tile requests cleanly in CI without
# hitting public OSM tile servers (Chromium still enforces Radar's img-src CSP before routing).
_TRANSPARENT_1X1_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)

# Capture securitypolicyviolation events from byte 0 of HTML parsing (before page scripts run).
_CSP_OBSERVER_INIT_SCRIPT = """
(() => {
  window.__e2eCspViolations = [];
  window.addEventListener(
    "securitypolicyviolation",
    (ev) => {
      window.__e2eCspViolations.push({
        violatedDirective: ev.violatedDirective || "",
        effectiveDirective: ev.effectiveDirective || "",
        blockedURI: ev.blockedURI || "",
        sourceFile: ev.sourceFile || "",
        lineNumber: ev.lineNumber || 0,
        disposition: ev.disposition || "",
      });
    },
    true,
  );
})();
"""

_SAFE_PASSTHROUGH_ENV_KEYS = (
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "TEMP",
    "TMP",
    "VIRTUAL_ENV",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "SYSTEMROOT",
)

_TARGET_APP_SUBDIR: dict[str, str | None] = {
    "radar": "apps/radar",
    "health": "apps/health-tracker",
    "study": "apps/study-studio",
    "portal": None,
}


def is_e2e_strict() -> bool:
    """Return True when missing Playwright/Chromium must fail instead of skip (set in e2e.yml)."""
    return os.environ.get("TOOLBOX_E2E_STRICT", "").strip().lower() in {"1", "true", "yes"}


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        return int(sock.getsockname()[1])


def _python_for_target(target: str) -> str:
    """Use the target app's own virtualenv on multi-venv local hosts, falling back to sys.executable."""
    app_subdir = _TARGET_APP_SUBDIR[target]
    if app_subdir:
        app_venv_py = REPO_ROOT / app_subdir / ".venv" / "bin" / "python"
        if app_venv_py.is_file():
            return str(app_venv_py)
    return sys.executable


def _sanitized_child_env(target: str) -> dict[str, str]:
    """Build a strictly secret-free environment with PYTHONPATH isolated to one target app."""
    env: dict[str, str] = {
        k: os.environ[k] for k in _SAFE_PASSTHROUGH_ENV_KEYS if k in os.environ
    }
    py_paths: list[str] = []
    app_subdir = _TARGET_APP_SUBDIR[target]
    if app_subdir:
        py_paths.append(str(REPO_ROOT / app_subdir))
    py_paths.append(str(CORE_DIR))
    py_paths.append(str(REPO_ROOT))
    env["PYTHONPATH"] = os.pathsep.join(py_paths)
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _wait_for_healthz(
    url: str,
    *,
    proc: subprocess.Popen[str],
    stderr_log: Path,
    timeout_sec: float = 25.0,
) -> None:
    deadline = time.monotonic() + timeout_sec
    last_err = ""
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            logs = stderr_log.read_text(encoding="utf-8", errors="replace") if stderr_log.is_file() else ""
            raise RuntimeError(
                f"E2E server exited early (code {proc.returncode}) while waiting for {url}:\n{logs[-3000:]}"
            )
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                if resp.status == 200:
                    return
                last_err = f"HTTP {resp.status}"
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            last_err = str(exc)
        time.sleep(0.15)
    logs = stderr_log.read_text(encoding="utf-8", errors="replace") if stderr_log.is_file() else ""
    raise TimeoutError(
        f"Timed out waiting {timeout_sec:.0f}s for {url} (last error: {last_err}):\n{logs[-3000:]}"
    )


@dataclass(frozen=True)
class LiveServer:
    """Running ephemeral-port uvicorn server for one E2E target."""

    target: str
    base_url: str
    port: int
    tmp_dir: Path
    request_log: Path
    artifact_url: str = ""
    artifact_port: int = 0
    admin_email: str = E2E_ADMIN_EMAIL

    def request_paths(self) -> list[str]:
        """Return HTTP request paths received by uvicorn in chronological order."""
        if not self.request_log.is_file():
            return []
        return [
            line.strip()
            for line in self.request_log.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def clear_request_log(self) -> None:
        """Truncate the recorded uvicorn request log (used before SW reload assertions)."""
        self.request_log.write_text("", encoding="utf-8")


@dataclass
class InstrumentedPage:
    """Playwright page bundled with collected errors, responses, and CSP violations."""

    context: Any
    page: Any
    server: LiveServer
    page_errors: list[str] = field(default_factory=list)
    console_errors: list[str] = field(default_factory=list)
    request_failures: list[str] = field(default_factory=list)
    responses: list[dict[str, Any]] = field(default_factory=list)

    def csp_violations(self) -> list[dict[str, Any]]:
        raw = self.page.evaluate("() => window.__e2eCspViolations || []")
        return list(raw) if isinstance(raw, list) else []

    def assert_clean(self, *, label: str = "") -> None:
        prefix = f"[{self.server.target}{f' {label}' if label else ''}] "
        assert not self.page_errors, f"{prefix}Uncaught pageerror(s): {self.page_errors}"
        assert not self.console_errors, f"{prefix}Browser console.error(s): {self.console_errors}"
        violations = self.csp_violations()
        assert not violations, f"{prefix}CSP violation event(s): {violations}"


@contextmanager
def spawn_target_server(
    target: str,
    tmp_dir: Path,
    *,
    python_exe: str | None = None,
) -> Iterator[LiveServer]:
    """Start an isolated uvicorn subprocess for ``target`` and cleanly terminate it on exit."""
    tmp_dir.mkdir(parents=True, exist_ok=True)
    port = _find_free_port()
    artifact_port = _find_free_port() if target == "study" else 0
    request_log = tmp_dir / "requests.log"
    request_log.write_text("", encoding="utf-8")
    stderr_log = tmp_dir / "server.log"

    cmd = [
        python_exe or _python_for_target(target),
        str(Path(__file__).resolve()),
        "--serve",
        target,
        "--port",
        str(port),
        "--tmp-dir",
        str(tmp_dir),
        "--request-log",
        str(request_log),
    ]
    if artifact_port:
        cmd.extend(["--artifact-port", str(artifact_port)])

    with stderr_log.open("w", encoding="utf-8") as log_fp:
        proc = subprocess.Popen(
            cmd,
            cwd=str(tmp_dir),
            env=_sanitized_child_env(target),
            stdout=log_fp,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            base_url = f"http://127.0.0.1:{port}"
            _wait_for_healthz(f"{base_url}/healthz", proc=proc, stderr_log=stderr_log)
            artifact_url = ""
            if artifact_port:
                artifact_url = f"http://127.0.0.1:{artifact_port}"
                _wait_for_healthz(f"{artifact_url}/healthz", proc=proc, stderr_log=stderr_log)
            yield LiveServer(
                target=target,
                base_url=base_url,
                port=port,
                tmp_dir=tmp_dir,
                request_log=request_log,
                artifact_url=artifact_url,
                artifact_port=artifact_port,
            )
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)


@contextmanager
def open_instrumented_page(
    browser: Any,
    server: LiveServer,
    *,
    color_scheme: str = "light",
    viewport: dict[str, int] | None = None,
    authenticate: bool = True,
) -> Iterator[InstrumentedPage]:
    """Create an isolated Chromium context + page with CSP/console/response instrumentation."""
    context = browser.new_context(
        color_scheme=color_scheme,
        viewport=viewport or {"width": 1280, "height": 800},
    )
    try:
        context.add_init_script(_CSP_OBSERVER_INIT_SCRIPT)
        context.route(
            "https://*.tile.openstreetmap.org/**",
            lambda route: route.fulfill(
                status=200,
                content_type="image/png",
                body=_TRANSPARENT_1X1_PNG,
            ),
        )
        if authenticate and server.target == "health":
            # Health Tracker explicitly disables implicit dev bypass; establish a real
            # session cookie on the context before first navigation so /api/bootstrap is 200.
            resp = context.request.post(
                f"{server.base_url}/api/auth/dev-login",
                data=json.dumps({"email": server.admin_email}),
                headers={
                    "Content-Type": "application/json",
                    "Origin": server.base_url,
                },
            )
            assert resp.status == 200, f"Health dev-login failed: {resp.status} {resp.text()}"

        page = context.new_page()
        page.set_default_timeout(20_000)
        harness = InstrumentedPage(context=context, page=page, server=server)

        def _on_pageerror(err: Any) -> None:
            harness.page_errors.append(str(err))

        def _on_console(msg: Any) -> None:
            if msg.type == "error":
                harness.console_errors.append(msg.text)

        def _on_requestfailed(req: Any) -> None:
            harness.request_failures.append(f"{req.method} {req.url} ({req.failure})")

        def _on_response(resp: Any) -> None:
            try:
                raw_headers = resp.all_headers()
            except Exception:  # noqa: BLE001
                raw_headers = dict(resp.headers)
            headers = {str(k).lower(): str(v) for k, v in raw_headers.items()}
            harness.responses.append(
                {
                    "url": resp.url,
                    "status": resp.status,
                    "headers": headers,
                    "from_service_worker": bool(getattr(resp, "from_service_worker", False)),
                }
            )

        page.on("pageerror", _on_pageerror)
        page.on("console", _on_console)
        page.on("requestfailed", _on_requestfailed)
        page.on("response", _on_response)

        yield harness
    finally:
        context.close()


# ── Pytest Fixtures ──────────────────────────────────────────────────────────

if pytest is not None:

    @pytest.fixture(scope="session")
    def e2e_browser() -> Iterator[Any]:
        """Launch headless Chromium via Playwright, skipping gracefully unless TOOLBOX_E2E_STRICT=1."""
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            msg = (
                "Playwright is not installed. Install with: "
                "uv pip install -e '.[e2e]' && playwright install chromium --with-deps"
            )
            if is_e2e_strict():
                pytest.fail(f"{msg} (TOOLBOX_E2E_STRICT=1): {exc}")
            pytest.skip(msg)

        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch(headless=True)
            except Exception as exc:  # noqa: BLE001
                msg = (
                    "Playwright Chromium browser failed to launch. "
                    "Install with: playwright install chromium --with-deps"
                )
                if is_e2e_strict():
                    pytest.fail(f"{msg} (TOOLBOX_E2E_STRICT=1): {exc}")
                pytest.skip(f"{msg}: {exc}")
            try:
                yield browser
            finally:
                browser.close()

    @pytest.fixture(scope="session")
    def radar_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[LiveServer]:
        with spawn_target_server("radar", tmp_path_factory.mktemp("e2e-radar")) as srv:
            yield srv

    @pytest.fixture(scope="session")
    def health_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[LiveServer]:
        with spawn_target_server("health", tmp_path_factory.mktemp("e2e-health")) as srv:
            yield srv

    @pytest.fixture(scope="session")
    def study_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[LiveServer]:
        with spawn_target_server("study", tmp_path_factory.mktemp("e2e-study")) as srv:
            yield srv

    @pytest.fixture(scope="session")
    def portal_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[LiveServer]:
        with spawn_target_server("portal", tmp_path_factory.mktemp("e2e-portal")) as srv:
            yield srv

    @pytest.fixture
    def open_page(e2e_browser: Any) -> Any:
        """Return a context-manager factory opening an instrumented Playwright page for a LiveServer."""

        def _open(
            server: LiveServer,
            *,
            color_scheme: str = "light",
            viewport: dict[str, int] | None = None,
            authenticate: bool = True,
        ) -> Any:
            return open_instrumented_page(
                e2e_browser,
                server,
                color_scheme=color_scheme,
                viewport=viewport,
                authenticate=authenticate,
            )

        return _open


# ── Isolated Subprocess Server Entrypoints ───────────────────────────────────


class _RequestLogMiddleware:
    """Transparent ASGI wrapper recording every HTTP request path to ``log_path``."""

    def __init__(self, app: Any, log_path: Path) -> None:
        self._app = app
        self._log_path = log_path

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "http":
            path = str(scope.get("path") or "")
            with self._log_path.open("a", encoding="utf-8") as fp:
                fp.write(f"{path}\n")
        await self._app(scope, receive, send)


def _serve_radar(port: int, tmp_dir: Path, request_log: Path) -> None:
    from app.config import Settings
    from app.main import create_app
    from toolbox_core.agent_runner import ToolboxAgentRunner
    from toolbox_core.runtime import run_uvicorn

    class _FakeRadarRunner(ToolboxAgentRunner):
        def __init__(self) -> None:
            pass

        async def cancel(self, scope_id: str) -> bool:
            return True

        async def stream_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
            yield {"type": "status", "message": "Scouting neighborhood picks…"}
            # Split a radar-proposal fence across chunks to exercise zero-leak streaming in Chromium.
            yield {"type": "text_delta", "text": "Here is an upcoming event worth keeping on your radar.\n\n```radar-pro"}
            yield {
                "type": "text_delta",
                "text": (
                    'posal\n{"action":"save_event","title":"Save Weekend Jazz Night",'
                    '"payload":{"title":"Weekend Jazz Night","venue_name":"Town Hall","city":"Seattle"}}\n```'
                ),
            }
            yield {
                "type": "done",
                "clean_text": "Here is an upcoming event worth keeping on your radar.",
                "proposals": [
                    {
                        "id": "e2e_radar_prop_1",
                        "action": "save_event",
                        "title": "Save Weekend Jazz Night",
                        "summary": "Live jazz performance at Town Hall",
                        "payload": {
                            "title": "Weekend Jazz Night",
                            "category": "Concert & Music",
                            "venue_name": "Town Hall",
                            "city": "Seattle",
                            "start_date": "2027-05-15",
                        },
                    }
                ],
                "conversation_id": "conv-e2e-radar-1",
                "model": "gemini-helium",
                "usage": {"input_tokens": 120, "output_tokens": 60, "cached_tokens": 0},
                "duration_seconds": 0.1,
            }

    data_dir = tmp_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    cfg = Settings(
        app_key="radar",
        app_name="Radar",
        tagline="E2E Radar workspace",
        origin=f"http://127.0.0.1:{port}",
        port=port,
        app_secret_key="e2e-radar-secret-key-" + "r" * 44,
        google_oauth_client_id="e2e-test-client.apps.googleusercontent.com",
        admin_emails=frozenset({E2E_ADMIN_EMAIL}),
        member_emails=frozenset(),
        allowlist_file=None,
        wake_origin="",
        base_domain="",
        dev_bypass_email=E2E_ADMIN_EMAIL,
        data_dir=data_dir,
        db_path=data_dir / "radar.db",
        activity_file=data_dir / ".last-active",
        gemini_api_key="e2e-dummy-gemini-key",
        google_places_api_key="",
        internal_context_token="e2e-dummy-bridge-token",
    )
    app = create_app(settings=cfg, agent_runner=_FakeRadarRunner())
    app.state.db.upsert_place(
        E2E_ADMIN_EMAIL,
        name="Cedar Roasters",
        category="Coffee & Bakery",
        city="Seattle",
        neighborhood="Capitol Hill",
        lat=47.6205,
        lng=-122.3210,
        status="want",
        notes="Seeded place for E2E smoke test.",
    )
    run_uvicorn(_RequestLogMiddleware(app, request_log), port=port, log_level="warning")


def _serve_health(port: int, tmp_dir: Path, request_log: Path) -> None:
    from app.config import APP_KEY, APP_NAME, APP_TAGLINE, ENV_PREFIX, Settings
    from app.main import create_health_app
    from toolbox_core.runtime import run_uvicorn

    class _FakeHealthRunner:
        def auth_mode_for_role(self, user_role: str) -> str:
            return "subscription" if user_role == "admin" else "api_key"

        async def cancel(self, scope_id: str) -> bool:
            return True

        async def run_omni_parse(self, **kwargs: Any) -> dict[str, Any]:
            raw_text = str(kwargs.get("text") or "30m walk").strip() or "30m walk"
            return {
                "ok": True,
                "parsed": {
                    "entries": [
                        {
                            "category": "workout",
                            "summary": raw_text,
                            "duration_min": 30,
                            "intensity": "moderate",
                        }
                    ],
                    "vitals": [],
                    "needs_review": False,
                },
                "usage": {"input_tokens": 80, "output_tokens": 40, "cached_tokens": 0},
                "model": "gemini-helium-low",
                "auth_mode": "subscription",
            }

        async def stream_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
            yield {
                "type": "tool_start",
                "step": {"index": 1, "tool": "run_command", "detail": "python stats", "state": "ACTIVE"},
            }
            yield {"type": "text_delta", "text": "Your sleep trend looks steady. "}
            yield {"type": "text_delta", "text": "Keep a consistent evening wind-down window."}
            yield {
                "type": "done",
                "clean_text": "Your sleep trend looks steady. Keep a consistent evening wind-down window.",
                "proposals": [],
                "conversation_id": "conv-e2e-health-1",
                "model": "gemini-4-neon-high",
                "usage": {"input_tokens": 110, "output_tokens": 55, "cached_tokens": 0},
                "duration_seconds": 0.1,
            }

    class _FakePushClient:
        configured = False

        def list_active_sub_ids(self, *, user_id: str) -> set[str] | None:
            return None

        def mark_done_safe(self, **_kwargs: Any) -> bool:
            return True

        def update_daily_summary_safe(self, **_kwargs: Any) -> bool:
            return True

        def sync_subscription(self, **_kwargs: Any) -> dict[str, Any]:
            return {"ok": True}

        def delete_subscription(self, **_kwargs: Any) -> None:
            return None

        def send_test(self, **_kwargs: Any) -> dict[str, Any]:
            return {"ok": True, "sent": 0, "total": 0, "results": []}

    data_dir = tmp_dir / "data"
    (data_dir / "users").mkdir(parents=True, exist_ok=True)
    cfg = Settings(
        app_key=APP_KEY,
        app_name=APP_NAME,
        tagline=APP_TAGLINE,
        env_prefix=ENV_PREFIX,
        origin=f"http://127.0.0.1:{port}",
        port=port,
        app_secret_key="e2e-health-secret-key-" + "h" * 44,
        google_oauth_client_id="e2e-test-client.apps.googleusercontent.com",
        admin_emails=frozenset({E2E_ADMIN_EMAIL}),
        member_emails=frozenset(),
        allowlist_file=None,
        wake_origin="",
        base_domain="",
        dev_bypass_email=E2E_ADMIN_EMAIL,
        data_dir=data_dir,
        db_path=data_dir / "health.db",
        activity_file=tmp_dir / ".last-active",
        gemini_api_key="e2e-dummy-gemini-key",
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-high",
        admin_default_effort="high",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_dir / "admin-gemini",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        root_dir=tmp_dir,
    )
    app = create_health_app(
        settings=cfg,
        runner=_FakeHealthRunner(),  # type: ignore[arg-type]
        push_client=_FakePushClient(),
    )
    run_uvicorn(_RequestLogMiddleware(app, request_log), port=port, log_level="warning")


def _serve_study(port: int, artifact_port: int, tmp_dir: Path, request_log: Path) -> None:
    from app.artifact_server import create_artifact_app
    from app.config import APP_KEY, APP_NAME, APP_TAGLINE, ENV_PREFIX, Settings
    from app.main import create_studio_app
    from toolbox_core.runtime import run_dual_uvicorn

    class _FakeStudyRunner:
        def is_running(self, topic_id: str) -> bool:
            return False

        async def cancel(self, topic_id: str) -> bool:
            return False

        async def run_turn(
            self,
            *,
            turn_id: str,
            user_id: str,
            user_role: str,
            topic_id: str,
            topic_dir: Path,
            prompt: str,
            conversation_id: str = "",
            model: str = "",
            effort: str = "high",
        ) -> AsyncIterator[dict[str, Any]]:
            yield {"type": "init", "conversation_id": conversation_id or "conv-e2e-study-1", "model": model or "default"}
            yield {
                "type": "step",
                "step": {
                    "index": 1,
                    "state": "DONE",
                    "tool": "write_file",
                    "detail": "artifacts/e2e-formula-sheet/index.html",
                    "duration": 0.1,
                    "has_error": False,
                },
            }
            art_dir = topic_dir / "artifacts" / "e2e-formula-sheet"
            art_dir.mkdir(parents=True, exist_ok=True)
            (art_dir / "index.html").write_text(
                "<!doctype html><html lang='en'><head><meta charset='utf-8'><title>E2E Formula Sheet</title></head>"
                "<body><main><h1>Integral Reference</h1><p>E2E dual-origin artifact preview loaded cleanly.</p></main></body></html>",
                encoding="utf-8",
            )
            (art_dir / "meta.json").write_text(
                json.dumps(
                    {
                        "title": "E2E Formula Sheet",
                        "summary": "Dual-origin sandboxed study artifact",
                        "kind": "formula-sheet",
                    }
                ),
                encoding="utf-8",
            )
            reply = "Using the power rule, $\\int_0^1 x^2\\,dx = \\frac{1}{3}$. Check the formula sheet artifact."
            yield {"type": "delta", "text": "Using the power rule, $\\int_0^1 x^2\\,dx = \\frac{1}{3}$. "}
            yield {"type": "delta", "text": "Check the formula sheet artifact."}
            yield {
                "type": "result",
                "conversation_id": conversation_id or "conv-e2e-study-1",
                "status": "SUCCESS",
                "response": reply,
                "error": "",
                "usage": {"input_tokens": 200, "output_tokens": 80, "thinking_tokens": 0, "cache_read_tokens": 0},
                "duration_seconds": 0.15,
            }

    data_dir = tmp_dir / "data"
    (data_dir / "users").mkdir(parents=True, exist_ok=True)
    cfg = Settings(
        app_key=APP_KEY,
        app_name=APP_NAME,
        tagline=APP_TAGLINE,
        env_prefix=ENV_PREFIX,
        origin=f"http://127.0.0.1:{port}",
        port=port,
        app_secret_key="e2e-study-secret-key-" + "s" * 44,
        google_oauth_client_id="e2e-test-client.apps.googleusercontent.com",
        admin_emails=frozenset({E2E_ADMIN_EMAIL}),
        member_emails=frozenset(),
        allowlist_file=None,
        wake_origin="",
        base_domain="",
        dev_bypass_email=E2E_ADMIN_EMAIL,
        data_dir=data_dir,
        db_path=data_dir / "studio.db",
        activity_file=tmp_dir / ".last-active",
        gemini_api_key="e2e-dummy-gemini-key",
        member_default_model="neon",
        member_default_effort="high",
        admin_default_model="",
        admin_default_effort="high",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_dir / "admin-gemini",
        admin_auth_mode="antigravity",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        root_dir=tmp_dir,
        artifact_origin=f"http://127.0.0.1:{artifact_port}",
        artifact_port=artifact_port,
        sentry_frontend_dsn="",
    )
    studio_app = create_studio_app(settings=cfg, runner=_FakeStudyRunner())
    artifact_app = create_artifact_app(cfg)
    run_dual_uvicorn(
        _RequestLogMiddleware(studio_app, request_log),
        artifact_app,
        primary_port=port,
        secondary_port=artifact_port,
        log_level="warning",
    )


def _serve_portal(port: int, tmp_dir: Path, request_log: Path) -> None:
    from portal.config import Settings
    from portal.feedback_store import FeedbackStore
    from portal.main import create_app
    from portal.store import AppConfigStore
    from toolbox_core.runtime import run_uvicorn

    class _FakeVM:
        def __init__(self) -> None:
            self.status = "RUNNING"

        def get_status(self) -> str:
            return self.status

        def start(self) -> str:
            self.status = "RUNNING"
            return self.status

    # Copy only tracked catalog.json into temp catalog_root so local overlays are never read.
    shutil.copy2(REPO_ROOT / "catalog.json", tmp_dir / "catalog.json")

    local_config = tmp_dir / "apps.json"
    local_feedback = tmp_dir / "feedback.json"
    store = AppConfigStore(
        local_path=local_config,
        cache_ttl_sec=0.0,
        allow_loopback_health_url=True,
    )
    store.save(
        updated_by=E2E_ADMIN_EMAIL,
        apps={
            "radar": {
                "name": "Radar",
                "description": "Personal places & events radar",
                "url": "https://radar.example.com",
                "health_url": "https://radar.example.com/healthz",
                "admins": [E2E_ADMIN_EMAIL],
                "members": [],
            },
            "study": {
                "name": "Study Studio",
                "description": "Private family & student AI tutor",
                "url": "https://study.example.com",
                "health_url": "https://study.example.com/healthz",
                "admins": [E2E_ADMIN_EMAIL],
                "members": [],
            },
        },
        allow_loopback_health_url=True,
    )
    fb_store = FeedbackStore(local_path=local_feedback, cache_ttl_sec=0.0)
    fb_store.ingest_batch(
        [
            {
                "event_id": "e2e-fb-event-1",
                "app_key": "radar",
                "category": "ux_friction",
                "severity": "low",
                "trigger": "agent_observation",
                "title": "Sample E2E feedback item",
                "detail": "Seeded feedback record for Wake Portal E2E triage view.",
            }
        ]
    )

    cfg = Settings(
        public_origin=f"http://127.0.0.1:{port}",
        hub_title="Toolbox E2E Hub",
        google_oauth_client_id="e2e-test-client.apps.googleusercontent.com",
        app_secret_key="e2e-portal-secret-key-" + "p" * 44,
        super_admin_emails=frozenset({E2E_ADMIN_EMAIL}),
        sync_token="e2e-dummy-sync-token-123456",
        gcs_bucket="",
        gcs_object="apps.json",
        local_config_file=local_config,
        local_feedback_file=local_feedback,
        vm_project="e2e-proj",
        vm_zone="us-central1-a",
        vm_instance="e2e-devbox",
        dev_bypass_email=E2E_ADMIN_EMAIL,
        catalog_root=tmp_dir,
        trusted_proxy_mode="direct",
    )
    app = create_app(
        settings=cfg,
        store=store,
        feedback_store=fb_store,
        vm=_FakeVM(),
        health_prober=lambda urls, _timeout: {k: True for k in urls},
        catalog_root=tmp_dir,
    )
    run_uvicorn(_RequestLogMiddleware(app, request_log), port=port, log_level="warning")


def _cli_serve() -> None:
    parser = argparse.ArgumentParser(description="E2E ephemeral uvicorn server launcher")
    parser.add_argument("--serve", required=True, choices=tuple(_TARGET_APP_SUBDIR))
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--artifact-port", type=int, default=0)
    parser.add_argument("--tmp-dir", required=True, type=Path)
    parser.add_argument("--request-log", required=True, type=Path)
    args = parser.parse_args()

    if args.serve == "radar":
        _serve_radar(args.port, args.tmp_dir, args.request_log)
    elif args.serve == "health":
        _serve_health(args.port, args.tmp_dir, args.request_log)
    elif args.serve == "study":
        _serve_study(args.port, args.artifact_port, args.tmp_dir, args.request_log)
    elif args.serve == "portal":
        _serve_portal(args.port, args.tmp_dir, args.request_log)


if __name__ == "__main__":
    _cli_serve()
