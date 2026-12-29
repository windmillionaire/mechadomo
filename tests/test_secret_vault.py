"""Tests for localhost secret vault: headless detection, SSH loopback validation, catalog secrets, and detached mode."""

from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import signal
import socket
import stat
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse

import pytest

from suite.catalog import load_catalog
from suite.envfile import parse_env_file
from suite.secret_vault import (
    VaultSubmitResult,
    _pid_is_alive,
    build_suite_vault_sections,
    get_vault_status,
    is_headless_environment,
    is_valid_vault_host,
    is_valid_vault_origin,
    run_secret_vault,
    start_detached_vault,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
_CSRF_RE = re.compile(r'name="_csrf"\s+value="([^"]+)"')


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _make_mini_toolbox(tmp_path: Path) -> Path:
    shutil.copy2(REPO_ROOT / "catalog.json", tmp_path / "catalog.json")
    for app_dir in (
        "study-studio",
        "portfolio-planner",
        "language-lab",
        "health-tracker",
    ):
        (tmp_path / "apps" / app_dir).mkdir(parents=True)
    return tmp_path


def test_headless_environment_detection() -> None:
    assert is_headless_environment({"SSH_CONNECTION": "1.2.3.4 5000 5.6.7.8 22", "DISPLAY": ":0"}, system="Linux")
    assert is_headless_environment({"SSH_TTY": "/dev/pts/0"}, system="Darwin")
    assert is_headless_environment({}, system="Linux")
    assert not is_headless_environment({"DISPLAY": ":0"}, system="Linux")
    assert not is_headless_environment({"WAYLAND_DISPLAY": "wayland-0"}, system="Linux")
    assert not is_headless_environment({}, system="Darwin")


def test_run_secret_vault_skips_webbrowser_open_when_headless(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    monkeypatch.setenv("SSH_CONNECTION", "10.0.0.1 12345 10.0.0.2 22")
    monkeypatch.setattr("suite.secret_vault.webbrowser.open", lambda url: opened.append(url) or True)

    sections = build_suite_vault_sections(
        authorized_origins=[("Study Studio", "http://127.0.0.1:8080")],
        need_gemini_key=True,
        need_google_client_id=False,
    )
    url_holder: dict[str, str] = {}
    ready_ev = threading.Event()

    def _on_ready(url: str) -> None:
        url_holder["url"] = url
        ready_ev.set()

    def _submit_from_client() -> None:
        assert ready_ev.wait(timeout=5.0)
        parsed = urlparse(url_holder["url"])
        assert parsed.port is not None
        conn = http.client.HTTPConnection("127.0.0.1", parsed.port, timeout=5.0)
        try:
            conn.request("GET", parsed.path, headers={"Host": f"127.0.0.1:{parsed.port}"})
            resp = conn.getresponse()
            body = resp.read().decode("utf-8")
            assert resp.status == 200
            match = _CSRF_RE.search(body)
            assert match is not None
            form = urlencode({"_csrf": match.group(1), "gemini_api_key": "AIzaSyFakeTestKey1234567890abcdef"})
            conn.request(
                "POST",
                parsed.path,
                body=form,
                headers={
                    "Host": f"127.0.0.1:{parsed.port}",
                    "Origin": f"http://127.0.0.1:{parsed.port}",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            post_resp = conn.getresponse()
            post_resp.read()
            assert post_resp.status == 200
        finally:
            conn.close()

    client_thread = threading.Thread(target=_submit_from_client, daemon=True)
    client_thread.start()
    result = run_secret_vault(
        title="Test Vault",
        subtitle="Headless check",
        sections=sections,
        on_submit=lambda values: VaultSubmitResult(ok=True, summary=("Saved.",)),
        timeout_seconds=10.0,
        open_browser=True,
        on_ready=_on_ready,
    )
    client_thread.join(timeout=5.0)
    assert result.ok is True
    assert opened == []


def test_host_and_origin_validation_matrix() -> None:
    bound = 41234

    # Valid exact bound hosts
    assert is_valid_vault_host(f"127.0.0.1:{bound}", bound)
    assert is_valid_vault_host(f"localhost:{bound}", bound)
    assert is_valid_vault_origin(f"http://127.0.0.1:{bound}", f"127.0.0.1:{bound}", bound)
    assert is_valid_vault_origin(f"http://localhost:{bound}", f"localhost:{bound}", bound)
    assert is_valid_vault_origin("", f"127.0.0.1:{bound}", bound)

    # Valid SSH remapped loopback hosts
    assert is_valid_vault_host("127.0.0.1:9000", bound)
    assert is_valid_vault_host("localhost:9000", bound)
    assert is_valid_vault_origin("http://127.0.0.1:9000", "127.0.0.1:9000", bound)
    assert is_valid_vault_origin("http://localhost:9000", "localhost:9000", bound)

    # Remapped loopback POST must reject missing or mismatched Origin
    assert not is_valid_vault_origin("", "127.0.0.1:9000", bound)
    assert not is_valid_vault_origin("http://localhost:9000", "127.0.0.1:9000", bound)
    assert not is_valid_vault_origin(f"http://127.0.0.1:{bound}", "127.0.0.1:9000", bound)
    assert not is_valid_vault_origin("https://127.0.0.1:9000", "127.0.0.1:9000", bound)
    assert not is_valid_vault_origin("https://evil.example", "127.0.0.1:9000", bound)

    # Exact bound host must still reject cross-host/cross-port Origin
    assert not is_valid_vault_origin(f"http://localhost:{bound}", f"127.0.0.1:{bound}", bound)
    assert not is_valid_vault_origin("http://127.0.0.1:9000", f"127.0.0.1:{bound}", bound)

    # Non-loopback / DNS-rebinding / malformed hosts must always be rejected
    for bad_host in (
        "",
        "evil.example:41234",
        "127.0.0.1.evil.example:41234",
        "localhost.evil.example:9000",
        "127.0.0.1",
        "127.0.0.1:0",
        "127.0.0.1:70000",
        "127.0.0.1:08080",
        "0.0.0.0:9000",
    ):
        assert not is_valid_vault_host(bad_host, bound), f"Should reject host {bad_host!r}"
        assert not is_valid_vault_origin(f"http://{bad_host}", bad_host, bound)


def test_live_vault_explicit_port_ssh_remapped_forwarding_and_oauth_copy() -> None:
    chosen_port = _pick_free_port()
    sections = build_suite_vault_sections(
        authorized_origins=[("Study Studio", "http://127.0.0.1:8080")],
        need_gemini_key=True,
        need_google_client_id=True,
    )
    url_holder: dict[str, str] = {}
    ready_ev = threading.Event()
    submitted: dict[str, str] = {}

    def _on_ready(url: str) -> None:
        url_holder["url"] = url
        ready_ev.set()

    def _on_submit(values: Mapping[str, str]) -> VaultSubmitResult:
        submitted.update(values)
        return VaultSubmitResult(ok=True, summary=("Saved cleanly.",))

    server_result: dict[str, Any] = {}

    def _run_server() -> None:
        server_result["res"] = run_secret_vault(
            title="SSH Test Vault",
            subtitle="Testing explicit port and remapped host",
            sections=sections,
            on_submit=_on_submit,
            timeout_seconds=15.0,
            open_browser=False,
            on_ready=_on_ready,
            port=chosen_port,
        )

    srv_thread = threading.Thread(target=_run_server, daemon=True)
    srv_thread.start()
    assert ready_ev.wait(timeout=5.0)

    parsed = urlparse(url_holder["url"])
    assert parsed.port == chosen_port

    def _request(method: str, path: str, headers: dict[str, str], body: str | None = None) -> tuple[int, str, dict[str, str]]:
        conn = http.client.HTTPConnection("127.0.0.1", chosen_port, timeout=5.0)
        try:
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8")
            hdrs = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, raw, hdrs
        finally:
            conn.close()

    # Non-loopback Host blocked on GET
    st, _, _ = _request("GET", parsed.path, {"Host": f"evil.example:{chosen_port}"})
    assert st == 403

    # SSH-remapped loopback Host allowed on GET
    remapped_host = "127.0.0.1:9999"
    st, html_body, hdrs = _request("GET", parsed.path, {"Host": remapped_host})
    assert st == 200
    assert "no-store" in hdrs.get("cache-control", "")
    assert 'autocomplete="off"' in html_body
    assert 'data-1p-ignore="true"' in html_body
    # OAuth copy must include concise 127.0.0.1/origin_mismatch note and NOT Testing/Publish steps
    assert "origin_mismatch" in html_body
    assert "http://127.0.0.1:&lt;port&gt;" in html_body
    assert "Test Users" not in html_body
    assert "Publish App" not in html_body

    match = _CSRF_RE.search(html_body)
    assert match is not None
    csrf = match.group(1)
    form_body = urlencode(
        {
            "_csrf": csrf,
            "gemini_api_key": "AIzaSyFakeTestKey1234567890abcdef",
            "google_oauth_client_id": "1234567890-abc.apps.googleusercontent.com",
        }
    )

    # Remapped POST without Origin rejected
    st, _, _ = _request(
        "POST",
        parsed.path,
        {"Host": remapped_host, "Content-Type": "application/x-www-form-urlencoded"},
        form_body,
    )
    assert st == 403

    # Remapped POST with mismatched Origin rejected
    st, _, _ = _request(
        "POST",
        parsed.path,
        {
            "Host": remapped_host,
            "Origin": "http://localhost:9999",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        form_body,
    )
    assert st == 403

    # Remapped POST with strictly matching Origin == http://<Host> succeeds!
    st, _, _ = _request(
        "POST",
        parsed.path,
        {
            "Host": remapped_host,
            "Origin": f"http://{remapped_host}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        form_body,
    )
    assert st == 200

    srv_thread.join(timeout=5.0)
    assert server_result["res"].ok is True
    assert submitted["google_oauth_client_id"] == "1234567890-abc.apps.googleusercontent.com"


def test_catalog_driven_optional_secret_sections_preserve_flags() -> None:
    cat = load_catalog(REPO_ROOT)

    # Legacy flags still generate tiingo, youtube, sentry sections
    legacy = build_suite_vault_sections(
        authorized_origins=[],
        need_gemini_key=False,
        need_google_client_id=False,
        need_tiingo_key=True,
        need_youtube_key=True,
        need_sentry_backend=True,
        need_sentry_frontend=True,
    )
    assert [s.section_id for s in legacy] == ["tiingo", "youtube", "sentry"]

    # Catalog-driven optional_secret_keys handles known (PUSH_API_TOKEN) and custom keys
    custom = build_suite_vault_sections(
        authorized_origins=[],
        need_gemini_key=False,
        need_google_client_id=False,
        optional_secret_keys=["PUSH_API_TOKEN", "FRED_API_KEY"],
        catalog=cat,
        app_keys=["health"],
    )
    assert [s.section_id for s in custom] == ["push", "opt_fred_api_key"]
    assert "Health Tracker" in custom[0].title
    assert custom[1].fields[0].name == "fred_api_key"
    assert custom[1].fields[0].required is False


def test_detached_vault_full_submit_lifecycle_and_zero_secret_leak(tmp_path: Path) -> None:
    root = _make_mini_toolbox(tmp_path)
    assert get_vault_status(root)["status"] == "idle"

    info = start_detached_vault(
        root,
        apps=["study", "portfolio"],
        include_tiingo=True,
        open_browser=False,
        timeout_seconds=30.0,
        skip_live_gemini_probe=True,
    )
    pid = int(info["pid"])
    try:
        assert info["status"] == "running"
        assert info["port"] > 0
        assert info["url"].startswith(f"http://127.0.0.1:{info['port']}/vault/")
        status_path = Path(info["status_file"])
        assert status_path.is_file()
        assert stat.S_IMODE(status_path.stat().st_mode) == 0o600

        # Secret URL path token must NEVER appear in status_file or get_vault_status
        url_token = info["url"].rsplit("/", 1)[-1]
        raw_status_text = status_path.read_text(encoding="utf-8")
        assert url_token not in raw_status_text
        assert "/vault/" not in raw_status_text

        live_status = get_vault_status(root)
        assert live_status["status"] == "running"
        assert live_status["pid"] == pid
        assert url_token not in json.dumps(live_status)

        # Submit via simulated SSH remapped loopback Host + matching Origin
        parsed = urlparse(info["url"])
        remapped_host = "localhost:18765"
        conn = http.client.HTTPConnection("127.0.0.1", info["port"], timeout=5.0)
        try:
            conn.request("GET", parsed.path, headers={"Host": remapped_host})
            get_resp = conn.getresponse()
            page = get_resp.read().decode("utf-8")
            assert get_resp.status == 200
            csrf_match = _CSRF_RE.search(page)
            assert csrf_match is not None

            fake_gemini = "AIzaSyFakeDetachedVaultKey1234567890"
            fake_oauth = "9876543210-detached.apps.googleusercontent.com"
            fake_tiingo = "tiingo-secret-token-value-99999"
            payload = urlencode(
                {
                    "_csrf": csrf_match.group(1),
                    "gemini_api_key": fake_gemini,
                    "google_oauth_client_id": fake_oauth,
                    "tiingo_api_key": fake_tiingo,
                }
            )
            conn.request(
                "POST",
                parsed.path,
                body=payload,
                headers={
                    "Host": remapped_host,
                    "Origin": f"http://{remapped_host}",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            post_resp = conn.getresponse()
            post_resp.read()
            assert post_resp.status == 200
        finally:
            conn.close()

        # Wait briefly for worker to record completed status and exit
        final_status: dict[str, Any] = {}
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            final_status = get_vault_status(root)
            if final_status["status"] == "completed":
                break
            time.sleep(0.05)

        assert final_status["status"] == "completed"
        assert final_status["result"]["ok"] is True
        assert final_status["result"]["summary"]

        # Verify zero secret leakage in status_file and get_vault_status output
        after_text = status_path.read_text(encoding="utf-8") + json.dumps(final_status)
        for secret_val in (url_token, fake_gemini, fake_tiingo):
            assert secret_val not in after_text

        # Verify credentials fanned out to .env (chmod 0600) with distinct APP_SECRET_KEYs
        study_env_path = root / "apps" / "study-studio" / ".env"
        port_env_path = root / "apps" / "portfolio-planner" / ".env"
        assert stat.S_IMODE(study_env_path.stat().st_mode) == 0o600
        assert stat.S_IMODE(port_env_path.stat().st_mode) == 0o600

        study_env = parse_env_file(study_env_path)
        port_env = parse_env_file(port_env_path)
        assert study_env["GEMINI_API_KEY"] == fake_gemini
        assert port_env["GEMINI_API_KEY"] == fake_gemini
        assert study_env["GOOGLE_OAUTH_CLIENT_ID"] == fake_oauth
        assert port_env["GOOGLE_OAUTH_CLIENT_ID"] == fake_oauth
        assert port_env["TIINGO_API_KEY"] == fake_tiingo
        assert "TIINGO_API_KEY" not in study_env
        assert len(study_env["APP_SECRET_KEY"]) == 64
        assert len(port_env["APP_SECRET_KEY"]) == 64
        assert study_env["APP_SECRET_KEY"] != port_env["APP_SECRET_KEY"]

        # Worker process should have exited promptly
        exited_deadline = time.monotonic() + 5.0
        while time.monotonic() < exited_deadline and _pid_is_alive(pid):
            time.sleep(0.05)
        assert not _pid_is_alive(pid)
    finally:
        if _pid_is_alive(pid):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass


def test_detached_vault_expires_cleanly_after_ttl(tmp_path: Path) -> None:
    root = _make_mini_toolbox(tmp_path)
    chosen_port = _pick_free_port()
    info = start_detached_vault(
        root,
        apps=["study"],
        port=chosen_port,
        open_browser=False,
        timeout_seconds=0.8,
        skip_live_gemini_probe=True,
    )
    pid = int(info["pid"])
    try:
        assert info["port"] == chosen_port
        assert get_vault_status(root)["status"] == "running"

        deadline = time.monotonic() + 5.0
        status: dict[str, Any] = {}
        while time.monotonic() < deadline:
            status = get_vault_status(root)
            if status["status"] == "expired":
                break
            time.sleep(0.05)

        assert status["status"] == "expired"
        assert status["result"] is None

        exit_deadline = time.monotonic() + 5.0
        while time.monotonic() < exit_deadline and _pid_is_alive(pid):
            time.sleep(0.05)
        assert not _pid_is_alive(pid)
    finally:
        if _pid_is_alive(pid):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass


def test_tmdb_optional_secret_push_hint_and_concurrent_submit_serialization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess as sp

    from suite.secret_vault import OPTIONAL_SECRET_SPECS, _is_our_vault_process

    assert "TMDB_API_KEY" in OPTIONAL_SECRET_SPECS
    assert "./setup.sh push-setup" in OPTIONAL_SECRET_SPECS["PUSH_API_TOKEN"].description
    assert "push_keygen" not in OPTIONAL_SECRET_SPECS["PUSH_API_TOKEN"].description

    cat = load_catalog(REPO_ROOT)
    secs = build_suite_vault_sections(
        authorized_origins=[],
        need_gemini_key=False,
        need_google_client_id=False,
        need_tmdb_key=True,
        catalog=cat,
        app_keys=["picks"],
    )
    assert [s.section_id for s in secs] == ["tmdb"]
    assert "Picks" in secs[0].title
    assert secs[0].fields[0].name == "tmdb_api_key"

    # Concurrent POST race protection: only ONE submission invokes on_submit; the other gets HTTP 410
    submit_count = {"n": 0}
    in_submit = threading.Event()
    release_submit = threading.Event()

    def _slow_submit(values: Mapping[str, str]) -> VaultSubmitResult:
        submit_count["n"] += 1
        in_submit.set()
        release_submit.wait(timeout=3.0)
        return VaultSubmitResult(ok=True, summary=("Saved once.",))

    url_holder: dict[str, str] = {}
    ready_ev = threading.Event()

    srv_res: dict[str, Any] = {}
    srv_thread = threading.Thread(
        target=lambda: srv_res.setdefault(
            "res",
            run_secret_vault(
                title="Race Test",
                subtitle="Concurrent POST check",
                sections=secs,
                on_submit=_slow_submit,
                timeout_seconds=10.0,
                open_browser=False,
                on_ready=lambda u: (url_holder.__setitem__("url", u), ready_ev.set()),
            ),
        ),
        daemon=True,
    )
    srv_thread.start()
    assert ready_ev.wait(timeout=5.0)
    parsed = urlparse(url_holder["url"])
    assert parsed.port is not None

    conn = http.client.HTTPConnection("127.0.0.1", parsed.port, timeout=5.0)
    conn.request("GET", parsed.path, headers={"Host": f"127.0.0.1:{parsed.port}"})
    html_body = conn.getresponse().read().decode("utf-8")
    conn.close()
    csrf = _CSRF_RE.search(html_body)
    assert csrf is not None
    form = urlencode({"_csrf": csrf.group(1), "tmdb_api_key": "tmdb-test-key-123"})

    statuses: list[int] = []

    def _post_once() -> None:
        c = http.client.HTTPConnection("127.0.0.1", parsed.port, timeout=5.0)
        try:
            c.request(
                "POST",
                parsed.path,
                body=form,
                headers={
                    "Host": f"127.0.0.1:{parsed.port}",
                    "Origin": f"http://127.0.0.1:{parsed.port}",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            r = c.getresponse()
            r.read()
            statuses.append(r.status)
        finally:
            c.close()

    t1 = threading.Thread(target=_post_once, daemon=True)
    t1.start()
    assert in_submit.wait(timeout=5.0)
    t2 = threading.Thread(target=_post_once, daemon=True)
    t2.start()
    time.sleep(0.1)
    release_submit.set()
    t1.join(timeout=5.0)
    t2.join(timeout=5.0)
    srv_thread.join(timeout=5.0)

    assert submit_count["n"] == 1
    assert sorted(statuses) == [200, 410]

    # _is_our_vault_process falls back to `ps` when /proc/<pid>/cmdline is unavailable
    monkeypatch.setattr("suite.secret_vault._pid_is_alive", lambda _pid: True)
    monkeypatch.setattr(Path, "is_file", lambda self: False if str(self).startswith("/proc/") else True)
    monkeypatch.setattr(
        "suite.secret_vault.subprocess.run",
        lambda cmd, **kw: sp.CompletedProcess(
            cmd, 0, stdout="python -m suite.secret_vault --detached-worker\n", stderr=""
        ),
    )
    assert _is_our_vault_process(12345) is True


def test_google_places_optional_secret_vault_section() -> None:
    from suite.secret_vault import OPTIONAL_SECRET_SPECS

    assert "GOOGLE_PLACES_API_KEY" in OPTIONAL_SECRET_SPECS
    cat = load_catalog(REPO_ROOT)
    secs = build_suite_vault_sections(
        authorized_origins=[],
        need_gemini_key=False,
        need_google_client_id=False,
        need_google_places_key=True,
        catalog=cat,
        app_keys=["radar"],
    )
    assert [s.section_id for s in secs] == ["google_places"]
    assert "Radar" in secs[0].title
    assert secs[0].fields[0].name == "google_places_api_key"


def test_optional_only_vault_flag_skips_gemini_and_oauth(tmp_path: Path) -> None:
    import suite.__main__ as suite_cli

    root = _make_mini_toolbox(tmp_path)
    captured: dict[str, Any] = {}

    def _fake_start_detached(root_dir: Path, **kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return {"status": "running", "url": "http://127.0.0.1:8765/vault/tok", "port": 8765}

    from unittest.mock import patch

    with patch.object(suite_cli, "start_detached_vault", side_effect=_fake_start_detached):
        rc = suite_cli.main(
            ["secrets", "start", "--app", "radar", "--include-google-places", "--optional-only", "--no-browser", "--json"],
            root_dir=root,
        )
    assert rc == 0
    assert captured["need_gemini_key"] is False
    assert captured["need_google_client_id"] is False
    assert captured["include_google_places"] is True


