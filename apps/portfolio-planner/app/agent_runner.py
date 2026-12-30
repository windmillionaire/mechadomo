"""Shared ToolboxAgentRunner wrapper for Portfolio Planner's AI Advisor & statement parser."""

from __future__ import annotations

import asyncio
import shutil
import tempfile
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from app.config import Settings
from app.proposals import PROPOSAL_FENCE_TAG, build_proposal_registry
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.bridges import BridgeHub
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.sandbox import load_suite_feedback, summarize_tool_step


def _load_suite_feedback() -> Any:
    return load_suite_feedback()


def _summarize_tool_step(step: dict[str, Any]) -> dict[str, Any]:
    return summarize_tool_step(step)


class PortfolioAgentRunner(ToolboxAgentRunner):
    """Portfolio Planner agent runner backed by shared ToolboxAgentRunner."""

    def __init__(
        self,
        settings: Settings,
        *,
        proposal_registry: ProposalRegistry | None = None,
        bridge_hub: BridgeHub | None = None,
    ) -> None:
        registry = proposal_registry or build_proposal_registry()
        app_root = Path(__file__).resolve().parents[1]
        repo_root = app_root.parents[1] if len(app_root.parents) >= 2 else app_root
        super().__init__(
            app_key="portfolio",
            settings=settings,
            proposal_fence_tag=PROPOSAL_FENCE_TAG,
            proposal_registry=registry,
            bridge_hub=bridge_hub or BridgeHub("portfolio", settings=settings),
            backend="docker",
            enable_feedback=True,
            inject_custom_prompt=True,
            inject_proposal_instructions=False,
            write_manifest=True,
            default_timeout="8m",
            repo_root=repo_root,
            capabilities={
                "gemini_configured": bool(settings.gemini_api_key),
                "tiingo_configured": bool(settings.tiingo_api_key),
                "custom_broker_parsers": True,
                "internal_context_provider": bool(settings.internal_context_token),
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
        timeout_str: str = "8m",
        memory: str = "2g",
        cpus: str = "1.5",
        isolate_gemini_dir: Path | None = None,
        feedback_dir: Path | None = None,
    ) -> tuple[list[str], Path | None, str]:
        """Backwards-compatible wrapper delegating to ToolboxAgentRunner.build_docker_cmd."""
        use_admin_oauth = self.auth_mode_for_role(user_role) == "subscription"
        resolved_iso = isolate_gemini_dir
        if use_admin_oauth and resolved_iso is None:
            resolved_iso = self.settings.users_dir / user_id / "gemini-state" / "admin"
        return self.build_docker_cmd(
            container_name=container_name,
            user_id=user_id,
            user_role=user_role,
            scope_id="admin",
            workspace_dir=workspace_dir,
            prompt=prompt,
            conversation_id=conversation_id,
            model=model,
            effort=effort,
            timeout_str=timeout_str,
            memory=memory,
            cpus=cpus,
            isolate_gemini_dir=resolved_iso,
            feedback_dir=feedback_dir,
        )

    async def run_turn(
        self,
        *,
        scope_key: str = "",
        turn_id: str = "",
        user_id: str = "",
        user_role: str = "",
        workspace_dir: Path | None = None,
        prompt: str = "",
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
        active_tab: str = "",
        fallback_prompt: str | Callable[[], str] | None = None,
        **_extra: Any,
    ) -> AsyncIterator[dict[str, Any]]:
        """Execute a turn via ToolboxAgentRunner.stream_turn and adapt events for portfolio endpoints."""
        if workspace_dir is None:
            raise ValueError("workspace_dir is required.")
        ephemeral_oauth_dir: Path | None = None
        isolate_dir: Path | None = None
        if scope_key.startswith("parse:") and self.auth_mode_for_role(user_role) == "subscription":
            ephemeral_oauth_dir = Path(str(await asyncio.to_thread(tempfile.mkdtemp, prefix="portfolio-oauth-")))
            isolate_dir = ephemeral_oauth_dir
        elif self.auth_mode_for_role(user_role) == "subscription":
            isolate_dir = self.settings.users_dir / user_id / "gemini-state" / "admin"

        saw_init = False
        try:
            async for ev in self.stream_turn(
                prompt=prompt,
                scope_id=scope_key,
                user_id=user_id,
                user_role=user_role,
                workspace_dir=workspace_dir,
                conversation_id=conversation_id,
                model=model,
                effort=effort,
                active_tab=active_tab,
                turn_id=turn_id,
                isolate_gemini_dir=isolate_dir,
                fallback_prompt=fallback_prompt,
            ):
                etype = ev.get("type")
                if etype == "status":
                    if ev.get("status") == "cancelled":
                        yield {
                            "type": "result",
                            "conversation_id": ev.get("conversation_id", conversation_id),
                            "status": "CANCELLED",
                            "response": ev.get("content", ""),
                            "error": "",
                            "usage": {},
                            "model": ev.get("model", model),
                            "duration_seconds": float(ev.get("duration_seconds") or 0.0),
                        }
                    elif not saw_init or (ev.get("status") == "running" and ev.get("conversation_reset")):
                        saw_init = True
                        yield {
                            "type": "init",
                            "conversation_id": ev.get("conversation_id", conversation_id),
                            "model": ev.get("model", model),
                        }
                elif etype == "text_delta":
                    yield {"type": "delta", "text": str(ev.get("text") or "")}
                elif etype == "proposal_building":
                    yield {"type": "proposal_building", "titles": list(ev.get("titles") or [])}
                elif etype in {"tool_start", "tool_end"}:
                    step = dict(ev.get("step") or {})
                    if not step:
                        step = {
                            "index": ev.get("index"),
                            "tool": ev.get("tool", "tool"),
                            "detail": ev.get("detail", ""),
                            "state": "DONE" if etype == "tool_end" else "RUNNING",
                            "duration": float(ev.get("duration") or 0.0),
                            "has_error": bool(ev.get("has_error")),
                        }
                    yield {"type": "step", "step": step}
                elif etype == "error":
                    yield {"type": "error", "error": str(ev.get("error") or ev.get("message") or "Agent error")}
                elif etype == "done":
                    yield {
                        "type": "result",
                        "conversation_id": ev.get("conversation_id", conversation_id),
                        "status": "SUCCESS",
                        "response": str(ev.get("clean_text") or ""),
                        "proposals": list(ev.get("proposals") or []),
                        "model": str(ev.get("model") or model),
                        "error": "",
                        "usage": dict(ev.get("usage") or {}),
                        "duration_seconds": float(ev.get("duration_seconds") or 0.0),
                    }
        finally:
            if ephemeral_oauth_dir is not None:
                await asyncio.to_thread(shutil.rmtree, ephemeral_oauth_dir, True)


# Backwards-compatible alias for tests and existing imports
DockerAgyRunner = PortfolioAgentRunner
