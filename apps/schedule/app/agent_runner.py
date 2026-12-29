"""Shared ToolboxAgentRunner wrapper for Schedule's AI Advisor drawer."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from app.config import Settings
from app.proposals import PROPOSAL_FENCE_TAG, build_proposal_registry
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.proposals import ProposalRegistry


class ScheduleAgentRunner(ToolboxAgentRunner):
    """Schedule-configured ToolboxAgentRunner with toolbox-feedback, custom_prompt.md & manifest wiring."""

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
            app_key="schedule",
            settings=settings,
            proposal_fence_tag=PROPOSAL_FENCE_TAG,
            proposal_registry=registry,
            backend="docker",
            enable_feedback=True,
            inject_custom_prompt=True,
            inject_proposal_instructions=False,
            write_manifest=True,
            default_timeout="4m",
            default_memory="1536m",
            default_cpus="1.5",
            sentry_release=settings.sentry_release,
            repo_root=repo_root,
            capabilities={
                "gemini_configured": bool(settings.gemini_api_key),
                "guided_planner": True,
                "offline_queue": True,
            },
        )

    async def run_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        """Backwards-compatible alias accepting either ``scope_id`` or legacy ``scope_key``."""
        if "scope_key" in kwargs and "scope_id" not in kwargs:
            kwargs["scope_id"] = kwargs.pop("scope_key")
        async for ev in self.stream_turn(**kwargs):
            yield ev


# Backwards-compatible alias for callers importing DockerCoachRunner
DockerCoachRunner = ScheduleAgentRunner
