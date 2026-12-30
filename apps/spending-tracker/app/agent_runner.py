"""Spending Tracker AI runner built on toolbox_core.agent_runner.ToolboxAgentRunner."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from app.config import Settings
from app.prompts import build_categorize_chunk_prompt, extract_categorize_json
from toolbox_core.agent_runner import SwarmItemSpec, ToolboxAgentRunner, _run_cleanup_shielded
from toolbox_core.bridges import BridgeHub
from toolbox_core.proposals import ProposalRegistry


class SpendingAgentRunner(ToolboxAgentRunner):
    """Spending Tracker advisor runner + parallel merchant categorization swarm."""

    def __init__(
        self,
        settings: Settings,
        *,
        proposal_registry: ProposalRegistry | None = None,
        bridge_hub: BridgeHub | None = None,
    ) -> None:
        super().__init__(
            app_key="spending",
            settings=settings,
            proposal_registry=proposal_registry,
            bridge_hub=bridge_hub,
            backend="docker",
            enable_feedback=True,
            inject_custom_prompt=True,
            inject_proposal_instructions=False,
            write_manifest=True,
            proposal_fence_tag="spending-proposal",
            default_timeout="8m",
            default_memory="2g",
            default_cpus="1.5",
            capabilities=(
                "advisor_chat",
                "proposals_with_undo",
                "csv_import",
                "receipt_autofill",
                "categorize_swarm",
                "portfolio_bridge",
                "offline_queue",
            ),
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
        egress_mode: str | None = None,
        proxy_url: str | None = None,
    ) -> tuple[list[str], Path | None, str]:
        """Backwards-compatible wrapper delegating to ``ToolboxAgentRunner.build_docker_cmd``."""
        return self.build_docker_cmd(
            container_name=container_name,
            user_id=user_id,
            user_role=user_role,
            scope_id=f"advisor:{user_id}",
            workspace_dir=workspace_dir,
            prompt=prompt,
            conversation_id=conversation_id,
            model=model,
            effort=effort,
            timeout_str=timeout_str,
            memory=memory,
            cpus=cpus,
            isolate_gemini_dir=isolate_gemini_dir,
            feedback_dir=feedback_dir,
            egress_mode=egress_mode,
            proxy_url=proxy_url,
        )

    async def run_categorize_swarm(
        self,
        *,
        job_id: str,
        user_id: str,
        user_role: str,
        merchant_groups: list[dict[str, Any]],
        categories: list[dict[str, Any]],
    ) -> AsyncIterator[dict[str, Any]]:
        """Fan out parallel managed containers across chunks of unrecognized merchants."""
        if user_id in self._active_swarms:
            yield {
                "type": "error",
                "error": "An AI categorization swarm is already running for your workspace.",
            }
            return

        chunk_size = self.settings.categorize_chunk_size
        max_workers = self.settings.categorize_max_workers
        model = self.settings.categorize_model or "gemini-helium-low"

        chunks = [
            merchant_groups[i : i + chunk_size]
            for i in range(0, len(merchant_groups), chunk_size)
        ]
        total_chunks = len(chunks)
        if total_chunks == 0:
            yield {
                "type": "done",
                "suggestions": [],
                "usage": {},
                "duration_seconds": 0.0,
                "model": model,
                "auth_mode": self.auth_mode_for_role(user_role),
            }
            return

        job_root = self.settings.user_jobs_dir(user_id) / job_id
        all_suggestions: list[dict[str, Any]] = []
        errors: list[str] = []
        seen_tool_idx_by_chunk: dict[int, set[int]] = {}
        web_lookups_by_chunk: dict[int, int] = {}

        def _build_item_spec(idx: int, chunk: list[dict[str, Any]]) -> SwarmItemSpec:
            prompt = build_categorize_chunk_prompt(merchants=chunk, categories=categories)
            return SwarmItemSpec(
                container_name=f"app-run-spending-cat-{job_id}-{idx}",
                workspace_dir=job_root / f"chunk-{idx}" / "workspace",
                prompt=prompt,
                user_id=user_id,
                user_role=user_role,
                scope_id=f"advisor:{user_id}",
                model=model,
                effort="low",
                timeout_str="4m",
                memory="1g",
                cpus="1.0",
                isolate_gemini_dir=job_root / f"chunk-{idx}" / "gemini",
                start_event={
                    "type": "chunk_start",
                    "chunk_index": idx,
                    "total_chunks": total_chunks,
                    "merchant_count": len(chunk),
                },
            )

        def _on_item_event(
            idx: int,
            _chunk: list[dict[str, Any]],
            raw_ev: dict[str, Any],
        ) -> dict[str, Any] | None:
            if raw_ev.get("kind") != "tool":
                return None
            step = raw_ev.get("step") or {}
            tool_name = str(step.get("tool") or "")
            sidx = int(step.get("index") or 0)
            seen = seen_tool_idx_by_chunk.setdefault(idx, set())
            if sidx not in seen and ("search" in tool_name.lower() or "web" in tool_name.lower()):
                seen.add(sidx)
                web_lookups_by_chunk[idx] = web_lookups_by_chunk.get(idx, 0) + 1
                return {
                    "type": "chunk_step",
                    "chunk_index": idx,
                    "tool": tool_name,
                    "detail": str(step.get("detail") or ""),
                }
            return None

        def _on_item_done(
            idx: int,
            _chunk: list[dict[str, Any]],
            item_result: dict[str, Any],
        ) -> dict[str, Any]:
            parsed = extract_categorize_json(str(item_result.get("text") or ""))
            rc = item_result.get("returncode")
            if rc != 0 and not parsed:
                err_msg = (
                    str(item_result.get("error") or "")
                    or str(item_result.get("stderr") or "").strip()[-240:]
                    or f"exit {rc}"
                )
                errors.append(f"Worker {idx + 1}: {err_msg}")
                return {"type": "chunk_error", "chunk_index": idx, "error": err_msg}
            all_suggestions.extend(parsed)
            return {
                "type": "chunk_done",
                "chunk_index": idx,
                "total_chunks": total_chunks,
                "classified_count": len(parsed),
                "web_lookups": web_lookups_by_chunk.get(idx, 0),
            }

        def _on_item_error(
            idx: int,
            _chunk: list[dict[str, Any]],
            exc: Exception,
        ) -> dict[str, Any]:
            errors.append(f"Worker {idx + 1}: {exc}")
            return {"type": "chunk_error", "chunk_index": idx, "error": str(exc)}

        def _on_swarm_done(summary: dict[str, Any]) -> dict[str, Any]:
            return {
                "type": "done",
                "suggestions": all_suggestions,
                "errors": errors,
                "usage": summary["usage"],
                "model": model,
                "auth_mode": summary["auth_mode"] or self.auth_mode_for_role(user_role),
                "duration_seconds": summary["duration_seconds"],
            }

        stream = self.run_managed_swarm(
            swarm_key=user_id,
            items=chunks,
            max_workers=max_workers,
            build_item_spec=_build_item_spec,
            job_root=job_root,
            start_event={
                "type": "swarm_start",
                "job_id": job_id,
                "model": model,
                "total_merchants": len(merchant_groups),
                "total_chunks": total_chunks,
                "max_workers": min(max_workers, total_chunks),
            },
            on_item_event=_on_item_event,
            on_item_done=_on_item_done,
            on_item_error=_on_item_error,
            on_swarm_done=_on_swarm_done,
            already_running_error="An AI categorization swarm is already running for your workspace.",
        )
        try:
            async for ev in stream:
                yield ev
        finally:
            aclose = getattr(stream, "aclose", None)
            if callable(aclose):
                await _run_cleanup_shielded(aclose())


# Backwards-compatible alias for existing callers & unit tests
DockerAgyRunner = SpendingAgentRunner
