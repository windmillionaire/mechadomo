"""Sandboxed AI Memory Coach runner built on ToolboxAgentRunner."""

from __future__ import annotations

from pathlib import Path

from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.proposals import ProposalRegistry

from app.config import Settings
from app.proposals import PROPOSAL_FENCE_TAG


class MemoryAgentRunner(ToolboxAgentRunner):
    def __init__(
        self,
        settings: Settings,
        *,
        proposal_registry: ProposalRegistry,
    ) -> None:
        super().__init__(
            app_key="memory",
            settings=settings,
            proposal_registry=proposal_registry,
            proposal_fence_tag=PROPOSAL_FENCE_TAG,
            inject_proposal_instructions=False,
            backend="docker",
            enable_feedback=True,
            inject_custom_prompt=True,
            write_manifest=True,
            default_timeout="5m",
            default_memory="1g",
            default_cpus="1.0",
            default_pids_limit=128,
            repo_root=Path(__file__).resolve().parents[3],
            capabilities=[
                "fsrs_review",
                "all_decks",
                "cloze_cards",
                "tts_audio",
                "leech_care",
            ],
        )
