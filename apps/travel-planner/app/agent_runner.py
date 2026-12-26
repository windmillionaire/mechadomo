from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from app.config import Settings
from toolbox_core.sandbox import (
    build_docker_sandbox_args,
    load_suite_feedback,
    prepare_isolated_oauth_dir,
    summarize_tool_step,
)

_summarize_tool_step = summarize_tool_step


class DockerAgyRunner:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._active_containers: dict[str, dict[str, Any]] = {}

    def is_running(self, trip_id: str) -> bool:
        return trip_id in self._active_containers

    def active_turn_info(self, trip_id: str) -> dict[str, Any] | None:
        info = self._active_containers.get(trip_id)
        if not info:
            return None
        return {
            "turn_id": info["turn_id"],
            "user_email": info["user_email"],
            "user_name": info["user_name"],
        }

    async def cancel(self, trip_id: str) -> bool:
        info = self._active_containers.get(trip_id)
        if not info:
            return False
        proc = await asyncio.create_subprocess_exec(
            "docker", "kill", info["container"],
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await proc.wait()
        return True

    def auth_mode_for_role(self, user_role: str) -> str:
        if user_role == "admin" and self.settings.admin_auth_mode != "api_key":
            return "subscription"
        return "api_key"

    def _build_docker_cmd(
        self,
        *,
        container_name: str,
        user_id: str,
        user_role: str,
        trip_id: str,
        trip_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
        feedback_dir: Path | None = None,
    ) -> tuple[list[str], Path | None]:
        env_file_path: Path | None = None
        use_admin_oauth = self.auth_mode_for_role(user_role) == "subscription"
        if use_admin_oauth:
            src_gemini_dir = self.settings.admin_gemini_dir
            src_gemini_dir.mkdir(parents=True, exist_ok=True)
            gemini_dir = self.settings.users_dir / user_id / "gemini-state" / "admin-oauth" / trip_id
            prepare_isolated_oauth_dir(src_gemini_dir, gemini_dir)
            agy_settings: dict[str, Any] = {
                "showThinking": True,
                "disableSlashCommands": True,
            }
        else:
            if not self.settings.gemini_api_key:
                raise RuntimeError("GEMINI_API_KEY is not configured on the server.")
            gemini_dir = self.settings.users_dir / user_id / "gemini-state"
            gemini_dir.mkdir(parents=True, exist_ok=True)
            agy_settings = {
                "modelProvider": "gemini",
                "showThinking": True,
                "disableSlashCommands": True,
                "customModelsConfig": {
                    "customModels": {
                        f"gemini-helium-{tier}": {
                            "modelName": "gemini-api://gemini-helium",
                            "label": f"gemini-helium-{tier}",
                        }
                        for tier in ("low", "medium", "high", "xhigh")
                    }
                },
            }
            fd, tmp_name = tempfile.mkstemp(prefix="travel-env-", suffix=".env")
            env_file_path = Path(tmp_name)
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(f"GEMINI_API_KEY={self.settings.gemini_api_key}\n")

        mounts: list[tuple[Path, str]] = [
            (trip_dir, "/workspace"),
            (gemini_dir, "/home/student/.gemini"),
        ]
        if feedback_dir is not None:
            mounts.append((feedback_dir, "/feedback"))

        cmd = build_docker_sandbox_args(
            container_name=container_name,
            image=self.settings.agent_image,
            network=self.settings.sandbox_network,
            memory="2g",
            cpus="1.5",
            pids_limit=256,
            mounts=mounts,
            env_file=env_file_path,
        )
        cmd.extend([
            "agy",
            "-p", prompt,
            "--output-format", "stream-json",
            "--dangerously-skip-permissions",
            "--disable-slash-commands",
            "--print-timeout", "10m",
            "--settings", json.dumps(agy_settings),
        ])
        if conversation_id:
            cmd.extend(["--conversation", conversation_id])
        if model:
            cmd.extend(["--model", model])
        is_api_helium = (not use_admin_oauth) and model.startswith("gemini-helium-")
        has_tier_suffix = model.endswith(("-low", "-medium", "-high", "-xhigh"))
        if is_api_helium and has_tier_suffix:
            cmd.extend(["--effort", model.rsplit("-", 1)[-1]])
        elif effort and not has_tier_suffix:
            cmd.extend(["--effort", effort])

        return cmd, env_file_path

    async def run_turn(
        self,
        *,
        turn_id: str,
        user_id: str,
        user_email: str,
        user_name: str,
        user_role: str,
        trip_id: str,
        trip_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
        active_tab: str = "",
    ) -> AsyncIterator[dict[str, Any]]:
        if trip_id in self._active_containers:
            yield {"type": "error", "error": "Another turn is already running in this trip."}
            return

        container_name = f"app-run-travel-{turn_id}"
        turn_started = time.monotonic()
        self._active_containers[trip_id] = {
            "container": container_name,
            "turn_id": turn_id,
            "user_email": user_email,
            "user_name": user_name,
        }
        env_file_path: Path | None = None
        proc: asyncio.subprocess.Process | None = None
        fb_mod = load_suite_feedback()
        feedback_dir: Path | None = None
        resolved_model = model

        try:
            effective_prompt = prompt
            if fb_mod is not None:
                feedback_dir = fb_mod.create_turn_feedback_dir()
                effective_prompt = fb_mod.append_feedback_instructions(
                    prompt,
                    app_key="travel",
                    is_followup=bool(conversation_id),
                )
            try:
                cmd, env_file_path = self._build_docker_cmd(
                    container_name=container_name,
                    user_id=user_id,
                    user_role=user_role,
                    trip_id=trip_id,
                    trip_dir=trip_dir,
                    prompt=effective_prompt,
                    conversation_id=conversation_id,
                    model=model,
                    effort=effort,
                    feedback_dir=feedback_dir,
                )
            except RuntimeError as exc:
                yield {"type": "error", "error": str(exc)}
                return

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            stderr_chunks: list[str] = []

            async def _drain_stderr() -> None:
                assert proc and proc.stderr
                while True:
                    chunk = await proc.stderr.read(4096)
                    if not chunk:
                        break
                    stderr_chunks.append(chunk.decode("utf-8", errors="replace"))

            stderr_task = asyncio.create_task(_drain_stderr())

            saw_result = False
            assert proc.stdout is not None
            while True:
                raw_line = await proc.stdout.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue

                kind = event.get("event")
                if kind == "init":
                    init_model = (event.get("init") or {}).get("model")
                    if init_model:
                        resolved_model = str(init_model)
                    yield {
                        "type": "init",
                        "conversation_id": event.get("conversation_id", ""),
                        "model": init_model or model,
                    }
                elif kind == "step_update":
                    su = event.get("step_update") or {}
                    step_type = su.get("step_type")
                    if step_type == "agent_response" and su.get("text_delta"):
                        yield {"type": "delta", "text": su["text_delta"]}
                    elif step_type == "tool":
                        yield {"type": "step", "step": summarize_tool_step(su)}
                elif kind == "result":
                    saw_result = True
                    res = event.get("result") or {}
                    yield {
                        "type": "result",
                        "conversation_id": res.get("conversation_id", conversation_id),
                        "status": res.get("status", "SUCCESS"),
                        "response": res.get("response", ""),
                        "error": res.get("error", ""),
                        "usage": res.get("usage") or {},
                        "usage_is_cumulative": bool(conversation_id),
                        "duration_seconds": round(time.monotonic() - turn_started, 2),
                    }

            await stderr_task
            rc = await proc.wait()
            if not saw_result:
                err_text = "".join(stderr_chunks).strip()[-600:] or f"Agent process exited with code {rc}."
                yield {
                    "type": "result",
                    "conversation_id": conversation_id,
                    "status": "ERROR",
                    "response": "",
                    "error": err_text,
                    "usage": {},
                    "duration_seconds": 0.0,
                }
        finally:
            self._active_containers.pop(trip_id, None)
            if fb_mod is not None and feedback_dir is not None:
                fb_mod.ingest_turn_feedback(
                    feedback_dir,
                    app_key="travel",
                    allowlist_file=self.settings.allowlist_file,
                    release=self.settings.sentry_release,
                    model=resolved_model,
                    user_role=user_role,
                    active_tab=active_tab,
                )
            if env_file_path is not None:
                env_file_path.unlink(missing_ok=True)
