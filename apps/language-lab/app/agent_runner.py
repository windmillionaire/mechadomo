"""Shared ToolboxAgentRunner wrapper for Language Lab's AI Language Tutor."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from app.config import Settings
from app.proposals import PROPOSAL_FENCE_TAG, build_proposal_registry
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.runtime import detect_git_release


class LanguageAgentRunner(ToolboxAgentRunner):
    """Language Lab ToolboxAgentRunner with auto toolbox-feedback, custom_prompt.md & manifest."""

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
            app_key="language",
            settings=settings,
            proposal_fence_tag=PROPOSAL_FENCE_TAG,
            proposal_registry=registry,
            backend="docker",
            enable_feedback=True,
            inject_custom_prompt=True,
            inject_proposal_instructions=False,
            write_manifest=True,
            default_timeout="6m",
            sentry_release=settings.sentry_release or detect_git_release("language-lab", app_root),
            repo_root=repo_root,
            capabilities={
                "gemini_configured": bool(settings.gemini_api_key),
                "youtube_search_configured": bool(settings.youtube_api_key),
                "accent_model": settings.accent_model,
                "fast_accent_model": settings.fast_accent_model,
                "tts_model": settings.tts_model,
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
        scope_id: str = "admin",
    ) -> tuple[list[str], Path | None, str]:
        """Backwards-compatible wrapper around :meth:`build_docker_cmd`."""
        iso_dir = isolate_gemini_dir
        if iso_dir is None and self.auth_mode_for_role(user_role) == "subscription" and self.users_dir:
            iso_dir = self.users_dir / user_id / "gemini-state" / "admin"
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
            isolate_gemini_dir=iso_dir,
            feedback_dir=feedback_dir,
        )

    async def run_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        if "scope_key" in kwargs and "scope_id" not in kwargs:
            kwargs = dict(kwargs)
            kwargs["scope_id"] = kwargs.pop("scope_key")
        async for ev in self.stream_turn(**kwargs):
            yield ev


# Backwards-compatible alias for callers & tests importing DockerAgyRunner
DockerAgyRunner = LanguageAgentRunner
