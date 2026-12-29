"""Tax Checkup AI Advisor runner built on toolbox_core.agent_runner.ToolboxAgentRunner."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.config import Settings
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.bridges import BridgeHub
from toolbox_core.proposals import ProposalRegistry

REPO_ROOT = Path(__file__).resolve().parents[3]


class TaxAgentRunner(ToolboxAgentRunner):
    """Thin Tax Checkup wrapper over ToolboxAgentRunner with legacy _build_docker_cmd compat."""

    def __init__(
        self,
        settings: Settings,
        *,
        proposal_registry: ProposalRegistry | None = None,
        bridge_hub: BridgeHub | None = None,
        capabilities: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            app_key="tax",
            settings=settings,
            proposal_fence_tag="tax-proposal",
            proposal_registry=proposal_registry,
            bridge_hub=bridge_hub,
            backend="docker",
            enable_feedback=True,
            inject_custom_prompt=True,
            inject_proposal_instructions=False,
            write_manifest=True,
            default_timeout="8m",
            default_memory="2g",
            default_cpus="1.5",
            repo_root=REPO_ROOT,
            capabilities=capabilities
            or {
                "advisor": True,
                "proposals": True,
                "proposal_undo": True,
                "multimodal_extract": True,
                "entity_extract": True,
                "bridges": ["portfolio", "giving", "spending"],
            },
        )
        self.settings = settings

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
    ) -> tuple[list[str], Path | None, str]:
        """Backwards-compatible helper delegating to ToolboxAgentRunner.build_docker_cmd."""
        return self.build_docker_cmd(
            container_name=container_name,
            user_id=user_id,
            user_role=user_role,
            scope_id=f"tax:{user_id}",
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


# Preserve legacy symbol name imported by existing tests and callers.
DockerAgyRunner = TaxAgentRunner
