from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from app.config import Settings
from app.parsers import extract_ai_parse_json
from toolbox_core.sandbox import (
    build_docker_sandbox_args,
    load_suite_feedback,
    normalize_usage,
    prepare_isolated_oauth_dir,
    summarize_tool_step,
)


def _load_suite_feedback() -> Any:
    return load_suite_feedback()


def _summarize_tool_step(step: dict[str, Any]) -> dict[str, Any]:
    return summarize_tool_step(step)


def _normalize_usage(raw: dict[str, Any] | None) -> dict[str, int]:
    return normalize_usage(raw)


def _prepare_isolated_oauth_dir(src_gemini_dir: Path, dst_gemini_dir: Path) -> Path:
    return prepare_isolated_oauth_dir(src_gemini_dir, dst_gemini_dir)


class DockerAgyRunner:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._active_containers: dict[str, dict[str, Any]] = {}

    def is_running(self, scope_key: str) -> bool:
        return scope_key in self._active_containers

    async def cancel(self, scope_key: str) -> bool:
        info = self._active_containers.get(scope_key)
        if not info:
            return False
        proc = await asyncio.create_subprocess_exec(
            "docker",
            "kill",
            info["container"],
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
        workspace_dir: Path,
        prompt: str,
        model: str,
        effort: str,
        conversation_id: str = "",
        timeout_str: str = "6m",
        memory: str = "2g",
        cpus: str = "1.5",
        isolate_gemini_dir: Path | None = None,
        feedback_dir: Path | None = None,
    ) -> tuple[list[str], Path | None, str]:
        use_admin_oauth = self.auth_mode_for_role(user_role) == "subscription"
        env_file_path: Path | None = None

        if use_admin_oauth:
            src_gemini_dir = self.settings.admin_gemini_dir
            src_gemini_dir.mkdir(parents=True, exist_ok=True)
            gemini_dir = isolate_gemini_dir or (self.settings.users_dir / user_id / "gemini-state" / "admin")
            prepare_isolated_oauth_dir(src_gemini_dir, gemini_dir)
            agy_settings: dict[str, Any] = {
                "showThinking": True,
                "disableSlashCommands": True,
            }
        else:
            if not self.settings.gemini_api_key:
                raise RuntimeError("GEMINI_API_KEY is not configured on the server.")
            gemini_dir = isolate_gemini_dir or (self.settings.users_dir / user_id / "gemini-state")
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
            fd, tmp_name = tempfile.mkstemp(prefix="health-env-", suffix=".env")
            env_file_path = Path(tmp_name)
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(f"GEMINI_API_KEY={self.settings.gemini_api_key}\n")

        workspace_dir.mkdir(parents=True, exist_ok=True)
        mounts: list[tuple[Path, str]] = [
            (workspace_dir, "/workspace"),
            (gemini_dir, "/home/student/.gemini"),
        ]
        if feedback_dir is not None:
            mounts.append((feedback_dir, "/feedback"))

        cmd = build_docker_sandbox_args(
            container_name=container_name,
            image=self.settings.agent_image,
            network=self.settings.sandbox_network,
            memory=memory,
            cpus=cpus,
            mounts=mounts,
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
                timeout_str,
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

    async def run_turn(
        self,
        *,
        scope_key: str,
        turn_id: str,
        user_id: str,
        user_role: str,
        workspace_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
        active_tab: str = "",
    ) -> AsyncIterator[dict[str, Any]]:
        if scope_key in self._active_containers:
            yield {"type": "error", "error": "Another AI advisor turn is already running for your workspace."}
            return

        container_name = f"app-run-health-{turn_id}"
        turn_started = time.monotonic()
        self._active_containers[scope_key] = {"container": container_name, "turn_id": turn_id}
        env_file_path: Path | None = None
        fb_mod = load_suite_feedback()
        feedback_dir: Path | None = None
        resolved_model = model

        try:
            effective_prompt = prompt
            if fb_mod is not None:
                feedback_dir = fb_mod.create_turn_feedback_dir()
                effective_prompt = fb_mod.append_feedback_instructions(
                    prompt,
                    app_key="health",
                    is_followup=bool(conversation_id),
                )
            cmd, env_file_path, auth_mode = self._build_docker_cmd(
                container_name=container_name,
                user_id=user_id,
                user_role=user_role,
                workspace_dir=workspace_dir,
                prompt=effective_prompt,
                model=model,
                effort=effort,
                conversation_id=conversation_id,
                feedback_dir=feedback_dir,
            )
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=4 * 1024 * 1024,
            )
            assert proc.stdout is not None
            assert proc.stderr is not None

            stderr_chunks: list[str] = []

            async def _drain_stderr() -> None:
                assert proc.stderr is not None
                while True:
                    chunk = await proc.stderr.read(4096)
                    if not chunk:
                        break
                    stderr_chunks.append(chunk.decode("utf-8", errors="replace"))

            stderr_task = asyncio.create_task(_drain_stderr())

            accumulated = ""
            final_text = ""
            conv_id = conversation_id
            resolved_model = model
            usage: dict[str, int] = {}
            steps_by_idx: dict[int, dict[str, Any]] = {}
            result_error = ""

            while True:
                raw_line = await proc.stdout.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue

                kind = ev.get("event")
                if kind == "init":
                    if ev.get("conversation_id"):
                        conv_id = str(ev["conversation_id"])
                    init_model = (ev.get("init") or {}).get("model")
                    if init_model:
                        resolved_model = str(init_model)
                elif kind == "step_update":
                    su = ev.get("step_update") or {}
                    step_type = su.get("step_type")
                    if step_type == "agent_response" and su.get("text_delta"):
                        accumulated += str(su["text_delta"])
                        yield {"type": "delta", "content": accumulated}
                    elif step_type == "tool":
                        step_summary = summarize_tool_step(su)
                        idx = int(step_summary.get("index") or len(steps_by_idx))
                        is_new = idx not in steps_by_idx
                        steps_by_idx[idx] = step_summary
                        if is_new or step_summary.get("state") == "DONE":
                            yield {"type": "step", "step": step_summary}
                elif kind == "result":
                    res = ev.get("result") or {}
                    if res.get("conversation_id"):
                        conv_id = str(res["conversation_id"])
                    if isinstance(res.get("response"), str) and res["response"]:
                        final_text = res["response"]
                    usage = normalize_usage(res.get("usage"))
                    if res.get("status") == "ERROR" or res.get("error"):
                        result_error = str(res.get("error") or "Agent returned an error.")

            await stderr_task
            rc = await proc.wait()
            elapsed = round(time.monotonic() - turn_started, 2)
            out_text = final_text or accumulated

            if result_error and not out_text:
                yield {"type": "error", "error": result_error}
                return
            if rc != 0 and not out_text:
                err_txt = "".join(stderr_chunks).strip()
                yield {"type": "error", "error": (err_txt[-400:] if err_txt else f"Agent exited with status {rc}.")}
                return

            yield {
                "type": "done",
                "content": out_text,
                "conversation_id": conv_id,
                "usage": usage,
                "steps": [steps_by_idx[k] for k in sorted(steps_by_idx)],
                "model": resolved_model,
                "auth_mode": auth_mode,
                "duration_seconds": elapsed,
            }
        except Exception as exc:
            yield {"type": "error", "error": str(exc)}
        finally:
            self._active_containers.pop(scope_key, None)
            if fb_mod is not None and feedback_dir is not None:
                fb_mod.ingest_turn_feedback(
                    feedback_dir,
                    app_key="health",
                    allowlist_file=self.settings.allowlist_file,
                    release=self.settings.sentry_release,
                    model=resolved_model,
                    user_role=user_role,
                    active_tab=active_tab,
                )
            if env_file_path is not None:
                try:
                    env_file_path.unlink(missing_ok=True)
                except OSError:
                    pass

    async def run_omni_parse(
        self,
        *,
        job_id: str,
        user_id: str,
        user_role: str,
        prompt: str,
        image_bytes: bytes | None = None,
        image_filename: str = "",
        lab_text: str = "",
        pdf_bytes: bytes | None = None,
        pdf_filename: str = "",
    ) -> dict[str, Any]:
        """
        Run a fast, isolated gemini-helium-low multimodal container to extract structured
        entries/vitals/meds/labs from Omni-Log text, screenshots, or scrubbed lab PDF text.
        Always purges the temporary workspace (including uploaded screenshot) on exit.
        """
        model = self.settings.parse_model or "gemini-helium-low"
        job_root = self.settings.user_parse_dir(user_id) / job_id
        ws = job_root / "workspace"
        iso_gemini = job_root / "gemini"
        ws.mkdir(parents=True, exist_ok=True)
        env_file_path: Path | None = None

        try:
            if image_bytes and image_filename:
                (ws / image_filename).write_bytes(image_bytes)
            if lab_text:
                (ws / "lab_text.txt").write_text(lab_text, encoding="utf-8")
            if pdf_bytes and pdf_filename:
                (ws / pdf_filename).write_bytes(pdf_bytes)

            container_name = f"app-run-health-parse-{job_id}"
            cmd, env_file_path, auth_mode = self._build_docker_cmd(
                container_name=container_name,
                user_id=user_id,
                user_role=user_role,
                workspace_dir=ws,
                prompt=prompt,
                model=model,
                effort="low",
                timeout_str="2m",
                memory="1g",
                cpus="1.0",
                isolate_gemini_dir=iso_gemini,
            )
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=4 * 1024 * 1024,
            )
            assert proc.stdout is not None
            assert proc.stderr is not None

            stderr_chunks: list[str] = []

            async def _drain_stderr() -> None:
                assert proc.stderr is not None
                while True:
                    b = await proc.stderr.read(4096)
                    if not b:
                        break
                    stderr_chunks.append(b.decode("utf-8", errors="replace"))

            stderr_task = asyncio.create_task(_drain_stderr())

            accumulated = ""
            final_text = ""
            usage: dict[str, int] = {}

            while True:
                raw_line = await proc.stdout.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                kind = ev.get("event")
                if kind == "step_update":
                    su = ev.get("step_update") or {}
                    if su.get("step_type") == "agent_response" and su.get("text_delta"):
                        accumulated += str(su["text_delta"])
                elif kind == "result":
                    res = ev.get("result") or {}
                    if isinstance(res.get("response"), str) and res["response"]:
                        final_text = res["response"]
                    usage = normalize_usage(res.get("usage"))

            await stderr_task
            rc = await proc.wait()
            parsed = extract_ai_parse_json(final_text or accumulated)
            if not parsed:
                err_txt = "".join(stderr_chunks).strip()[-300:] or f"Parser exited with status {rc}"
                return {"ok": False, "error": err_txt, "usage": usage, "model": model, "auth_mode": auth_mode}

            return {
                "ok": True,
                "parsed": parsed,
                "usage": usage,
                "model": model,
                "auth_mode": auth_mode,
            }
        except Exception as exc:
            return {
                "ok": False,
                "error": str(exc),
                "usage": {},
                "model": model,
                "auth_mode": self.auth_mode_for_role(user_role),
            }
        finally:
            if env_file_path is not None:
                try:
                    env_file_path.unlink(missing_ok=True)
                except OSError:
                    pass
            try:
                shutil.rmtree(job_root, ignore_errors=True)
            except OSError:
                pass
