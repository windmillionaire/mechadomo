"""Sandboxed Docker agy runner for Learn's AI Guide drawer and interactive HTML artifact builder."""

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
from app.prompts import PROPOSAL_FENCE_TAG
from toolbox_core.sandbox import (
    StreamingProposalSanitizer,
    build_docker_sandbox_args,
    prepare_isolated_oauth_dir,
    summarize_tool_step,
)


class DockerAgyRunner:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._active_containers: dict[str, str] = {}

    def is_running(self, scope_id: str) -> bool:
        return scope_id in self._active_containers

    async def cancel(self, scope_id: str) -> bool:
        name = self._active_containers.get(scope_id)
        if not name:
            return False
        proc = await asyncio.create_subprocess_exec(
            "docker",
            "kill",
            name,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await proc.wait()
        return True

    def _build_docker_cmd(
        self,
        *,
        container_name: str,
        user_id: str,
        user_role: str,
        scope_id: str,
        workspace_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
    ) -> tuple[list[str], Path | None]:
        env_file_path: Path | None = None
        use_admin_oauth = user_role == "admin" and self.settings.admin_auth_mode != "api_key"
        if use_admin_oauth:
            src_gemini_dir = self.settings.admin_gemini_dir
            src_gemini_dir.mkdir(parents=True, exist_ok=True)
            gemini_dir = self.settings.users_dir / user_id / "gemini-state" / "admin-oauth" / scope_id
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
            fd, tmp_name = tempfile.mkstemp(prefix="learn-env-", suffix=".env")
            env_file_path = Path(tmp_name)
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(f"GEMINI_API_KEY={self.settings.gemini_api_key}\n")

        cmd = build_docker_sandbox_args(
            container_name=container_name,
            image=self.settings.agent_image,
            network=self.settings.sandbox_network,
            memory="2g",
            cpus="1.5",
            pids_limit=256,
            mounts=[
                (workspace_dir, "/workspace"),
                (gemini_dir, "/home/student/.gemini"),
            ],
            env_file=env_file_path,
        )
        cmd.extend(
            [
                "agy",
                "-p",
                prompt,
                "--output-format",
                "stream-json",
                "--dangerously-skip-permissions",
                "--disable-slash-commands",
                "--print-timeout",
                "10m",
                "--settings",
                json.dumps(agy_settings),
            ]
        )
        if conversation_id:
            cmd.extend(["--conversation", conversation_id])
        if model:
            is_api_helium = (not use_admin_oauth) and model.startswith("gemini-helium-")
            resolved_model = model if is_api_helium else model
            cmd.extend(["--model", resolved_model])
        if effort:
            cmd.extend(["--effort", effort])
        return cmd, env_file_path

    async def stream_turn(
        self,
        *,
        user_id: str,
        user_role: str,
        scope_id: str,
        workspace_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
    ) -> AsyncIterator[dict[str, Any]]:
        container_name = f"app-run-learn-{scope_id[:10]}-{int(time.time() * 1000) % 100000}"
        cmd, env_file_path = self._build_docker_cmd(
            container_name=container_name,
            user_id=user_id,
            user_role=user_role,
            scope_id=scope_id,
            workspace_dir=workspace_dir,
            prompt=prompt,
            conversation_id=conversation_id,
            model=model,
            effort=effort,
        )
        self._active_containers[scope_id] = container_name
        sanitizer = StreamingProposalSanitizer(PROPOSAL_FENCE_TAG)
        raw_parts: list[str] = []
        steps: list[dict[str, Any]] = []
        conv_out = conversation_id
        model_out = model
        usage_out: dict[str, int] = {}

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    ev = json.loads(text)
                except ValueError:
                    continue
                if not isinstance(ev, dict):
                    continue
                ev_type = str(ev.get("type") or "").lower()
                if ev.get("conversation_id"):
                    conv_out = str(ev["conversation_id"])
                if ev.get("model"):
                    model_out = str(ev["model"])

                if ev_type in {"message", "delta", "content", "assistant_delta", "text"}:
                    chunk = str(ev.get("delta") or ev.get("text") or ev.get("content") or "")
                    if chunk:
                        raw_parts.append(chunk)
                        clean_chunk, building = sanitizer.feed_chunk(chunk)
                        if clean_chunk:
                            yield {"type": "delta", "text": clean_chunk}
                        if building:
                            yield {"type": "proposal_building", "building": True}
                elif ev_type in {"tool_use", "tool_call", "step"}:
                    label = summarize_tool_step(ev)
                    step_item = {"label": label, "tool": str(ev.get("name") or ev.get("tool") or "")}
                    steps.append(step_item)
                    yield {"type": "step", "step": step_item}
                elif ev_type in {"result", "done", "final"}:
                    final_txt = str(ev.get("result") or ev.get("text") or "")
                    if final_txt and not raw_parts:
                        raw_parts.append(final_txt)
                    stats = ev.get("stats") or ev.get("usage") or {}
                    if isinstance(stats, dict):
                        usage_out = {
                            "input_tokens": int(stats.get("input_tokens") or stats.get("prompt_tokens") or 0),
                            "output_tokens": int(stats.get("output_tokens") or stats.get("completion_tokens") or 0),
                            "total_tokens": int(stats.get("total_tokens") or 0),
                        }
                elif ev_type == "error":
                    yield {"type": "error", "message": str(ev.get("message") or ev.get("error") or "Agent error")}

            await proc.wait()
            rem = sanitizer.flush_chunk()
            if rem:
                yield {"type": "delta", "text": rem}

            if proc.returncode not in (0, None) and not raw_parts:
                err_txt = ""
                if proc.stderr:
                    err_txt = (await proc.stderr.read()).decode("utf-8", errors="replace").strip()[-400:]
                yield {"type": "error", "message": err_txt or f"Agent exited with code {proc.returncode}"}
            else:
                yield {
                    "type": "done",
                    "raw_text": "".join(raw_parts),
                    "conversation_id": conv_out,
                    "model": model_out,
                    "steps": steps,
                    "usage": usage_out,
                }
        finally:
            self._active_containers.pop(scope_id, None)
            if env_file_path and env_file_path.exists():
                try:
                    env_file_path.unlink()
                except OSError:
                    pass
