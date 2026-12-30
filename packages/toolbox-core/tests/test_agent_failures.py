"""The sandbox must support subscription traffic and reject interrupted answers."""

from __future__ import annotations

import asyncio
import base64
import json
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from toolbox_core.agent_runner import SwarmItemSpec, ToolboxAgentRunner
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

    async def fake_backend(*, cmd: list[str], **_kwargs: Any):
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
    class _Response:
        is_success = True
        status_code = 200

        async def __aenter__(self) -> _Response:
            return self

        async def __aexit__(self, *_args: Any) -> None:
            return None

        async def aiter_lines(self) -> Any:
            yield 'data: {"candidates":[{"content":{"parts":[{"text":"Partial"}]}}]}'
            if end is not None:
                yield f"data: {json.dumps(end)}"

    class _Client:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _Client:
            return self

        async def __aexit__(self, *_args: Any) -> None:
            return None

        def stream(self, *_args: Any, **_kwargs: Any) -> _Response:
            return _Response()

    monkeypatch.setattr("toolbox_core.agent_runner.httpx.AsyncClient", _Client)
    runner = ToolboxAgentRunner(backend="gemini_api", gemini_api_key="test-key", enable_feedback=False)

    async def run() -> list[dict[str, Any]]:
        async with asyncio.timeout(5):
            return [event async for event in runner.stream_turn(prompt="hello", scope_id="one")]

    events = asyncio.run(run())
    assert [event["type"] for event in events][-2:] == ["text_delta", "error"]


def test_direct_api_httpx_streaming_cancel_aborts_immediately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream_started = asyncio.Event()
    stream_closed = asyncio.Event()

    class _StalledResponse:
        is_success = True
        status_code = 200

        async def __aenter__(self) -> _StalledResponse:
            return self

        async def __aexit__(self, *_args: Any) -> None:
            stream_closed.set()

        async def aiter_lines(self) -> Any:
            yield 'data: {"candidates":[{"content":{"parts":[{"text":"First chunk"}]}}]}'
            stream_started.set()
            await asyncio.sleep(120)

    class _StalledClient:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _StalledClient:
            return self

        async def __aexit__(self, *_args: Any) -> None:
            return None

        def stream(self, *_args: Any, **_kwargs: Any) -> _StalledResponse:
            return _StalledResponse()

    monkeypatch.setattr("toolbox_core.agent_runner.httpx.AsyncClient", _StalledClient)
    runner = ToolboxAgentRunner(
        backend="gemini_api",
        gemini_api_key="test-key",
        enable_feedback=False,
        gemini_api_timeout=120.0,
    )

    async def _run() -> tuple[list[dict[str, Any]], float]:
        events: list[dict[str, Any]] = []

        async def _consume() -> None:
            async for ev in runner.stream_turn(prompt="hello", scope_id="cancel-httpx"):
                events.append(ev)

        task = asyncio.create_task(_consume())
        await asyncio.wait_for(stream_started.wait(), timeout=2.0)
        t0 = time.monotonic()
        assert await runner.cancel("cancel-httpx") is True
        await asyncio.wait_for(task, timeout=1.0)
        elapsed = time.monotonic() - t0
        return events, elapsed

    events, elapsed = asyncio.run(_run())
    assert elapsed < 0.25, f"Cancel took too long ({elapsed:.3f}s)"
    assert stream_closed.is_set()
    assert not runner.is_running("cancel-httpx")
    assert events[-1]["type"] == "status"
    assert events[-1]["status"] == "cancelled"
    assert events[-1]["cancelled"] is True


def test_stream_docker_backend_early_close_reaps_proc_and_stderr_task(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events_log: list[str] = []

    class _FakeProc:
        def __init__(self) -> None:
            self.returncode: int | None = None
            self._terminated = asyncio.Event()
            self._sent_first = False

            class _Stdout:
                def __init__(self, owner: _FakeProc) -> None:
                    self._owner = owner

                async def readline(self) -> bytes:
                    if not self._owner._sent_first:
                        self._owner._sent_first = True
                        return (
                            json.dumps(
                                {
                                    "event": "step_update",
                                    "step_update": {"step_type": "agent_response", "text_delta": "hi"},
                                }
                            )
                            + "\n"
                        ).encode()
                    await asyncio.sleep(60)
                    return b""

            class _Stderr:
                async def read(self, _n: int = -1) -> bytes:
                    try:
                        await asyncio.sleep(60)
                        return b""
                    except asyncio.CancelledError:
                        events_log.append("stderr_cancelled")
                        raise

            self.stdout = _Stdout(self)
            self.stderr = _Stderr()

        def terminate(self) -> None:
            events_log.append("proc_terminated")
            self.returncode = -15
            self._terminated.set()

        async def wait(self) -> int:
            await self._terminated.wait()
            events_log.append("proc_reaped")
            return self.returncode or 0

    async def _fake_exec(*cmd: str, **_kwargs: Any) -> Any:
        if cmd[:3] == ("docker", "rm", "-f"):
            events_log.append(f"docker_rm:{cmd[3]}")

            class _RmProc:
                async def wait(self) -> int:
                    return 0

            return _RmProc()
        return _FakeProc()

    monkeypatch.setattr("toolbox_core.agent_runner.asyncio.create_subprocess_exec", _fake_exec)
    runner = ToolboxAgentRunner(app_key="demo", enable_feedback=False)

    async def _exercise() -> None:
        gen: Any = runner._stream_docker_backend(
            cmd=["docker", "run", "--rm", "--name", "app-run-demo-1", "img"],
            container_name="app-run-demo-1",
        )
        first = await anext(gen)
        assert first == {"kind": "text", "text": "hi"}
        await gen.aclose()

    asyncio.run(_exercise())
    assert "docker_rm:app-run-demo-1" in events_log
    assert "proc_terminated" in events_log
    assert "proc_reaped" in events_log
    assert "stderr_cancelled" in events_log
    assert events_log.index("docker_rm:app-run-demo-1") < events_log.index("proc_reaped")


def test_stream_turn_offloads_sync_workspace_docker_cmd_and_feedback_to_threads(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loop_thread_id: int = 0
    seen_threads: dict[str, int] = {}

    class _FakeFeedbackMod:
        def create_turn_feedback_dir(self) -> Path:
            seen_threads["create_feedback"] = threading.get_ident()
            fb = tmp_path / "fb"
            fb.mkdir(exist_ok=True)
            return fb

        def append_feedback_instructions(self, prompt: str, **_kwargs: Any) -> str:
            return prompt

        def ingest_turn_feedback(self, _fb_dir: Path, **_kwargs: Any) -> int:
            seen_threads["ingest_feedback"] = threading.get_ident()
            return 0

    runner = ToolboxAgentRunner(
        app_key="demo",
        backend="docker",
        sandbox_egress="open",
        gemini_api_key="test-key",
        users_dir=tmp_path / "users",
        feedback_module=_FakeFeedbackMod(),
    )

    real_prepare = runner.prepare_workspace
    real_build = runner.build_docker_cmd

    def _spy_prepare(*args: Any, **kwargs: Any) -> Path:
        seen_threads["prepare_workspace"] = threading.get_ident()
        return real_prepare(*args, **kwargs)

    def _spy_build(*args: Any, **kwargs: Any) -> tuple[list[str], Path | None, str]:
        seen_threads["build_docker_cmd"] = threading.get_ident()
        return real_build(*args, **kwargs)

    async def _fake_stream(*, cmd: list[str], **_kwargs: Any) -> Any:
        yield {"kind": "text", "text": "Done"}
        yield {"kind": "process_exit", "returncode": 0, "stderr": ""}

    monkeypatch.setattr(runner, "prepare_workspace", _spy_prepare)
    monkeypatch.setattr(runner, "build_docker_cmd", _spy_build)
    runner._stream_docker_backend = _fake_stream  # type: ignore[method-assign]

    async def _run() -> list[dict[str, Any]]:
        nonlocal loop_thread_id
        loop_thread_id = threading.get_ident()
        return [
            ev
            async for ev in runner.stream_turn(
                prompt="hi",
                scope_id="thread-offload",
                user_role="member",
                workspace_dir=tmp_path / "ws",
            )
        ]

    events = asyncio.run(_run())
    assert events[-1]["type"] == "done"
    for label in ("create_feedback", "prepare_workspace", "build_docker_cmd", "ingest_feedback"):
        assert label in seen_threads
        assert seen_threads[label] != loop_thread_id, f"{label} ran on the asyncio event loop thread"


def test_managed_oneshot_and_swarm_strict_teardown_order_and_restricted_proxy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TOOLBOX_EGRESS_PROXY_BIND", "127.0.0.1")

    runner = ToolboxAgentRunner(
        app_key="demo",
        backend="docker",
        sandbox_egress="restricted",
        gemini_api_key="test-key",
        users_dir=tmp_path / "users",
        enable_feedback=False,
    )

    order_log: list[str] = []
    seen_env_files: list[Path] = []
    seen_cmds: list[list[str]] = []

    real_rmtree = shutil.rmtree

    def _spy_rmtree(path: Any, ignore_errors: bool = False) -> None:
        order_log.append(f"rmtree:{Path(path).name}")
        real_rmtree(path, ignore_errors=ignore_errors)

    class _HangingProc:
        def __init__(self, tag: str) -> None:
            self._tag = tag
            self.returncode: int | None = None
            self._done = asyncio.Event()
            self._emitted = False

            class _Stdout:
                def __init__(self, owner: _HangingProc) -> None:
                    self._owner = owner

                async def readline(self) -> bytes:
                    if not self._owner._emitted:
                        self._owner._emitted = True
                        return (
                            json.dumps(
                                {
                                    "event": "step_update",
                                    "step_update": {"step_type": "agent_response", "text_delta": "working"},
                                }
                            )
                            + "\n"
                        ).encode()
                    await asyncio.sleep(60)
                    return b""

            class _Stderr:
                async def read(self, _n: int = -1) -> bytes:
                    try:
                        await asyncio.sleep(60)
                        return b""
                    except asyncio.CancelledError:
                        order_log.append(f"stderr_cancelled:{tag}")
                        raise

            self.stdout = _Stdout(self)
            self.stderr = _Stderr()

        def terminate(self) -> None:
            self.returncode = -15
            self._done.set()

        async def wait(self) -> int:
            await self._done.wait()
            order_log.append(f"proc_reaped:{self._tag}")
            return self.returncode or 0

    started_evt: asyncio.Event | None = None

    async def _fake_exec(*cmd: str, **_kwargs: Any) -> Any:
        if cmd[:3] == ("docker", "rm", "-f"):
            order_log.append(f"docker_rm:{cmd[3]}")

            class _RmProc:
                async def wait(self) -> int:
                    return 0

            return _RmProc()
        seen_cmds.append(list(cmd))
        env_path = Path(cmd[cmd.index("--env-file") + 1])
        seen_env_files.append(env_path)
        env_values = dict(line.split("=", 1) for line in env_path.read_text().splitlines())
        assert "HTTPS_PROXY" in env_values
        assert env_values["HTTPS_PROXY"] not in " ".join(cmd)
        assert cmd[cmd.index("--network") + 1] == "study_sandbox_restricted_net"
        if started_evt is not None:
            started_evt.set()
        cname = cmd[cmd.index("--name") + 1]
        return _HangingProc(cname)

    monkeypatch.setattr("toolbox_core.agent_runner.asyncio.create_subprocess_exec", _fake_exec)
    monkeypatch.setattr("toolbox_core.agent_runner.shutil.rmtree", _spy_rmtree)

    # 1. Test oneshot cancellation teardown order
    oneshot_dir = tmp_path / "oneshot-job"
    (oneshot_dir / "workspace").mkdir(parents=True)

    async def _cancel_oneshot() -> None:
        nonlocal started_evt
        started_evt = asyncio.Event()
        task = asyncio.create_task(
            runner.run_managed_docker_oneshot(
                scope_id="oneshot:j1",
                container_name="app-run-demo-oneshot-1",
                user_id="u1",
                user_role="member",
                workspace_dir=oneshot_dir / "workspace",
                prompt="parse",
                cleanup_dir=oneshot_dir,
            )
        )
        await asyncio.wait_for(started_evt.wait(), timeout=2.0)
        assert runner.is_running("oneshot:j1")
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_cancel_oneshot())
    assert not runner.is_running("oneshot:j1")
    assert not oneshot_dir.exists()
    assert not seen_env_files[0].exists()
    assert order_log.index("docker_rm:app-run-demo-oneshot-1") < order_log.index("rmtree:oneshot-job")
    assert order_log.index("proc_reaped:app-run-demo-oneshot-1") < order_log.index("rmtree:oneshot-job")
    assert order_log.index("stderr_cancelled:app-run-demo-oneshot-1") < order_log.index("rmtree:oneshot-job")

    # 2. Test swarm early SSE disconnect teardown order
    order_log.clear()
    swarm_dir = tmp_path / "swarm-job"

    async def _disconnect_swarm() -> None:
        nonlocal started_evt
        started_evt = asyncio.Event()
        gen: Any = runner.run_managed_swarm(
            swarm_key="u1",
            items=[["m1"], ["m2"]],
            max_workers=2,
            build_item_spec=lambda idx, _item: SwarmItemSpec(
                container_name=f"app-run-demo-swarm-{idx}",
                workspace_dir=swarm_dir / f"chunk-{idx}" / "workspace",
                prompt="classify",
                user_id="u1",
                user_role="member",
                scope_id="advisor:u1",
                start_event={"type": "chunk_start", "chunk_index": idx},
            ),
            job_root=swarm_dir,
            start_event={"type": "swarm_start"},
        )
        ev0 = await anext(gen)
        assert ev0["type"] == "swarm_start"
        ev1 = await anext(gen)
        assert ev1["type"] == "chunk_start"
        await asyncio.wait_for(started_evt.wait(), timeout=2.0)
        await gen.aclose()

    asyncio.run(_disconnect_swarm())
    assert "u1" not in runner._active_swarms
    assert not swarm_dir.exists()
    assert all(not p.exists() for p in seen_env_files)
    rmtree_idx = order_log.index("rmtree:swarm-job")
    assert any(item.startswith("docker_rm:app-run-demo-swarm-") for item in order_log[:rmtree_idx])
    assert any(item.startswith("proc_reaped:app-run-demo-swarm-") for item in order_log[:rmtree_idx])


def test_managed_oneshot_and_swarm_cancel_mid_slow_build_docker_cmd_waits_before_rmtree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cancelling while an OS thread is inside build_docker_cmd must wait for that thread before rmtree."""
    monkeypatch.setenv("TOOLBOX_EGRESS_PROXY_BIND", "127.0.0.1")

    runner = ToolboxAgentRunner(
        app_key="demo",
        backend="docker",
        sandbox_egress="restricted",
        gemini_api_key="test-key",
        users_dir=tmp_path / "users",
        enable_feedback=False,
    )

    real_build = runner.build_docker_cmd
    real_rmtree = shutil.rmtree
    order: list[str] = []
    created_envs: list[Path] = []

    def _spy_rmtree(path: Any, ignore_errors: bool = False) -> None:
        order.append(f"rmtree:{Path(path).name}")
        real_rmtree(path, ignore_errors=ignore_errors)

    monkeypatch.setattr("toolbox_core.agent_runner.shutil.rmtree", _spy_rmtree)

    # 1. Oneshot cancelled mid-build_docker_cmd
    oneshot_in_build = threading.Event()

    def _slow_oneshot_build(*args: Any, **kwargs: Any) -> tuple[list[str], Path | None, str]:
        oneshot_in_build.set()
        time.sleep(0.15)
        cmd, env_path, auth = real_build(*args, **kwargs)
        if env_path is not None:
            created_envs.append(env_path)
        order.append("build_done:oneshot")
        return cmd, env_path, auth

    monkeypatch.setattr(runner, "build_docker_cmd", _slow_oneshot_build)
    oneshot_dir = tmp_path / "oneshot-slow"

    async def _run_slow_oneshot() -> None:
        task = asyncio.create_task(
            runner.run_managed_docker_oneshot(
                scope_id="oneshot:slow",
                container_name="app-run-demo-slow-1",
                user_id="u1",
                user_role="member",
                workspace_dir=oneshot_dir / "workspace",
                isolate_gemini_dir=oneshot_dir / "gemini",
                prompt="parse",
                cleanup_dir=oneshot_dir,
            )
        )
        await asyncio.to_thread(oneshot_in_build.wait, 2.0)
        assert oneshot_in_build.is_set()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_run_slow_oneshot())
    assert not oneshot_dir.exists()
    assert len(created_envs) == 1 and not created_envs[0].exists()
    assert not runner.is_running("oneshot:slow")
    assert order.index("build_done:oneshot") < order.index("rmtree:oneshot-slow")

    # 2. Swarm disconnected while chunk-0 runs and chunk-1 is mid-build_docker_cmd
    order.clear()
    created_envs.clear()
    chunk1_in_build = threading.Event()
    chunk0_started: asyncio.Event | None = None

    def _slow_swarm_build(*args: Any, **kwargs: Any) -> tuple[list[str], Path | None, str]:
        cname = str(kwargs.get("container_name") or "")
        if cname.endswith("-1"):
            chunk1_in_build.set()
            time.sleep(0.15)
        cmd, env_path, auth = real_build(*args, **kwargs)
        if env_path is not None:
            created_envs.append(env_path)
        order.append(f"build_done:{cname}")
        return cmd, env_path, auth

    class _HangingProc:
        def __init__(self, cname: str) -> None:
            self._cname = cname
            self.returncode: int | None = None
            self._done = asyncio.Event()

            class _Stdout:
                async def readline(self) -> bytes:
                    if chunk0_started is not None:
                        chunk0_started.set()
                    await asyncio.sleep(60)
                    return b""

            class _Stderr:
                async def read(self, _n: int = -1) -> bytes:
                    await asyncio.sleep(60)
                    return b""

            self.stdout = _Stdout()
            self.stderr = _Stderr()

        def terminate(self) -> None:
            self.returncode = -15
            self._done.set()

        async def wait(self) -> int:
            await self._done.wait()
            order.append(f"proc_reaped:{self._cname}")
            return self.returncode or 0

    async def _fake_exec(*cmd: str, **_kwargs: Any) -> Any:
        if cmd[:3] == ("docker", "rm", "-f"):
            order.append(f"docker_rm:{cmd[3]}")

            class _RmProc:
                async def wait(self) -> int:
                    return 0

            return _RmProc()
        return _HangingProc(cmd[cmd.index("--name") + 1])

    monkeypatch.setattr(runner, "build_docker_cmd", _slow_swarm_build)
    monkeypatch.setattr("toolbox_core.agent_runner.asyncio.create_subprocess_exec", _fake_exec)
    swarm_dir = tmp_path / "swarm-slow"

    async def _run_slow_swarm() -> None:
        nonlocal chunk0_started
        chunk0_started = asyncio.Event()
        gen: Any = runner.run_managed_swarm(
            swarm_key="u_slow",
            items=[["a"], ["b"]],
            max_workers=2,
            build_item_spec=lambda idx, _item: SwarmItemSpec(
                container_name=f"app-run-demo-slow-{idx}",
                workspace_dir=swarm_dir / f"chunk-{idx}" / "workspace",
                isolate_gemini_dir=swarm_dir / f"chunk-{idx}" / "gemini",
                prompt="classify",
                user_id="u_slow",
                user_role="member",
                scope_id="advisor:u_slow",
                start_event={"type": "chunk_start", "chunk_index": idx},
            ),
            job_root=swarm_dir,
            start_event={"type": "swarm_start"},
        )
        assert (await anext(gen))["type"] == "swarm_start"
        assert (await anext(gen))["type"] == "chunk_start"
        await asyncio.wait_for(chunk0_started.wait(), timeout=2.0)
        await asyncio.to_thread(chunk1_in_build.wait, 2.0)
        assert chunk1_in_build.is_set()
        await gen.aclose()

    asyncio.run(_run_slow_swarm())
    assert "u_slow" not in runner._active_swarms
    assert not swarm_dir.exists()
    assert len(created_envs) == 2 and all(not p.exists() for p in created_envs)
    rmtree_idx = order.index("rmtree:swarm-slow")
    assert order.index("build_done:app-run-demo-slow-1") < rmtree_idx
    assert order.index("docker_rm:app-run-demo-slow-0") < rmtree_idx
    assert order.index("proc_reaped:app-run-demo-slow-0") < rmtree_idx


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
