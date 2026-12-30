"""Tests for SpendingAgentRunner managed categorization swarm lifecycle and restricted egress."""

from __future__ import annotations

import asyncio
import json
import shutil
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from app.agent_runner import DockerAgyRunner, SpendingAgentRunner
from app.config import Settings


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        spending_origin="http://testserver",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="",
        app_secret_key="test-secret-key-1234567890abcdef",
        admin_emails=frozenset({"alice@example.com"}),
        member_emails=frozenset({"bob@example.com"}),
        gemini_api_key="test-gemini-key-123456",
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-high",
        admin_default_effort="high",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "gemini-admin",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email="alice@example.com",
        allowlist_file=None,
        categorize_chunk_size=1,
        categorize_max_workers=2,
    )


def test_categorize_swarm_restricted_egress_proxy_and_sse_shapes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TOOLBOX_SANDBOX_EGRESS", "restricted")
    monkeypatch.setenv("TOOLBOX_EGRESS_PROXY_BIND", "127.0.0.1")

    assert DockerAgyRunner is SpendingAgentRunner
    runner = SpendingAgentRunner(_make_settings(tmp_path))
    assert runner.sandbox_egress == "restricted"

    observed_proxy_urls: list[str] = []
    observed_env_files: list[Path] = []
    observed_networks: list[str] = []

    async def _fake_exec(*cmd: str, **_kwargs: Any) -> Any:
        assert cmd[:2] == ("docker", "run")
        observed_networks.append(cmd[cmd.index("--network") + 1])
        env_path = Path(cmd[cmd.index("--env-file") + 1])
        observed_env_files.append(env_path)
        assert env_path.stat().st_mode & 0o777 == 0o600
        env_map = dict(line.split("=", 1) for line in env_path.read_text(encoding="utf-8").splitlines())
        assert "HTTPS_PROXY" in env_map
        assert env_map["HTTPS_PROXY"] not in " ".join(cmd)
        observed_proxy_urls.append(env_map["HTTPS_PROXY"])

        cname = cmd[cmd.index("--name") + 1]
        idx = int(cname.rsplit("-", 1)[-1])
        mkey = f"MERCHANT_{idx}"
        payload_json = json.dumps(
            [
                {
                    "merchant_key": mkey,
                    "clean_name": f"Clean Merchant {idx}",
                    "flow_kind": "expense",
                    "category_slug": "dining",
                    "entity_scope": "personal",
                    "rule_pattern": mkey,
                    "save_rule": True,
                    "confidence": "high",
                    "reason": "Web lookup",
                }
            ]
        )
        lines = [
            (
                json.dumps(
                    {
                        "event": "step_update",
                        "step_update": {
                            "step_type": "tool",
                            "step_index": 0,
                            "state": "DONE",
                            "tool_info": {"name": "search_web", "parameters": {"query": mkey}},
                        },
                    }
                )
                + "\n"
            ).encode(),
            (
                json.dumps(
                    {
                        "event": "result",
                        "result": {
                            "status": "SUCCESS",
                            "response": f"```json\n{payload_json}\n```",
                            "usage": {"input_tokens": 50, "output_tokens": 20, "cache_read_tokens": 5},
                        },
                    }
                )
                + "\n"
            ).encode(),
        ]

        class _Reader:
            def __init__(self, data: list[bytes]) -> None:
                self._data = list(data)

            async def readline(self) -> bytes:
                return self._data.pop(0) if self._data else b""

            async def read(self, _n: int = -1) -> bytes:
                return b""

        class _Proc:
            stdout = _Reader(lines)
            stderr = _Reader([])
            returncode = 0

            async def wait(self) -> int:
                return 0

        return _Proc()

    monkeypatch.setattr("toolbox_core.agent_runner.asyncio.create_subprocess_exec", _fake_exec)

    groups = [
        {
            "merchant_key": "MERCHANT_0",
            "current_name": "MERCHANT 0",
            "sample_description": "MERCHANT 0 SAN FRANCISCO",
            "entity_scope": "personal",
            "tx_count": 2,
            "total_usd": 45.0,
        },
        {
            "merchant_key": "MERCHANT_1",
            "current_name": "MERCHANT 1",
            "sample_description": "MERCHANT 1 AUSTIN",
            "entity_scope": "personal",
            "tx_count": 1,
            "total_usd": 19.0,
        },
    ]
    categories = [{"slug": "dining", "name": "Dining", "entity_scope": "personal"}]

    async def _collect() -> list[dict[str, Any]]:
        return [
            ev
            async for ev in runner.run_categorize_swarm(
                job_id="job_ok",
                user_id="usr_1",
                user_role="member",
                merchant_groups=groups,
                categories=categories,
            )
        ]

    events = asyncio.run(_collect())
    types = [ev["type"] for ev in events]
    assert types[0] == "swarm_start"
    assert types.count("chunk_start") == 2
    assert types.count("chunk_step") == 2
    assert types.count("chunk_done") == 2
    assert types[-1] == "done"

    # Both chunks shared one restricted egress proxy and cleaned up temp env files & job_root.
    assert observed_networks == ["study_sandbox_restricted_net", "study_sandbox_restricted_net"]
    assert len(observed_proxy_urls) == 2
    assert observed_proxy_urls[0] == observed_proxy_urls[1]
    assert all(not p.exists() for p in observed_env_files)
    assert not (runner.settings.user_jobs_dir("usr_1") / "job_ok").exists()

    done_ev = events[-1]
    assert len(done_ev["suggestions"]) == 2
    assert done_ev["errors"] == []
    assert done_ev["usage"] == {"input_tokens": 100, "output_tokens": 40, "cached_tokens": 10}


def test_categorize_swarm_early_sse_disconnect_kills_and_reaps_before_rmtree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TOOLBOX_SANDBOX_EGRESS", "restricted")
    monkeypatch.setenv("TOOLBOX_EGRESS_PROXY_BIND", "127.0.0.1")

    runner = SpendingAgentRunner(_make_settings(tmp_path))
    order: list[str] = []
    started = asyncio.Event()
    real_rmtree = shutil.rmtree

    def _spy_rmtree(path: Any, ignore_errors: bool = False) -> None:
        order.append(f"rmtree:{Path(path).name}")
        real_rmtree(path, ignore_errors=ignore_errors)

    class _StalledProc:
        def __init__(self, cname: str) -> None:
            self._cname = cname
            self.returncode: int | None = None
            self._done = asyncio.Event()

            class _Stdout:
                async def readline(self) -> bytes:
                    started.set()
                    await asyncio.sleep(60)
                    return b""

            class _Stderr:
                async def read(self, _n: int = -1) -> bytes:
                    try:
                        await asyncio.sleep(60)
                        return b""
                    except asyncio.CancelledError:
                        order.append(f"stderr_cancelled:{cname}")
                        raise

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
        cname = cmd[cmd.index("--name") + 1]
        return _StalledProc(cname)

    monkeypatch.setattr("toolbox_core.agent_runner.asyncio.create_subprocess_exec", _fake_exec)
    monkeypatch.setattr("toolbox_core.agent_runner.shutil.rmtree", _spy_rmtree)

    groups = [
        {
            "merchant_key": f"M_{i}",
            "current_name": f"M {i}",
            "sample_description": f"M {i}",
            "entity_scope": "personal",
            "tx_count": 1,
            "total_usd": 10.0,
        }
        for i in range(2)
    ]

    async def _disconnect() -> None:
        gen: Any = runner.run_categorize_swarm(
            job_id="job_disc",
            user_id="usr_disc",
            user_role="member",
            merchant_groups=groups,
            categories=[{"slug": "dining", "name": "Dining", "entity_scope": "personal"}],
        )
        ev0 = await anext(gen)
        assert ev0["type"] == "swarm_start"
        ev1 = await anext(gen)
        assert ev1["type"] == "chunk_start"
        await asyncio.wait_for(started.wait(), timeout=2.0)
        await gen.aclose()
        # Cleanup must finish synchronously inside gen.aclose() (not deferred to loop shutdown).
        assert "usr_disc" not in runner._active_swarms
        assert not (runner.settings.user_jobs_dir("usr_disc") / "job_disc").exists()

    asyncio.run(_disconnect())
    assert "usr_disc" not in runner._active_swarms
    assert not (runner.settings.user_jobs_dir("usr_disc") / "job_disc").exists()
    rmtree_idx = order.index("rmtree:job_disc")
    assert any(item.startswith("docker_rm:app-run-spending-cat-job_disc-") for item in order[:rmtree_idx])
    assert any(item.startswith("proc_reaped:app-run-spending-cat-job_disc-") for item in order[:rmtree_idx])
    assert any(item.startswith("stderr_cancelled:app-run-spending-cat-job_disc-") for item in order[:rmtree_idx])


def test_categorize_swarm_disconnect_mid_slow_build_waits_for_thread_before_rmtree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Disconnecting while a sibling worker's OS thread is still inside build_docker_cmd must not recreate job_root."""
    monkeypatch.setenv("TOOLBOX_SANDBOX_EGRESS", "restricted")
    monkeypatch.setenv("TOOLBOX_EGRESS_PROXY_BIND", "127.0.0.1")

    runner = SpendingAgentRunner(_make_settings(tmp_path))
    order: list[str] = []
    created_envs: list[Path] = []
    chunk1_in_build = threading.Event()
    chunk0_started: asyncio.Event | None = None
    real_build = runner.build_docker_cmd
    real_rmtree = shutil.rmtree

    def _spy_rmtree(path: Any, ignore_errors: bool = False) -> None:
        order.append(f"rmtree:{Path(path).name}")
        real_rmtree(path, ignore_errors=ignore_errors)

    def _slow_build(*args: Any, **kwargs: Any) -> tuple[list[str], Path | None, str]:
        cname = str(kwargs.get("container_name") or "")
        if cname.endswith("-1"):
            chunk1_in_build.set()
            time.sleep(0.15)
        cmd, env_path, auth = real_build(*args, **kwargs)
        if env_path is not None:
            created_envs.append(env_path)
        order.append(f"build_done:{cname}")
        return cmd, env_path, auth

    class _StalledProc:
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
        return _StalledProc(cmd[cmd.index("--name") + 1])

    monkeypatch.setattr(runner, "build_docker_cmd", _slow_build)
    monkeypatch.setattr("toolbox_core.agent_runner.asyncio.create_subprocess_exec", _fake_exec)
    monkeypatch.setattr("toolbox_core.agent_runner.shutil.rmtree", _spy_rmtree)

    groups = [
        {
            "merchant_key": f"SLOW_{i}",
            "current_name": f"SLOW {i}",
            "sample_description": f"SLOW {i}",
            "entity_scope": "personal",
            "tx_count": 1,
            "total_usd": 12.0,
        }
        for i in range(2)
    ]

    async def _disconnect() -> None:
        nonlocal chunk0_started
        chunk0_started = asyncio.Event()
        gen: Any = runner.run_categorize_swarm(
            job_id="job_slow",
            user_id="usr_slow",
            user_role="member",
            merchant_groups=groups,
            categories=[{"slug": "dining", "name": "Dining", "entity_scope": "personal"}],
        )
        assert (await anext(gen))["type"] == "swarm_start"
        assert (await anext(gen))["type"] == "chunk_start"
        await asyncio.wait_for(chunk0_started.wait(), timeout=2.0)
        await asyncio.to_thread(chunk1_in_build.wait, 2.0)
        assert chunk1_in_build.is_set()
        await gen.aclose()
        # Cleanup must finish synchronously inside gen.aclose(), strictly after chunk-1's OS thread exits.
        assert "usr_slow" not in runner._active_swarms
        assert not (runner.settings.user_jobs_dir("usr_slow") / "job_slow").exists()

    asyncio.run(_disconnect())
    assert "usr_slow" not in runner._active_swarms
    assert not (runner.settings.user_jobs_dir("usr_slow") / "job_slow").exists()
    assert len(created_envs) == 2 and all(not p.exists() for p in created_envs)
    rmtree_idx = order.index("rmtree:job_slow")
    assert order.index("build_done:app-run-spending-cat-job_slow-1") < rmtree_idx
    assert order.index("docker_rm:app-run-spending-cat-job_slow-0") < rmtree_idx
    assert order.index("proc_reaped:app-run-spending-cat-job_slow-0") < rmtree_idx
