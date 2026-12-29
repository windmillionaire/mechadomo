"""Shared ToolboxAgentRunner wrapper for Giving Planner's AI Giving Advisor."""

from __future__ import annotations

from pathlib import Path

from app.config import Settings
from app.portfolio_bridge import build_bridge_hub
from app.proposals import PROPOSAL_FENCE_TAG, build_proposal_registry
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.bridges import BridgeHub
from toolbox_core.proposals import ProposalRegistry


class GivingAgentRunner(ToolboxAgentRunner):
    """Giving-configured ToolboxAgentRunner with toolbox-feedback, custom_prompt.md & manifest wiring."""

    def __init__(
        self,
        settings: Settings,
        *,
        proposal_registry: ProposalRegistry | None = None,
        bridge_hub: BridgeHub | None = None,
    ) -> None:
        registry = proposal_registry or build_proposal_registry()
        hub = bridge_hub or build_bridge_hub(settings)
        app_root = Path(__file__).resolve().parents[1]
        repo_root = app_root.parents[1] if len(app_root.parents) >= 2 else app_root
        super().__init__(
            app_key="giving",
            settings=settings,
            proposal_fence_tag=PROPOSAL_FENCE_TAG,
            proposal_registry=registry,
            bridge_hub=hub,
            backend="docker",
            enable_feedback=True,
            inject_custom_prompt=True,
            inject_proposal_instructions=False,
            write_manifest=True,
            default_timeout="8m",
            sentry_release=settings.sentry_release,
            repo_root=repo_root,
            capabilities={
                "propublica_990": True,
                "gemini_extract": bool(settings.gemini_api_key),
                "portfolio_bridge_configured": bool(
                    settings.portfolio_bridge_url and settings.portfolio_bridge_token
                ),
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
        feedback_dir: Path | None = None,
        scope_id: str = "admin",
    ) -> tuple[list[str], Path | None, str]:
        """Backwards-compatible helper delegating to shared ToolboxAgentRunner.build_docker_cmd."""
        return self.build_docker_cmd(
            container_name=container_name,
            user_id=user_id,
            user_role=user_role,
            scope_id=scope_id,
            workspace_dir=workspace_dir,
            prompt=prompt,
            conversation_id=conversation_id,
            model=model,
            effort=effort,
            timeout_str=timeout_str,
            memory=memory,
            cpus=cpus,
            feedback_dir=feedback_dir,
        )


# Backwards-compatible alias for existing callers and tests
DockerAgyRunner = GivingAgentRunner
