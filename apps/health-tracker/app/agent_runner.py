"""Shared ToolboxAgentRunner wrapper for Health Tracker's AI Advisor & Omni-Log multimodal parser."""

from __future__ import annotations

import asyncio
import logging
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from app.config import Settings
from app.parsers import extract_ai_parse_json
from app.proposals import PROPOSAL_FENCE_TAG, build_proposal_registry
from toolbox_core.agent_runner import ToolboxAgentRunner, _run_cleanup_shielded, _to_thread_wait_on_cancel
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.sandbox import (
    load_suite_feedback,
    normalize_usage,
    prepare_isolated_oauth_dir,
    summarize_tool_step,
)

logger = logging.getLogger("health_tracker.agent_runner")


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
        egress_mode: str | None = None,
        proxy_url: str | None = None,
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
            egress_mode=egress_mode,
            proxy_url=proxy_url,
        )

    async def run_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        """Backwards-compatible alias forwarding to ToolboxAgentRunner.stream_turn."""
        stream_kwargs = dict(kwargs)
        if "scope_key" in stream_kwargs and "scope_id" not in stream_kwargs:
            stream_kwargs["scope_id"] = stream_kwargs.pop("scope_key")
        stream = self.stream_turn(**stream_kwargs)
        try:
            async for ev in stream:
                yield ev
        finally:
            aclose = getattr(stream, "aclose", None)
            if callable(aclose):
                await _run_cleanup_shielded(aclose())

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

        Routes through ``ToolboxAgentRunner.run_managed_docker_oneshot`` so restricted egress,
        cancellation, container reaping, and temporary workspace purging happen in strict order.
        """
        model = self.settings.parse_model or "gemini-helium-low"
        job_root = self.settings.user_parse_dir(user_id) / job_id
        ws = job_root / "workspace"
        iso_gemini = job_root / "gemini"

        def _stage_inputs() -> None:
            ws.mkdir(parents=True, exist_ok=True)
            if image_bytes and image_filename:
                (ws / image_filename).write_bytes(image_bytes)
            if lab_text:
                (ws / "lab_text.txt").write_text(lab_text, encoding="utf-8")
            if pdf_bytes and pdf_filename:
                (ws / pdf_filename).write_bytes(pdf_bytes)

        try:
            try:
                await _to_thread_wait_on_cancel(_stage_inputs)
            except asyncio.CancelledError:
                await _run_cleanup_shielded(asyncio.to_thread(shutil.rmtree, job_root, True))
                raise
            res = await self.run_managed_docker_oneshot(
                scope_id=f"oneshot:{job_id}",
                container_name=f"app-run-health-parse-{job_id}",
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
                wall_timeout=150.0,
                cleanup_dir=job_root,
            )
        except Exception as exc:
            logger.warning("Omni-Log container parse failed (job=%s): %s", job_id, exc)
            await asyncio.to_thread(shutil.rmtree, job_root, True)
            return {
                "ok": False,
                "error": str(exc),
                "usage": {},
                "model": model,
                "auth_mode": self.auth_mode_for_role(user_role),
            }

        usage = normalize_usage(res["usage"]) if res.get("usage") else {}
        parsed = extract_ai_parse_json(str(res.get("text") or ""))
        if not parsed:
            err_txt = (
                str(res.get("error") or "")
                or str(res.get("stderr") or "").strip()[-300:]
                or f"Parser exited with status {res.get('returncode')}"
            )
            return {
                "ok": False,
                "error": err_txt,
                "usage": usage,
                "model": model,
                "auth_mode": str(res.get("auth_mode") or self.auth_mode_for_role(user_role)),
            }

        return {
            "ok": True,
            "parsed": parsed,
            "usage": usage,
            "model": model,
            "auth_mode": str(res.get("auth_mode") or self.auth_mode_for_role(user_role)),
        }


# Backwards-compatible alias for existing callers and tests
DockerAgyRunner = HealthAgentRunner
