"""Regression tests for Phase 1 core hardening, shared utilities, and sandbox egress."""

from __future__ import annotations

import asyncio
import base64
import json
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import toolbox_core
from toolbox_core.agent_runner import ToolboxAgentRunner, _build_api_agy_settings, _strip_model_tier
from toolbox_core.agy_json import call_agy_json
from toolbox_core.auth import install_origin_csrf_middleware
from toolbox_core.bootstrap import build_bootstrap_payload
from toolbox_core.bridges import fetch_internal_bridge, sanitize_manifest_value
from toolbox_core.csv_safe import sanitize_csv_cell, sanitize_csv_dict, sanitize_csv_row
from toolbox_core.egress_proxy import (
    SandboxEgressProxy,
    is_host_allowed,
    is_public_ip,
)
from toolbox_core.fsrs import preview_intervals, schedule_review
from toolbox_core.proposals import ProposalError, ProposalRegistry, ProposalUndoExpiredError
from toolbox_core.sandbox import StreamingProposalSanitizer, build_docker_sandbox_args
from toolbox_core.sqlite import SQLiteDatabase, init_wal_mode, sqlite_connection
from toolbox_core.testing import audit_dark_mode_google_signin
from toolbox_core.ui import mount_toolbox_ui
from toolbox_core.uploads import UploadError, save_upload_file


def test_version_and_exports() -> None:
    assert toolbox_core.__version__ == "1.0.0"
    assert hasattr(toolbox_core, "sqlite_connection")
    assert hasattr(toolbox_core, "sanitize_csv_cell")
    assert hasattr(toolbox_core, "SandboxEgressProxy")
    assert hasattr(toolbox_core, "call_agy_json")
    assert hasattr(toolbox_core, "mount_app_static")


def test_repository_transaction_and_nested_savepoints(tmp_path: Path) -> None:
    db = SQLiteDatabase(tmp_path / "items.db")
    with db._connect() as conn:
        conn.execute("CREATE TABLE items (name TEXT)")

    @db.transaction()
    def write(name: str, *, fail: bool = False) -> None:
        with db._connect() as conn:
            conn.execute("INSERT INTO items VALUES (?)", (name,))
        if fail:
            raise ValueError("rejected")

    with db.transaction():
        write("first")
        with pytest.raises(ValueError):
            write("rejected", fail=True)
        write("second")
        with sqlite_connection(db.db_path) as reader:
            assert reader.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0
    with pytest.raises(ValueError):
        with db.transaction():
            write("rolled back")
            write("also rolled back", fail=True)
    write("third")
    with db._connect() as conn:
        assert [row["name"] for row in conn.execute("SELECT * FROM items")] == ["first", "second", "third"]


def test_sqlite_helper_wal_and_closes_handle(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "app.db"
    init_wal_mode(db_path)

    with sqlite_connection(db_path) as conn:
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("INSERT INTO items (name) VALUES (?)", ("alpha",))
        raw_conn = conn

    # Connection must be closed after exiting context manager (no FD leak).
    with pytest.raises(sqlite3.ProgrammingError):
        raw_conn.execute("SELECT 1")

    # Exception rolls back cleanly and still closes connection.
    with pytest.raises(RuntimeError):
        with sqlite_connection(db_path) as conn:
            conn.execute("INSERT INTO items (name) VALUES (?)", ("rolled_back",))
            raise RuntimeError("boom")

    with sqlite_connection(db_path) as conn:
        rows = [r["name"] for r in conn.execute("SELECT name FROM items").fetchall()]
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
    assert rows == ["alpha"]
    assert str(mode).lower() == "wal"


def test_csv_formula_neutralization() -> None:
    assert sanitize_csv_cell("=HYPERLINK(\"http://evil\")") == "'=HYPERLINK(\"http://evil\")"
    assert sanitize_csv_cell("+1+2") == "'+1+2"
    assert sanitize_csv_cell("-cmd") == "'-cmd"
    assert sanitize_csv_cell("@SUM(A1)") == "'@SUM(A1)"
    assert sanitize_csv_cell("  =1+1") == "'  =1+1"
    assert sanitize_csv_cell("\t=1+1") == "'\t=1+1"
    assert sanitize_csv_cell("Normal Merchant") == "Normal Merchant"
    assert sanitize_csv_cell(-42.5) == -42.5
    assert sanitize_csv_cell(None) is None
    assert sanitize_csv_row(["=2+2", 10, "ok"]) == ["'=2+2", 10, "ok"]
    assert sanitize_csv_dict({"a": "+evil", "b": 3}) == {"a": "'+evil", "b": 3}


def test_shared_fsrs_scheduler() -> None:
    res = schedule_review(None, 3)
    assert res["state"] == "review"
    assert res["reps"] == 1
    assert res["interval_days"] >= 1.0
    previews = preview_intervals(res)
    assert set(previews.keys()) == {"1", "2", "3", "4"}


def test_shared_uploads_saves_and_rejects_bad_ext(tmp_path: Path) -> None:
    name, mime, size = save_upload_file(tmp_path, "notes.txt", b"hello world")
    assert name == "notes.txt"
    assert mime == "text/plain"
    assert size == 11
    assert (tmp_path / "uploads" / "notes.txt").read_bytes() == b"hello world"

    with pytest.raises(UploadError):
        save_upload_file(tmp_path, "shell.sh", b"#!/bin/sh")


def test_sandbox_restricted_egress_and_hardening_args(tmp_path: Path) -> None:
    cmd = build_docker_sandbox_args(
        container_name="app-run-finance-1",
        image="study-agent:latest",
        network="study_sandbox_net",
        memory="1g",
        egress_mode="restricted",
        proxy_url="http://toolbox:tok@172.31.0.1:38101",
        sandbox_bin_dir=tmp_path / "none",
    )
    assert "--memory=1g" in cmd
    assert "--memory-swap=1g" in cmd
    assert "/tmp:rw,noexec,nosuid,size=256m" in cmd
    net_idx = cmd.index("--network")
    assert cmd[net_idx + 1] == "study_sandbox_restricted_net"
    assert "--dns" not in cmd
    assert "HTTPS_PROXY=http://toolbox:tok@172.31.0.1:38101" in cmd


def test_egress_proxy_blocks_auth_non_allowlist_and_private_ips() -> None:
    from toolbox_core.egress_proxy import DEFAULT_EGRESS_ALLOW_HOSTS

    # agy subscription/OAuth eligibility + inference + Gemini API-key endpoints must all be allowlisted.
    for required_host in (
        "generativelanguage.googleapis.com",
        "cloudcode-pa.googleapis.com",
        "daily-cloudcode-pa.googleapis.com",
        "aicode.googleapis.com",
        "aicode-webchannel.googleapis.com",
        "businessaicode.googleapis.com",
        "www.googleapis.com",
        "oauth2.googleapis.com",
        "accounts.google.com",
        "antigravity.google",
    ):
        assert required_host in DEFAULT_EGRESS_ALLOW_HOSTS
    assert "play.googleapis.com" not in DEFAULT_EGRESS_ALLOW_HOSTS

    assert is_host_allowed("generativelanguage.googleapis.com", ["generativelanguage.googleapis.com"])
    assert is_host_allowed("sub.example.com", ["*.example.com"])
    assert not is_host_allowed("evil.com", ["generativelanguage.googleapis.com"])
    assert is_public_ip("8.8.8.8")
    assert not is_public_ip("127.0.0.1")
    assert not is_public_ip("169.254.169.254")
    assert not is_public_ip("10.0.0.5")
    assert not is_public_ip("::1")

    async def _exercise() -> None:
        async with SandboxEgressProxy(
            bind_host="127.0.0.1",
            port=0,
            allowed_hosts=["generativelanguage.googleapis.com", "localhost"],
            auth_token="secret-turn-token",
        ) as proxy:
            async def _send(req: bytes) -> str:
                r, w = await asyncio.open_connection("127.0.0.1", proxy.bound_port)
                w.write(req)
                await w.drain()
                resp = await r.read(4096)
                w.close()
                await w.wait_closed()
                return resp.decode("latin-1")

            # Missing auth -> 407
            r1 = await _send(b"CONNECT generativelanguage.googleapis.com:443 HTTP/1.1\r\nHost: x\r\n\r\n")
            assert "407 Proxy Authentication Required" in r1

            auth_b64 = base64.b64encode(b"toolbox:secret-turn-token").decode("ascii")
            # Non-allowlisted host -> 403
            r2 = await _send(
                f"CONNECT evil.example.com:443 HTTP/1.1\r\nProxy-Authorization: Basic {auth_b64}\r\n\r\n".encode()
            )
            assert "403 Forbidden" in r2

            # Private/loopback resolved IP even if host is allowlisted -> 403
            r3 = await _send(
                f"CONNECT localhost:443 HTTP/1.1\r\nProxy-Authorization: Basic {auth_b64}\r\n\r\n".encode()
            )
            assert "403 Forbidden" in r3

            # Cleartext HTTP GET blocked -> 403
            r4 = await _send(
                f"GET http://generativelanguage.googleapis.com/ HTTP/1.1\r\nProxy-Authorization: Basic {auth_b64}\r\n\r\n".encode()
            )
            assert "403 Forbidden" in r4

    asyncio.run(_exercise())


def test_egress_proxy_close_does_not_hang_on_stalled_connect_tunnel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import time

    async def _exercise() -> float:
        upstream_connected = asyncio.Event()
        upstream_release = asyncio.Event()

        async def _stalled_upstream(
            reader: asyncio.StreamReader,
            writer: asyncio.StreamWriter,
        ) -> None:
            upstream_connected.set()
            try:
                await upstream_release.wait()
            finally:
                writer.close()

        upstream = await asyncio.start_server(_stalled_upstream, "127.0.0.1", 0)
        upstream_addr = upstream.sockets[0].getsockname()

        async def _fake_resolve(host: str, port: int) -> tuple[str, int]:
            assert (host, port) == ("generativelanguage.googleapis.com", 443)
            return upstream_addr[0], upstream_addr[1]

        monkeypatch.setattr("toolbox_core.egress_proxy.resolve_public_target", _fake_resolve)

        proxy = SandboxEgressProxy(
            bind_host="127.0.0.1",
            port=0,
            allowed_hosts=["generativelanguage.googleapis.com"],
            auth_token="stalled-tunnel-token",
        )
        await proxy.start()

        client_reader, client_writer = await asyncio.open_connection("127.0.0.1", proxy.bound_port)
        try:
            auth_b64 = base64.b64encode(b"toolbox:stalled-tunnel-token").decode("ascii")
            client_writer.write(
                f"CONNECT generativelanguage.googleapis.com:443 HTTP/1.1\r\n"
                f"Proxy-Authorization: Basic {auth_b64}\r\n\r\n".encode()
            )
            await client_writer.drain()
            head = await asyncio.wait_for(client_reader.readuntil(b"\r\n\r\n"), timeout=2.0)
            assert b"200 Connection Established" in head
            await asyncio.wait_for(upstream_connected.wait(), timeout=2.0)

            # Tunnel is now wide open and stalled on both client & upstream ends.
            # proxy.close() MUST complete promptly rather than hanging on wait_closed().
            t0 = time.monotonic()
            await asyncio.wait_for(proxy.close(timeout=1.0), timeout=1.5)
            elapsed = time.monotonic() - t0
            assert not proxy._client_tasks
            assert not proxy._open_writers
            return elapsed
        finally:
            upstream_release.set()
            client_writer.close()
            upstream.close()
            await upstream.wait_closed()

    elapsed = asyncio.run(_exercise())
    assert elapsed < 1.0, f"SandboxEgressProxy.close() took {elapsed:.3f}s on stalled tunnel"


def test_call_agy_json_sanitizes_uid_and_removes_container_on_timeout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin_dir = tmp_path / "admin-gemini"
    admin_dir.mkdir()
    (admin_dir / "oauth_creds.json").write_text("{}", encoding="utf-8")

    killed: list[list[str]] = []

    def _fake_run(cmd: list[str], **kwargs: Any) -> Any:
        if cmd[:3] == ["docker", "rm", "-f"]:
            killed.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=kwargs.get("timeout", 1))

    monkeypatch.setattr("toolbox_core.agy_json.subprocess.run", _fake_run)

    parsed, usage, model = call_agy_json(
        app_key="learn",
        users_dir=tmp_path / "users",
        admin_gemini_dir=admin_dir,
        admin_auth_mode="antigravity",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        user_id="../../escape",
        model="gemini-helium",
        system_instruction="sys",
        user_prompt="user",
        response_schema={"type": "OBJECT", "properties": {}},
        timeout=5,
    )
    assert parsed is None
    assert usage == {}
    assert model == "gemini-helium-medium"
    assert len(killed) == 1
    assert killed[0][3].startswith("app-run-learn-json-")


def test_agent_runner_neon_tiers_extra_fences_and_kill_on_disconnect(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = _build_api_agy_settings()
    custom = cfg["customModelsConfig"]["customModels"]
    assert "gemini-4-neon-high" in custom
    assert "gemini-helium-medium" in custom
    assert _strip_model_tier("gemini-4-neon-xhigh") == ("gemini-4-neon", "HIGH")
    assert _strip_model_tier("gemini-helium-low") == ("gemini-helium", "LOW")

    san = StreamingProposalSanitizer("primary-prop", extra_fence_tags=("legacy-prop",))
    txt = 'Hello\n```legacy-prop\n{"action":"a","title":"T"}\n```\nBye'
    out = san.finalize(txt)
    assert "legacy-prop" not in out
    assert "Hello" in out and "Bye" in out

    # Disconnect mid-stream kills the container and clears active_runs.
    killed_containers: list[str] = []

    class _HangingProc:
        stdout = None
        stderr = None
        returncode = None

        def __init__(self) -> None:
            class _R:
                def __init__(self) -> None:
                    self.sent = False

                async def readline(self) -> bytes:
                    if not self.sent:
                        self.sent = True
                        return (
                            json.dumps(
                                {
                                    "event": "step_update",
                                    "step_update": {"step_type": "agent_response", "text_delta": "Hi "},
                                }
                            )
                            + "\n"
                        ).encode()
                    await asyncio.sleep(10)
                    return b""

                async def read(self, _n: int = -1) -> bytes:
                    await asyncio.sleep(10)
                    return b""

            self.stdout = _R()
            self.stderr = _R()

        async def wait(self) -> int:
            return 0

    async def _fake_exec(*cmd: str, **_kwargs: Any) -> Any:
        if cmd[:3] == ("docker", "rm", "-f"):
            killed_containers.append(cmd[3])

            class _RmProc:
                async def wait(self) -> int:
                    return 0

            return _RmProc()
        return _HangingProc()

    def _forbid_blocking_subproc_run(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("agent_runner must not call blocking subprocess.run on disconnect")

    monkeypatch.setattr("toolbox_core.agent_runner.asyncio.create_subprocess_exec", _fake_exec)
    monkeypatch.setattr(subprocess, "run", _forbid_blocking_subproc_run)

    runner = ToolboxAgentRunner(
        app_key="demo",
        gemini_api_key="AIzaFakeKey12345678901234567890",
        users_dir=tmp_path / "users",
        enable_feedback=False,
    )

    async def _disconnect_early() -> None:
        gen = runner.stream_turn(
            prompt="hello",
            scope_id="scope-1",
            user_role="member",
            workspace_dir=tmp_path / "ws",
        )
        ev1 = await anext(gen)
        assert ev1["type"] == "status"
        ev2 = await anext(gen)
        assert ev2["type"] == "text_delta"
        await gen.aclose()

    asyncio.run(_disconnect_early())
    assert not runner.is_running("scope-1")
    assert len(killed_containers) == 1


def test_csrf_fail_closed_sec_fetch_site_and_frame_header() -> None:
    app = FastAPI()
    install_origin_csrf_middleware(
        app,
        get_allowed_origins=lambda: ["https://app.example.com"],
    )

    @app.post("/api/mutate")
    def mutate() -> dict[str, bool]:
        return {"ok": True}

    client = TestClient(app)

    # Sec-Fetch-Site: cross-site is always blocked.
    r1 = client.post("/api/mutate", headers={"Sec-Fetch-Site": "cross-site"})
    assert r1.status_code == 403

    # Sibling subdomain same-site Origin not on allowed list is blocked.
    r2 = client.post(
        "/api/mutate",
        headers={"Origin": "https://artifacts.example.com", "Sec-Fetch-Site": "same-site"},
    )
    assert r2.status_code == 403

    # Proxied cookie-authenticated request lacking Origin/Referer fails closed.
    r3 = client.post(
        "/api/mutate",
        headers={"Cookie": "toolbox_session=abc", "CF-Connecting-IP": "203.0.113.10"},
    )
    assert r3.status_code == 403

    # HTTP downgrade rejected when HTTPS origin is configured.
    r4 = client.post(
        "/api/mutate",
        headers={"Origin": "http://app.example.com", "Host": "app.example.com"},
    )
    assert r4.status_code == 403

    # Valid allowed HTTPS origin succeeds and receives X-Frame-Options: DENY.
    r5 = client.post(
        "/api/mutate",
        headers={"Origin": "https://app.example.com", "Sec-Fetch-Site": "same-origin"},
    )
    assert r5.status_code == 200
    assert r5.headers["x-frame-options"] == "DENY"


def test_bootstrap_does_not_bleed_suite_admin_into_app_user(tmp_path: Path) -> None:
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / "study.json").write_text(
        json.dumps({"admins": ["pat@example.com"], "members": []}),
        encoding="utf-8",
    )
    (al_dir / "spending.json").write_text(
        json.dumps({"admins": ["owner@example.com"], "members": ["pat@example.com"]}),
        encoding="utf-8",
    )

    payload = build_bootstrap_payload(
        app_key="spending",
        user_email="pat@example.com",
        user_role="member",
        is_admin=False,
        allowlist_dir=al_dir,
        base_domain="example.com",
    )
    assert payload["suite"]["is_admin"] is True
    assert payload["user"]["role"] == "member"
    assert payload["user"]["is_admin"] is False


def test_bridge_blocks_non_loopback_and_preserves_token_counts() -> None:
    assert fetch_internal_bridge("https://evil.example.com/internal/context", "secret") is None
    sanitized = sanitize_manifest_value(
        {"max_tokens": 4096, "token_count": 120, "api_token": "secret", "email": "a@b.com"}
    )
    assert sanitized["max_tokens"] == 4096
    assert sanitized["token_count"] == 120
    assert "api_token" not in sanitized
    assert "email" not in sanitized


def test_proposals_fail_closed_undo_and_dict_type_validation() -> None:
    reg = ProposalRegistry(app_key="demo", undo_window_seconds=10.0)
    reg.register(
        "set_goal",
        {
            "type": "object",
            "required": ["count"],
            "properties": {
                "count": {"type": "integer"},
                "mode": {"type": "string", "enum": ["a", "b"]},
            },
        },
        "Set goal",
        lambda p: {"summary": f"count={p['count']}", "undo_payload": {"prev": 0}},
        undo_fn=lambda _u: {"summary": "reverted"},
    )
    with pytest.raises(ProposalError) as exc1:
        reg.apply_one({"action": "set_goal", "payload": {"count": "not-an-int"}})
    assert exc1.value.status_code == 422

    with pytest.raises(ProposalError) as exc2:
        reg.apply_one({"action": "set_goal", "payload": {"count": 3, "mode": "bad"}})
    assert exc2.value.status_code == 422

    # Missing applied_at fails closed instead of allowing infinite undo.
    with pytest.raises(ProposalUndoExpiredError):
        reg.undo_applied(
            {
                "action": "set_goal",
                "title": "Set Goal",
                "status": "applied",
                "undo_payload": {"prev": 0},
                "applied_at": None,
            }
        )


def test_ui_head_routes_and_dark_mode_audit_no_false_pass(tmp_path: Path) -> None:
    app = FastAPI()
    ver = mount_toolbox_ui(app)
    client = TestClient(app)
    r_head = client.head(f"/_toolbox/ui/v/{ver}/base.css")
    assert r_head.status_code == 200
    assert r_head.content == b""

    # Custom broken renderButton() must NOT auto-pass just because HTML references /_toolbox/ui/.
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text(
        '<link rel="stylesheet" href="/_toolbox/ui/base.css">',
        encoding="utf-8",
    )
    (static_dir / "app.js").write_text(
        "google.accounts.id.renderButton(el, { theme: 'outline' });",
        encoding="utf-8",
    )
    violations = audit_dark_mode_google_signin(static_dir)
    assert any("filled_black" in v or "prefers-color-scheme" in v for v in violations)


def test_extract_structured_json_with_usage_captures_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    from toolbox_core.gemini_extract import extract_structured_json_with_usage

    class _FakeResp:
        ok = True
        status_code = 200

        def json(self) -> dict[str, Any]:
            return {
                "candidates": [{"content": {"parts": [{"text": '{"name": "Vitamin D"}'}]}}],
                "usageMetadata": {
                    "promptTokenCount": 42,
                    "candidatesTokenCount": 18,
                    "totalTokenCount": 60,
                },
            }

    monkeypatch.setattr("toolbox_core.gemini_extract.requests.post", lambda *_a, **_kw: _FakeResp())
    parsed, usage = extract_structured_json_with_usage(
        api_key="test-key",
        system_prompt="extract",
        response_schema={"type": "OBJECT", "properties": {"name": {"type": "STRING"}}},
        text="Vitamin D3 2000 IU",
    )
    assert parsed == {"name": "Vitamin D"}
    assert usage == {
        "input_tokens": 42,
        "output_tokens": 18,
        "cached_tokens": 0,
        "total_tokens": 60,
    }


def test_prepare_isolated_oauth_dir_migrates_single_legacy_conversation(tmp_path: Path) -> None:
    from toolbox_core.sandbox import prepare_isolated_oauth_dir

    src = tmp_path / "src-gemini"
    src_cli = src / "antigravity-cli"
    (src_cli / "conversations").mkdir(parents=True)
    (src_cli / "brain" / "conv-abc-123").mkdir(parents=True)
    (src_cli / "annotations").mkdir(parents=True)
    (src_cli / "antigravity-oauth-token-unified").write_text("tok", encoding="utf-8")

    # Create two real SQLite conversation DBs + summary DB; only conv-abc-123 should migrate.
    for cid in ("conv-abc-123", "conv-other-999"):
        c = sqlite3.connect(str(src_cli / "conversations" / f"{cid}.db"))
        c.execute("CREATE TABLE steps (id INTEGER PRIMARY KEY, body TEXT)")
        c.execute("INSERT INTO steps VALUES (1, ?)", (f"data-{cid}",))
        c.commit()
        c.close()

    (src_cli / "brain" / "conv-abc-123" / "notes.md").write_text("trig notes", encoding="utf-8")
    (src_cli / "annotations" / "conv-abc-123.pb").write_bytes(b"ann-1")
    (src_cli / "annotations" / "conv-other-999.pb").write_bytes(b"ann-2")

    sconn = sqlite3.connect(str(src_cli / "conversation_summaries.db"))
    sconn.execute("CREATE TABLE conversation_summaries (conversation_id TEXT PRIMARY KEY, title TEXT)")
    sconn.execute("INSERT INTO conversation_summaries VALUES ('conv-abc-123', 'Trig')")
    sconn.execute("INSERT INTO conversation_summaries VALUES ('conv-other-999', 'Other')")
    sconn.commit()
    sconn.close()

    dst = tmp_path / "isolated"
    prepare_isolated_oauth_dir(src, dst, conversation_id="conv-abc-123")

    dst_cli = dst / "antigravity-cli"
    assert (dst_cli / "conversations" / "conv-abc-123.db").is_file()
    assert not (dst_cli / "conversations" / "conv-other-999.db").exists()
    assert (dst_cli / "brain" / "conv-abc-123" / "notes.md").read_text(encoding="utf-8") == "trig notes"
    assert (dst_cli / "annotations" / "conv-abc-123.pb").read_bytes() == b"ann-1"
    assert not (dst_cli / "annotations" / "conv-other-999.pb").exists()

    dconn = sqlite3.connect(str(dst_cli / "conversation_summaries.db"))
    rows = dconn.execute("SELECT conversation_id, title FROM conversation_summaries").fetchall()
    dconn.close()
    assert rows == [("conv-abc-123", "Trig")]

    # Path-traversal conversation IDs are ignored safely.
    dst2 = tmp_path / "isolated-bad"
    prepare_isolated_oauth_dir(src, dst2, conversation_id="../escape")
    assert not (dst2 / "antigravity-cli" / "conversations").exists()


def test_format_recovery_transcript_and_not_found_detection() -> None:
    from toolbox_core.agent_runner import (
        format_recovery_transcript,
        is_conversation_not_found_error,
    )

    assert is_conversation_not_found_error('conversation "65efea30-334b-42f1-939e-c300b209979d" not found')
    assert is_conversation_not_found_error("error: conversation abc123 not found")
    assert not is_conversation_not_found_error("rate limit exceeded")

    study_transcript = format_recovery_transcript(
        [
            {"user_prompt": "Explain SOH-CAH-TOA", "response_md": "Sine is opposite over hypotenuse.", "status": "SUCCESS"},
            {"user_prompt": "Followup", "response_md": "", "status": "ERROR"},
        ]
    )
    assert "Explain SOH-CAH-TOA" in study_transcript
    assert "Sine is opposite over hypotenuse." in study_transcript
    assert "Followup" not in study_transcript

    advisor_transcript = format_recovery_transcript(
        [
            {"role": "user", "content": "Review my budget"},
            {"role": "assistant", "content": "Dining is up 12%."},
            {"role": "assistant", "content": 'conversation "old-id" not found'},
        ]
    )
    assert "Review my budget" in advisor_transcript
    assert "Dining is up 12%." in advisor_transcript
    assert "old-id" not in advisor_transcript


def test_agent_runner_retries_fresh_session_when_conversation_not_found(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "custom_prompt.md").write_text("Always be concise.", encoding="utf-8")

    runner = ToolboxAgentRunner(
        app_key="study",
        backend="docker",
        enable_feedback=False,
        inject_custom_prompt=True,
        write_manifest=False,
        admin_auth_mode="api_key",
        gemini_api_key="test-key",
        data_dir=data_dir,
        users_dir=tmp_path / "users",
    )

    seen_cmds: list[list[str]] = []

    async def _fake_stream_docker(*, cmd: list[str], **_kwargs: Any):
        seen_cmds.append(list(cmd))
        if "--conversation" in cmd:
            yield {
                "kind": "result",
                "conversation_id": "stale-conv-123",
                "response": "",
                "usage": {},
                "error": 'conversation "stale-conv-123" not found',
            }
            yield {
                "kind": "process_exit",
                "returncode": 1,
                "stderr": 'error: conversation "stale-conv-123" not found',
            }
            return
        yield {"kind": "init", "conversation_id": "fresh-conv-456", "model": "gemini-4-neon-high"}
        yield {"kind": "text", "text": "Here is a SOH-CAH-TOA problem!"}
        yield {
            "kind": "result",
            "conversation_id": "fresh-conv-456",
            "response": "Here is a SOH-CAH-TOA problem!",
            "usage": {"input_tokens": 100, "output_tokens": 25},
            "error": "",
        }
        yield {"kind": "process_exit", "returncode": 0, "stderr": ""}

    runner._stream_docker_backend = _fake_stream_docker  # type: ignore[method-assign]
    fallback_called = False

    def _fallback() -> str:
        nonlocal fallback_called
        fallback_called = True
        return "[Recovered context]\n\nGive me a SOH-CAH-TOA problem!"

    async def _run() -> list[dict[str, Any]]:
        return [
            ev
            async for ev in runner.stream_turn(
                prompt="Give me a SOH-CAH-TOA problem!",
                scope_id="topic-1",
                user_id="u1",
                user_role="member",
                workspace_dir=ws,
                conversation_id="stale-conv-123",
                model="gemini-4-neon-high",
                fallback_prompt=_fallback,
            )
        ]

    events = asyncio.run(_run())
    assert fallback_called is True
    assert len(seen_cmds) == 2
    assert "--conversation" in seen_cmds[0]
    assert "--conversation" not in seen_cmds[1]
    retry_prompt = seen_cmds[1][seen_cmds[1].index("-p") + 1]
    assert "[Recovered context]" in retry_prompt
    assert "Always be concise." in retry_prompt

    done_events = [e for e in events if e.get("type") == "done"]
    assert len(done_events) == 1
    assert done_events[0]["conversation_id"] == "fresh-conv-456"
    assert done_events[0]["conversation_reset"] is True
    assert done_events[0]["content"] == "Here is a SOH-CAH-TOA problem!"
    assert not any(e.get("type") == "error" for e in events)


def test_agent_runner_does_not_retry_on_unrelated_errors(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    runner = ToolboxAgentRunner(
        app_key="study",
        backend="docker",
        enable_feedback=False,
        write_manifest=False,
        admin_auth_mode="api_key",
        gemini_api_key="test-key",
        users_dir=tmp_path / "users",
    )
    calls = 0

    async def _fake_stream_docker(*, cmd: list[str], **_kwargs: Any):
        nonlocal calls
        calls += 1
        yield {"kind": "result", "conversation_id": "conv-1", "response": "", "usage": {}, "error": "quota exceeded"}
        yield {"kind": "process_exit", "returncode": 1, "stderr": "quota exceeded"}

    runner._stream_docker_backend = _fake_stream_docker  # type: ignore[method-assign]

    async def _run() -> list[dict[str, Any]]:
        return [
            ev
            async for ev in runner.stream_turn(
                prompt="hello",
                scope_id="topic-1",
                user_id="u1",
                user_role="member",
                workspace_dir=ws,
                conversation_id="conv-1",
            )
        ]

    events = asyncio.run(_run())
    assert calls == 1
    assert any(e.get("type") == "error" and "quota exceeded" in e.get("error", "") for e in events)


def test_agent_runner_risk_tiered_egress_allow_hosts_and_actionable_startup_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import errno
    import sys as sys_mod

    from toolbox_core.agent_runner import SwarmItemSpec
    from toolbox_core.egress_proxy import DEFAULT_EGRESS_ALLOW_HOSTS

    for var in (
        "TOOLBOX_SANDBOX_EGRESS",
        "SPENDING_SANDBOX_EGRESS",
        "GIVING_SANDBOX_EGRESS",
        "TOOLBOX_EGRESS_ALLOW_HOSTS",
        "GIVING_EGRESS_ALLOW_HOSTS",
    ):
        monkeypatch.delenv(var, raising=False)

    monkeypatch.setattr(sys_mod, "platform", "linux")
    monkeypatch.setenv("TOOLBOX_EGRESS_ALLOW_HOSTS", "global.example.com")
    monkeypatch.setenv("GIVING_EGRESS_ALLOW_HOSTS", "projects.propublica.org, www.givewell.org")

    giving_runner = ToolboxAgentRunner(
        app_key="giving",
        backend="docker",
        enable_feedback=False,
        write_manifest=False,
        admin_auth_mode="api_key",
        gemini_api_key="test-key",
        users_dir=tmp_path / "users",
        extra_egress_hosts=("extra.example.org",),
    )
    assert giving_runner.sandbox_egress == "restricted"
    assert DEFAULT_EGRESS_ALLOW_HOSTS.issubset(giving_runner.egress_allow_hosts)
    assert "global.example.com" in giving_runner.egress_allow_hosts
    assert "projects.propublica.org" in giving_runner.egress_allow_hosts
    assert "www.givewell.org" in giving_runner.egress_allow_hosts
    assert "extra.example.org" in giving_runner.egress_allow_hosts

    learn_runner = ToolboxAgentRunner(
        app_key="learn",
        backend="docker",
        enable_feedback=False,
        write_manifest=False,
        admin_auth_mode="api_key",
        gemini_api_key="test-key",
        users_dir=tmp_path / "users",
    )
    assert learn_runner.sandbox_egress == "open"

    # 1. Proxy start failure with EADDRNOTAVAIL (wrapped as SandboxEgressProxy.start does) -> actionable error.
    seen_allowed_hosts: list[frozenset[str]] = []

    class _FailBindProxy:
        def __init__(self, allowed_hosts: Any) -> None:
            seen_allowed_hosts.append(frozenset(allowed_hosts or ()))

        async def start(self) -> str:
            raise OSError(
                f"No free egress proxy port in 38100-38199: "
                f"[Errno {errno.EADDRNOTAVAIL}] Cannot assign requested address"
            )

        async def close(self) -> None:
            return None

    monkeypatch.setattr(
        "toolbox_core.agent_runner.SandboxEgressProxy.for_sandbox",
        classmethod(lambda cls, *, allowed_hosts=None: _FailBindProxy(allowed_hosts)),
    )

    ws = tmp_path / "ws"
    ws.mkdir()

    async def _run_bind_fail() -> list[dict[str, Any]]:
        return [
            ev
            async for ev in giving_runner.stream_turn(
                prompt="audit",
                scope_id="bind-fail",
                user_id="u1",
                user_role="member",
                workspace_dir=ws,
            )
        ]

    bind_events = asyncio.run(_run_bind_fail())
    err_ev = next(e for e in bind_events if e.get("type") == "error")
    assert "study_sandbox_restricted_net" in err_ev["error"]
    assert "sudo ./host/setup-firewall.sh" in err_ev["error"]
    assert "TOOLBOX_SANDBOX_EGRESS=open" in err_ev["error"]
    assert seen_allowed_hosts and "projects.propublica.org" in seen_allowed_hosts[0]

    # Oneshot also surfaces the actionable error on EADDRNOTAVAIL.
    with pytest.raises(RuntimeError, match="sudo ./host/setup-firewall.sh"):
        asyncio.run(
            giving_runner.run_managed_docker_oneshot(
                scope_id="oneshot-bind-fail",
                container_name="app-run-giving-fail",
                user_id="u1",
                user_role="member",
                workspace_dir=ws,
                prompt="parse",
            )
        )

    # Swarm also surfaces the actionable error on EADDRNOTAVAIL.
    async def _run_swarm_bind_fail() -> list[dict[str, Any]]:
        return [
            ev
            async for ev in giving_runner.run_managed_swarm(
                swarm_key="sw-fail",
                items=["a"],
                max_workers=1,
                build_item_spec=lambda i, _x: SwarmItemSpec(
                    container_name=f"c-{i}",
                    workspace_dir=ws,
                    prompt="p",
                    user_id="u1",
                    user_role="member",
                    scope_id="s1",
                ),
            )
        ]

    swarm_events = asyncio.run(_run_swarm_bind_fail())
    assert any(
        e.get("type") == "error" and "sudo ./host/setup-firewall.sh" in str(e.get("error", ""))
        for e in swarm_events
    )

    # 2. Missing Docker restricted network stderr -> actionable error naming setup-firewall.sh.
    class _OkProxy:
        async def start(self) -> str:
            return "http://toolbox:tok@172.31.0.1:38100"

        async def close(self) -> None:
            return None

    monkeypatch.setattr(
        "toolbox_core.agent_runner.SandboxEgressProxy.for_sandbox",
        classmethod(lambda cls, *, allowed_hosts=None: _OkProxy()),
    )

    async def _fake_missing_net(*, cmd: list[str], **_kwargs: Any):
        assert cmd[cmd.index("--network") + 1] == "study_sandbox_restricted_net"
        assert "--read-only" in cmd
        yield {
            "kind": "process_exit",
            "returncode": 125,
            "stderr": "docker: Error response from daemon: network study_sandbox_restricted_net not found.",
        }

    giving_runner._stream_docker_backend = _fake_missing_net  # type: ignore[method-assign]

    async def _run_missing_net() -> list[dict[str, Any]]:
        return [
            ev
            async for ev in giving_runner.stream_turn(
                prompt="audit",
                scope_id="missing-net",
                user_id="u1",
                user_role="member",
                workspace_dir=ws,
            )
        ]

    net_events = asyncio.run(_run_missing_net())
    net_err = next(e for e in net_events if e.get("type") == "error")
    assert "study_sandbox_restricted_net" in net_err["error"]
    assert "sudo ./host/setup-firewall.sh" in net_err["error"]
    assert "TOOLBOX_SANDBOX_EGRESS=open" in net_err["error"]

    # 3. EADDRINUSE (port exhaustion) is NOT misreported as a missing firewall.
    class _InUseProxy:
        async def start(self) -> str:
            raise OSError(errno.EADDRINUSE, "Address already in use")

        async def close(self) -> None:
            return None

    monkeypatch.setattr(
        "toolbox_core.agent_runner.SandboxEgressProxy.for_sandbox",
        classmethod(lambda cls, *, allowed_hosts=None: _InUseProxy()),
    )
    inuse_events = asyncio.run(_run_bind_fail())
    inuse_err = next(e for e in inuse_events if e.get("type") == "error")
    assert "Address already in use" in inuse_err["error"]
    assert "setup-firewall.sh" not in inuse_err["error"]


def test_giving_planner_prompt_prefers_builtin_web_search() -> None:
    from toolbox_core.config import find_monorepo_root

    root = find_monorepo_root(Path(__file__))
    assert root is not None
    prompts_text = (root / "apps" / "giving-planner" / "app" / "prompts.py").read_text(encoding="utf-8")
    assert "You have outbound web access" not in prompts_text
    assert "search_web" in prompts_text
    assert "/workspace/organizations_990.json" in prompts_text
