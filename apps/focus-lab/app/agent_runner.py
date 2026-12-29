"""Shared ToolboxAgentRunner wrapper for Focus Lab's AI Advisor drawer."""

from __future__ import annotations

from pathlib import Path

from app.config import Settings
from app.proposals import PROPOSAL_FENCE_TAG, build_proposal_registry
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.runtime import detect_git_release


class FocusAgentRunner(ToolboxAgentRunner):
    """Focus Lab-configured ToolboxAgentRunner with feedback, custom_prompt.md, and manifest wiring."""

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
            app_key="focus",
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
            sentry_release=detect_git_release("focus", app_root),
            repo_root=repo_root,
            capabilities={
                "gemini_configured": bool(settings.gemini_api_key),
                "medication_extract": True,
                "experiment_extract": True,
                "offline_sync": True,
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
        timeout_str: str = "4m",
        memory: str = "1536m",
        cpus: str = "1.5",
        feedback_dir: Path | None = None,
    ) -> tuple[list[str], Path | None, str]:
        """Backwards-compatible Docker command builder preserving Focus Lab's per-user OAuth path."""
        use_admin_oauth = self.auth_mode_for_role(user_role) == "subscription"
        isolate_dir: Path | None = None
        if use_admin_oauth and self.users_dir is not None:
            isolate_dir = self.users_dir / user_id / "gemini-state" / "admin-oauth"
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
            isolate_gemini_dir=isolate_dir,
            feedback_dir=feedback_dir,
        )


# Backwards-compatible alias for tests & existing callers
DockerCoachRunner = FocusAgentRunner
