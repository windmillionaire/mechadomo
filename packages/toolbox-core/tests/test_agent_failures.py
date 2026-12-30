"""The sandbox must support subscription traffic and reject interrupted answers."""

from __future__ import annotations

import asyncio
import base64
import json
import socket
import subprocess
from contextlib import nullcontext
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.agy_json import call_agy_json
from toolbox_core.egress_proxy import DEFAULT_PROXY_PORT_END, DEFAULT_PROXY_PORT_START


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        ({"kind": "error", "error": "connection lost"}, "connection lost"),
        ({"kind": "result", "error": "interrupted", "response": "partial"}, "interrupted"),
        ({"kind": "process_exit", "returncode": 1, "stderr": "exit failure"}, "exit failure"),
    ],
)
def test_interrupted_turn_does_not_publish_actions_or_done(
    tmp_path: Path, failure: dict[str, Any], reason: str,
) -> None:
    runner = ToolboxAgentRunner(
        app_key="sample",
        backend="docker",
        sandbox_egress="open",
        enable_feedback=False,
        write_manifest=False,
        admin_auth_mode="api_key",
        gemini_api_key="test-key",
        proposal_fence_tag="proposal",
        users_dir=tmp_path / "users",
    )

    async def fake_backend(*, cmd: list[str]):
        yield {"kind": "text", "text": "Part of the answer\n"}
        yield {"kind": "text", "text": '```proposal\n{"action":"write","title":"Write"}\n```\n'}
        yield failure

    runner._stream_docker_backend = fake_backend  # type: ignore[method-assign]

    async def run() -> list[dict[str, Any]]:
        return [
            event
            async for event in runner.stream_turn(
                prompt="hello", scope_id="one", user_id="member", user_role="member", workspace_dir=tmp_path / "ws",
            )
        ]

    events = asyncio.run(run())
    assert any(event["type"] == "text_delta" for event in events)
    assert not any(event["type"] in {"done", "proposals"} for event in events)
    assert events[-1]["type"] == "error"
    assert events[-1]["error"] == reason
    assert not runner.is_running("one")


@pytest.mark.parametrize(
    "end", [None, {"error": {"message": "interrupted"}}, {"candidates": [{"finishReason": "MAX_TOKENS"}]}]
)
def test_direct_api_stream_error_after_delta(monkeypatch: pytest.MonkeyPatch, end: dict[str, Any] | None) -> None:
    class Response:
        ok = True

        def iter_lines(self, **kwargs: Any):
            yield 'data: {"candidates":[{"content":{"parts":[{"text":"Partial"}]}}]}'
            if end is not None:
                yield f"data: {json.dumps(end)}"

    monkeypatch.setattr("toolbox_core.agent_runner.requests.post", lambda *a, **kw: nullcontext(Response()))
    runner = ToolboxAgentRunner(backend="gemini_api", gemini_api_key="test-key", enable_feedback=False)

    async def run() -> list[dict[str, Any]]:
        async with asyncio.timeout(5):
            return [event async for event in runner.stream_turn(prompt="hello", scope_id="one")]

    events = asyncio.run(run())
    assert [event["type"] for event in events][-2:] == ["text_delta", "error"]


@pytest.mark.parametrize("outcome", ["success", "timeout", "nonzero", "error"])
def test_one_shot_restricted_proxy_connect_and_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str,
) -> None:
    """Run the actual proxy. Replace only Docker and resolution to a simulated upstream."""
    admin = tmp_path / "admin"
    admin.mkdir()
    (admin / "oauth_creds.json").write_text("{}")
    monkeypatch.setenv("TOOLBOX_SANDBOX_EGRESS", " Restricted ")
    monkeypatch.setenv("TOOLBOX_SANDBOX_RESTRICTED_NETWORK", "internal-test")
    monkeypatch.setenv("TOOLBOX_EGRESS_PROXY_BIND", "127.0.0.1")
    addresses: list[tuple[str, int]] = []
    env_files: list[Path] = []
    removed: list[str] = []

    async def resolve(host: str, port: int) -> tuple[str, int]:
        assert (host, port) == ("generativelanguage.googleapis.com", 443)

        async def respond(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            async with server:
                if await reader.readline() == b"hello\n":
                    writer.write(b'{"served":true}\n')
                    await writer.drain()
                writer.close()

        server = await asyncio.start_server(respond, "127.0.0.1", 0)
        return server.sockets[0].getsockname()

    def docker(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[:3] == ["docker", "rm", "-f"]:
            removed.append(cmd[3])
            return subprocess.CompletedProcess(cmd, 0, "", "")
        assert cmd[:2] == ["docker", "run"]
        assert cmd[cmd.index("--network") + 1] == "internal-test"
        assert "--dns" not in cmd
        env = Path(cmd[cmd.index("--env-file") + 1])
        env_files.append(env)
        assert env.stat().st_mode & 0o777 == 0o600
        values = dict(line.split("=", 1) for line in env.read_text().splitlines())
        assert values["HTTPS_PROXY"] == values["HTTP_PROXY"] == values["http_proxy"] == values["https_proxy"]
        assert values["HTTPS_PROXY"] not in " ".join(cmd)
        url = urlsplit(values["HTTPS_PROXY"])
        assert url.hostname == "127.0.0.1" and url.port
        assert DEFAULT_PROXY_PORT_START <= url.port <= DEFAULT_PROXY_PORT_END
        addresses.append((url.hostname, url.port))
        auth = base64.b64encode(f"{url.username}:{url.password}".encode()).decode()
        with socket.create_connection(addresses[-1], timeout=3) as client:
            client.sendall(
                f"CONNECT generativelanguage.googleapis.com:443 HTTP/1.1\r\nProxy-Authorization: Basic {auth}\r\n\r\n".encode()
            )
            with client.makefile("rb") as stream:
                assert stream.readline().startswith(b"HTTP/1.1 200")
                assert stream.readline() == b"\r\n"
                client.sendall(b"hello\n")
                answer = stream.readline().decode()
        assert json.loads(answer) == {"served": True}
        if outcome == "timeout":
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        payload = {"response": answer, "status": "ERROR" if outcome == "error" else "OK"}
        stdout = json.dumps({"event": "result", "result": payload})
        return subprocess.CompletedProcess(cmd, 1 if outcome == "nonzero" else 0, stdout, "")

    monkeypatch.setattr("toolbox_core.egress_proxy.resolve_public_target", resolve)
    monkeypatch.setattr("toolbox_core.agy_json.subprocess.run", docker)
    result, _, _ = call_agy_json(
        app_key="sample", users_dir=tmp_path / "users", admin_gemini_dir=admin, admin_auth_mode="antigravity",
        agent_image="sample", sandbox_network="open-test", user_id="member", model="gemini-helium",
        system_instruction="sys", user_prompt="user", response_schema={"type": "OBJECT"}, timeout=5,
    )
    assert result == ({"served": True} if outcome == "success" else None)
    assert bool(removed) == (outcome != "success")
    assert len(env_files) == 1 and not env_files[0].exists()
    with pytest.raises(OSError):
        socket.create_connection(addresses[0], timeout=1)


def test_agy_json_proxy_env_created_atomically_with_os_open_0600(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os

    admin = tmp_path / "admin"
    admin.mkdir()
    (admin / "oauth_creds.json").write_text("{}")
    monkeypatch.setenv("TOOLBOX_SANDBOX_EGRESS", "restricted")
    monkeypatch.setenv("TOOLBOX_EGRESS_PROXY_BIND", "127.0.0.1")

    observed_opens: list[tuple[str, int, int]] = []
    observed_fchmods: list[int] = []
    real_open = os.open
    real_fchmod = os.fchmod

    def _spy_open(path: Any, flags: int, mode: int = 0o777, *args: Any, **kwargs: Any) -> int:
        observed_opens.append((str(path), flags, mode))
        return real_open(path, flags, mode, *args, **kwargs)

    def _spy_fchmod(fd: int, mode: int) -> None:
        observed_fchmods.append(mode)
        real_fchmod(fd, mode)

    def _forbid_path_chmod(self: Path, mode: int, *, follow_symlinks: bool = True) -> None:
        if self.name == "proxy.env":
            raise AssertionError("proxy.env must use atomic os.open+os.fchmod, not Path.chmod")

    def _fake_docker(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[:3] == ["docker", "rm", "-f"]:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        env_path = Path(cmd[cmd.index("--env-file") + 1])
        assert env_path.stat().st_mode & 0o777 == 0o600
        stdout = json.dumps({"event": "result", "result": {"response": '{"ok": true}', "status": "OK"}})
        return subprocess.CompletedProcess(cmd, 0, stdout, "")

    monkeypatch.setattr("toolbox_core.sandbox.os.open", _spy_open)
    monkeypatch.setattr("toolbox_core.sandbox.os.fchmod", _spy_fchmod)
    monkeypatch.setattr(Path, "chmod", _forbid_path_chmod)
    monkeypatch.setattr("toolbox_core.agy_json.subprocess.run", _fake_docker)

    parsed, _, _ = call_agy_json(
        app_key="sample",
        users_dir=tmp_path / "users",
        admin_gemini_dir=admin,
        admin_auth_mode="antigravity",
        agent_image="sample",
        sandbox_network="open-test",
        user_id="member",
        model="gemini-helium",
        system_instruction="sys",
        user_prompt="user",
        response_schema={"type": "OBJECT"},
        timeout=5,
    )
    assert parsed == {"ok": True}
    proxy_opens = [(p, f, m) for (p, f, m) in observed_opens if p.endswith("proxy.env")]
    assert len(proxy_opens) == 1
    _, flags, mode = proxy_opens[0]
    assert (flags & (os.O_WRONLY | os.O_CREAT | os.O_EXCL)) == (os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    assert mode == 0o600
    assert 0o600 in observed_fchmods
