"""Sandboxed Docker agy runner for Picks' AI Curator drawer."""

from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from toolbox_core.sandbox import (
    StreamingProposalSanitizer,
    build_docker_sandbox_args,
    normalize_usage,
    prepare_isolated_oauth_dir,
    summarize_tool_step,
)

from app.config import Settings
from app.prompts import PROPOSAL_FENCE_TAG

_PROPOSAL_RE = re.compile(
    rf"```{re.escape(PROPOSAL_FENCE_TAG)}\s*(\{{.*?\}})\s*```",
    re.DOTALL,
)


def extract_proposals(raw_text: str) -> tuple[str, list[dict[str, Any]]]:
    proposals: list[dict[str, Any]] = []
    for match in _PROPOSAL_RE.finditer(raw_text or ""):
        try:
            obj = json.loads(match.group(1))
            if isinstance(obj, dict) and obj.get("action"):
                proposals.append(obj)
        except ValueError:
            continue
    clean = _PROPOSAL_RE.sub("", raw_text or "").strip()
    return clean, proposals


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
    ) -> tuple[list[str], Path | None, str]:
        env_file_path: Path | None = None
        safe_uid = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in user_id)[:80] or "user"
        use_admin_oauth = user_role == "admin" and self.settings.admin_auth_mode != "api_key"
        if use_admin_oauth:
            src_gemini_dir = self.settings.admin_gemini_dir
            src_gemini_dir.mkdir(parents=True, exist_ok=True)
            gemini_dir = self.settings.users_dir / safe_uid / "gemini-state" / "admin-oauth" / scope_id
            prepare_isolated_oauth_dir(src_gemini_dir, gemini_dir)
            agy_settings: dict[str, Any] = {
                "showThinking": True,
                "disableSlashCommands": True,
            }
        else:
            if not self.settings.gemini_api_key:
                raise RuntimeError("GEMINI_API_KEY is not configured on the server.")
            gemini_dir = self.settings.users_dir / safe_uid / "gemini-state"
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
            fd, tmp_name = tempfile.mkstemp(prefix="picks-env-", suffix=".env")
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
            cmd.extend(["--model", model])
        is_api_helium = (not use_admin_oauth) and model.startswith("gemini-helium-")
        has_tier_suffix = model.endswith(("-low", "-medium", "-high", "-xhigh"))
        if is_api_helium and has_tier_suffix:
            cmd.extend(["--effort", model.rsplit("-", 1)[-1]])
        elif effort and not has_tier_suffix:
            cmd.extend(["--effort", effort])
        return cmd, env_file_path, ("subscription" if use_admin_oauth else "api_key")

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
        container_name = f"app-run-picks-{scope_id[:10]}-{int(time.time() * 1000) % 100000}"
        cmd, env_file_path, auth_mode = self._build_docker_cmd(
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
        final_response = ""
        steps_by_idx: dict[int, dict[str, Any]] = {}
        fallback_steps: list[dict[str, Any]] = []
        conv_out = conversation_id
        model_out = model
        usage_out: dict[str, int] = {}
        result_error = ""

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=4 * 1024 * 1024,
        )
        stderr_chunks: list[str] = []

        async def _drain_stderr() -> None:
            if proc.stderr is None:
                return
            while True:
                chunk = await proc.stderr.read(4096)
                if not chunk:
                    break
                stderr_chunks.append(chunk.decode("utf-8", errors="replace"))

        stderr_task = asyncio.create_task(_drain_stderr())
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

                # Modern agy stream-json schema ("event": "init" | "step_update" | "result")
                kind = str(ev.get("event") or "").lower()
                if kind == "init":
                    if ev.get("conversation_id"):
                        conv_out = str(ev["conversation_id"])
                    init_model = (ev.get("init") or {}).get("model")
                    if init_model:
                        model_out = str(init_model)
                    continue
                if kind == "step_update":
                    su = ev.get("step_update") or {}
                    step_type = str(su.get("step_type") or "").lower()
                    if step_type == "agent_response" and su.get("text_delta"):
                        chunk = str(su["text_delta"])
                        raw_parts.append(chunk)
                        clean_chunk, building = sanitizer.feed_chunk(chunk)
                        if clean_chunk:
                            yield {"type": "delta", "text": clean_chunk}
                        if building:
                            yield {"type": "proposal_building", "building": True}
                    elif step_type == "tool":
                        step_summary = summarize_tool_step(su)
                        tool_name = str(step_summary.get("tool") or "tool")
                        detail = str(step_summary.get("detail") or "")
                        step_summary["label"] = f"{tool_name}: {detail}" if detail else tool_name
                        idx = int(step_summary.get("index") or len(steps_by_idx))
                        is_new = idx not in steps_by_idx
                        steps_by_idx[idx] = step_summary
                        if is_new or step_summary.get("state") == "DONE":
                            yield {"type": "step", "step": step_summary}
                    continue
                if kind == "result":
                    res = ev.get("result") or {}
                    if res.get("conversation_id"):
                        conv_out = str(res["conversation_id"])
                    if isinstance(res.get("response"), str) and res["response"]:
                        final_response = res["response"]
                    raw_usage = res.get("usage")
                    if isinstance(raw_usage, dict):
                        norm = normalize_usage(raw_usage)
                        norm["total_tokens"] = int(
                            raw_usage.get("total_tokens")
                            or (norm["input_tokens"] + norm["output_tokens"])
                        )
                        usage_out = norm
                    if res.get("status") == "ERROR" or res.get("error"):
                        result_error = str(res.get("error") or "Agent error")
                    continue

                # Legacy/mocked stream-json fallback ("type": "delta" | "step" | "result" | "error")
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
                    step_summary = summarize_tool_step(ev)
                    tool_name = str(ev.get("name") or ev.get("tool") or step_summary.get("tool") or "tool")
                    detail = str(step_summary.get("detail") or "")
                    step_item = {
                        **step_summary,
                        "label": f"{tool_name}: {detail}" if detail else tool_name,
                        "tool": tool_name,
                    }
                    fallback_steps.append(step_item)
                    yield {"type": "step", "step": step_item}
                elif ev_type in {"result", "done", "final"}:
                    final_txt = str(ev.get("result") or ev.get("text") or "")
                    if final_txt and not raw_parts:
                        raw_parts.append(final_txt)
                elif ev_type == "error":
                    result_error = str(ev.get("message") or ev.get("error") or "Agent error")
                    yield {"type": "error", "message": result_error}

            await stderr_task
            await proc.wait()
            rem = sanitizer.flush_chunk()
            if rem:
                yield {"type": "delta", "text": rem}

            out_text = final_response or "".join(raw_parts)
            ordered_steps = (
                [steps_by_idx[k] for k in sorted(steps_by_idx)] if steps_by_idx else fallback_steps
            )
            if result_error and not out_text:
                yield {"type": "error", "message": result_error}
            elif proc.returncode not in (0, None) and not out_text:
                err_txt = "".join(stderr_chunks).strip()[-400:]
                yield {"type": "error", "message": err_txt or f"Agent exited with code {proc.returncode}"}
            else:
                clean_text, proposals = extract_proposals(out_text)
                yield {
                    "type": "done",
                    "raw_text": out_text,
                    "clean_text": clean_text,
                    "proposals": proposals,
                    "conversation_id": conv_out,
                    "model": model_out,
                    "steps": ordered_steps,
                    "usage": usage_out,
                    "auth_mode": auth_mode,
                }
        finally:
            if not stderr_task.done():
                stderr_task.cancel()
            self._active_containers.pop(scope_id, None)
            if env_file_path and env_file_path.exists():
                try:
                    env_file_path.unlink()
                except OSError:
                    pass
