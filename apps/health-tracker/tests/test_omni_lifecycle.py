"""Tests for HealthAgentRunner managed Omni-Log container lifecycle and restricted egress."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from conftest import make_settings

from app.agent_runner import DockerAgyRunner, HealthAgentRunner


def test_omni_parse_restricted_egress_proxy_and_workspace_purge(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TOOLBOX_SANDBOX_EGRESS", "restricted")
    monkeypatch.setenv("TOOLBOX_EGRESS_PROXY_BIND", "127.0.0.1")

    assert DockerAgyRunner is HealthAgentRunner
    runner = HealthAgentRunner(make_settings(tmp_path))
    assert runner.sandbox_egress == "restricted"

    observed: dict[str, Any] = {}

    async def _fake_exec(*cmd: str, **_kwargs: Any) -> Any:
        assert cmd[:2] == ("docker", "run")
        observed["network"] = cmd[cmd.index("--network") + 1]
        env_path = Path(cmd[cmd.index("--env-file") + 1])
        observed["env_path"] = env_path
        assert env_path.stat().st_mode & 0o777 == 0o600
        env_map = dict(line.split("=", 1) for line in env_path.read_text(encoding="utf-8").splitlines())
        assert "HTTPS_PROXY" in env_map
        assert env_map["HTTPS_PROXY"] not in " ".join(cmd)
        observed["proxy_url"] = env_map["HTTPS_PROXY"]

        # Verify staged screenshot exists inside workspace while container runs
        ws_mount = next(a for a in cmd if a.endswith(":/workspace"))
        ws_host = Path(ws_mount.split(":", 1)[0])
        observed["staged_screenshot"] = (ws_host / "upload.png").read_bytes()

        payload = {
            "entries": [{"entry_type": "meal", "title": "Greek Yogurt", "metrics": {"kcal": 220}}],
            "vitals": [],
            "med_events": [],
            "labs": [],
            "summary": "Logged yogurt.",
        }
        lines = [
            (
                json.dumps(
                    {
                        "event": "result",
                        "result": {
                            "status": "SUCCESS",
                            "response": f"```json\n{json.dumps(payload)}\n```",
                            "usage": {"input_tokens": 90, "output_tokens": 35, "cache_read_tokens": 10},
                        },
                    }
                )
                + "\n"
            ).encode()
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

    res = asyncio.run(
        runner.run_omni_parse(
            job_id="bat_restricted",
            user_id="usr_1",
            user_role="member",
            prompt="Extract health items.",
            image_bytes=b"\x89PNG\r\n\x1a\nprivate-medical-screenshot",
            image_filename="upload.png",
        )
    )
    assert res["ok"] is True
    assert res["parsed"]["entries"][0]["title"] == "Greek Yogurt"
    assert res["usage"] == {"input_tokens": 90, "output_tokens": 35, "cached_tokens": 10}
    assert observed["network"] == "study_sandbox_restricted_net"
    assert observed["proxy_url"].startswith("http://toolbox:")
    assert observed["staged_screenshot"] == b"\x89PNG\r\n\x1a\nprivate-medical-screenshot"
    assert not observed["env_path"].exists()
    assert not (runner.settings.user_parse_dir("usr_1") / "bat_restricted").exists()
    assert not runner.is_running("oneshot:bat_restricted")


def test_omni_parse_cancel_kills_container_and_reaps_proc_before_rmtree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TOOLBOX_SANDBOX_EGRESS", "restricted")
    monkeypatch.setenv("TOOLBOX_EGRESS_PROXY_BIND", "127.0.0.1")

    runner = HealthAgentRunner(make_settings(tmp_path))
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

    env_files: list[Path] = []

    async def _fake_exec(*cmd: str, **_kwargs: Any) -> Any:
        if cmd[:3] == ("docker", "rm", "-f"):
            order.append(f"docker_rm:{cmd[3]}")

            class _RmProc:
                async def wait(self) -> int:
                    return 0

            return _RmProc()
        env_files.append(Path(cmd[cmd.index("--env-file") + 1]))
        cname = cmd[cmd.index("--name") + 1]
        return _StalledProc(cname)

    monkeypatch.setattr("toolbox_core.agent_runner.asyncio.create_subprocess_exec", _fake_exec)
    monkeypatch.setattr("toolbox_core.agent_runner.shutil.rmtree", _spy_rmtree)

    async def _cancel_parse() -> None:
        task = asyncio.create_task(
            runner.run_omni_parse(
                job_id="bat_cancel",
                user_id="usr_c",
                user_role="member",
                prompt="Extract.",
                image_bytes=b"\x89PNG\r\n\x1a\nsecret",
                image_filename="upload.png",
            )
        )
        await asyncio.wait_for(started.wait(), timeout=2.0)
        assert runner.is_running("oneshot:bat_cancel")
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_cancel_parse())
    assert not runner.is_running("oneshot:bat_cancel")
    assert all(not p.exists() for p in env_files)
    assert not (runner.settings.user_parse_dir("usr_c") / "bat_cancel").exists()
    rmtree_idx = order.index("rmtree:bat_cancel")
    assert order.index("docker_rm:app-run-health-parse-bat_cancel") < rmtree_idx
    assert order.index("proc_reaped:app-run-health-parse-bat_cancel") < rmtree_idx
    assert order.index("stderr_cancelled:app-run-health-parse-bat_cancel") < rmtree_idx
