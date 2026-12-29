"""Shared ToolboxAgentRunner wrapper for Learn's AI Guide drawer & artifact builder."""

from __future__ import annotations

import asyncio  # noqa: F401  (re-exported for unit tests patching app.agent_runner.asyncio)
from pathlib import Path
from typing import Any

from app.config import Settings
from app.proposals import PROPOSAL_FENCE_TAG, build_proposal_registry
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.proposals import ProposalRegistry, extract_proposals_from_text


def extract_proposals(raw_text: str) -> tuple[str, list[dict[str, Any]]]:
    """Extract and normalize canonical v1 proposals from raw assistant output."""
    clean, proposals, _malformed = extract_proposals_from_text(raw_text or "", PROPOSAL_FENCE_TAG)
    return clean, proposals


class LearnAgentRunner(ToolboxAgentRunner):
    """Learn-configured ToolboxAgentRunner with toolbox-feedback, custom_prompt.md & manifest wiring."""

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
            app_key="learn",
            settings=settings,
            proposal_fence_tag=PROPOSAL_FENCE_TAG,
            proposal_registry=registry,
            backend="docker",
            enable_feedback=True,
            inject_custom_prompt=True,
            inject_proposal_instructions=False,
            write_manifest=True,
            sentry_release=settings.sentry_release,
            repo_root=repo_root,
            capabilities={
                "gemini_configured": bool(settings.gemini_api_key),
                "youtube_configured": bool(settings.youtube_api_key),
                "interactive_artifacts": True,
                "illustrations": bool(settings.gemini_api_key),
            },
        )

    # Backwards-compatible alias for unit tests inspecting Docker CLI flags
    _build_docker_cmd = ToolboxAgentRunner.build_docker_cmd


# Backwards-compatible alias for any callers importing DockerAgyRunner
DockerAgyRunner = LearnAgentRunner
