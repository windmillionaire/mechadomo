"""Shared ToolboxAgentRunner wrapper for Health Tracker's AI Advisor & Omni-Log multimodal parser."""

from __future__ import annotations

import asyncio
import json
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from app.config import Settings
from app.parsers import extract_ai_parse_json
from app.proposals import PROPOSAL_FENCE_TAG, build_proposal_registry
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.sandbox import (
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


class HealthAgentRunner(ToolboxAgentRunner):
    """Health-configured ToolboxAgentRunner with toolbox-feedback, custom_prompt.md, manifest & omni-parse."""

    def __init__(
        self,
        settings: Settings,
        *,
        proposal_registry: ProposalRegistry | None = None,
    ) -> None:
        registry = proposal_registry or build_proposal_registry()
        app_root = Path(__file__).resolve().parents[1]
        repo_root = app_root.parents[1] if len(app_root.parents) >= 2 else app_root
        super().__init__(
            app_key="health",
            settings=settings,
            proposal_fence_tag=PROPOSAL_FENCE_TAG,
            proposal_registry=registry,
            backend="docker",
            enable_feedback=True,
            inject_custom_prompt=True,
            inject_proposal_instructions=False,
            write_manifest=True,
            default_timeout="6m",
            sentry_release=settings.sentry_release,
            repo_root=repo_root,
            capabilities={
                "push_configured": settings.push_configured,
                "gemini_configured": bool(settings.gemini_api_key),
                "omni_log_multimodal": True,
            },
        )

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
        """Backwards-compatible wrapper around ToolboxAgentRunner.build_docker_cmd."""
        iso_dir = isolate_gemini_dir
        if iso_dir is None and self.auth_mode_for_role(user_role) == "subscription":
            iso_dir = self.settings.users_dir / user_id / "gemini-state" / "admin"
        return self.build_docker_cmd(
            container_name=container_name,
            user_id=user_id,
            user_role=user_role,
            scope_id=user_id,
            workspace_dir=workspace_dir,
            prompt=prompt,
            conversation_id=conversation_id,
            model=model,
            effort=effort,
            timeout_str=timeout_str,
            memory=memory,
            cpus=cpus,
            isolate_gemini_dir=iso_dir,
            feedback_dir=feedback_dir,
        )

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
        """Backwards-compatible alias forwarding to ToolboxAgentRunner.stream_turn."""
        async for ev in self.stream_turn(
            prompt=prompt,
            scope_id=scope_key,
            turn_id=turn_id,
            user_id=user_id,
            user_role=user_role,
            workspace_dir=workspace_dir,
            conversation_id=conversation_id,
            model=model,
            effort=effort,
            active_tab=active_tab,
        ):
            yield ev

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
        """Run a fast, isolated gemini-helium-low multimodal container for Omni-Log extraction.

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


# Backwards-compatible alias for existing callers and tests
DockerAgyRunner = HealthAgentRunner
