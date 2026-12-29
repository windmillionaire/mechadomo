"""Shared ToolboxAgentRunner wrapper for Picks' AI Curator drawer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.proposals import ProposalRegistry, extract_proposals_from_text
from toolbox_core.runtime import detect_git_release

from app.config import Settings
from app.proposals import PROPOSAL_FENCE_TAG, build_proposal_registry


def extract_proposals(raw_text: str) -> tuple[str, list[dict[str, Any]]]:
    """Extract and normalize canonical v1 proposals from raw assistant output."""
    clean, proposals, _malformed = extract_proposals_from_text(raw_text or "", PROPOSAL_FENCE_TAG)
    return clean, proposals


class PicksAgentRunner(ToolboxAgentRunner):
    """Picks-configured ToolboxAgentRunner with toolbox-feedback, custom_prompt.md & manifest wiring."""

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
            app_key=settings.app_key,
            settings=settings,
            proposal_fence_tag=PROPOSAL_FENCE_TAG,
            proposal_registry=registry,
            backend="docker",
            enable_feedback=True,
            inject_custom_prompt=True,
            inject_proposal_instructions=False,
            write_manifest=True,
            sentry_release=detect_git_release(settings.app_key, app_root),
            repo_root=repo_root,
            capabilities={
                "tmdb_configured": settings.tmdb_configured,
                "gemini_configured": bool(settings.gemini_api_key),
                "external_sync_supported": True,
            },
        )


# Backwards-compatible alias for any callers importing DockerAgyRunner
DockerAgyRunner = PicksAgentRunner
