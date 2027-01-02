"""Shared ToolboxAgentRunner wrapper for Study Studio's persistent topic workspaces."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from app.config import Settings
from toolbox_core.agent_runner import ToolboxAgentRunner, turn_user_email_scope
from toolbox_core.sandbox import summarize_tool_step

_summarize_tool_step = summarize_tool_step


class StudyAgentRunner(ToolboxAgentRunner):
    """Study Studio runner backed by ``ToolboxAgentRunner``.

    Automatically wires ``toolbox-feedback`` capture, mtime-cached ``data/custom_prompt.md``
    injection, and secret-free ``/workspace/_toolbox_manifest.json`` generation while
    preserving persistent topic workspaces, admin OAuth isolation, and cancellation.
    """

    def __init__(self, settings: Settings) -> None:
        app_root = Path(__file__).resolve().parents[1]
        repo_root = app_root.parents[1] if len(app_root.parents) >= 2 else app_root
        super().__init__(
            app_key="study",
            settings=settings,
            proposal_fence_tag="study-proposal",
            backend="docker",
            enable_feedback=True,
            inject_custom_prompt=True,
            inject_proposal_instructions=False,
            write_manifest=True,
            default_timeout="10m",
            default_memory="2g",
            default_cpus="1.5",
            default_pids_limit=256,
            agent_image=settings.agent_image,
            sandbox_network=settings.sandbox_network,
            users_dir=settings.users_dir,
            admin_gemini_dir=settings.admin_gemini_dir,
            admin_auth_mode=settings.admin_auth_mode,
            gemini_api_key=settings.gemini_api_key,
            data_dir=settings.data_dir,
            allowlist_file=settings.allowlist_file,
            sentry_release=settings.sentry_release,
            repo_root=repo_root,
            capabilities={
                "python_math_verification": True,
                "photo_graded_practice_tests": True,
                "isolated_html_artifacts": True,
                "dual_port_artifacts": True,
                "gemini_configured": bool(settings.gemini_api_key),
            },
        )

    def _build_docker_cmd(
        self,
        *,
        container_name: str,
        user_id: str,
        user_role: str,
        topic_id: str,
        topic_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
        feedback_dir: Path | None = None,
    ) -> tuple[list[str], Path | None]:
        cmd, env_file_path, _auth_mode = self.build_docker_cmd(
            container_name=container_name,
            user_id=user_id,
            user_role=user_role,
            scope_id=topic_id,
            workspace_dir=topic_dir,
            prompt=prompt,
            conversation_id=conversation_id,
            model=model,
            effort=effort,
            feedback_dir=feedback_dir,
        )
        return cmd, env_file_path

    async def run_turn(
        self,
        *,
        turn_id: str = "",
        user_id: str = "",
        user_email: str = "",
        user_role: str = "member",
        topic_id: str = "",
        topic_dir: Path | None = None,
        prompt: str = "",
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
        active_tab: str = "",
        fallback_prompt: str | Callable[[], str] | None = None,
        user_suite_notes: str = "",
        **_extra: Any,
    ) -> AsyncIterator[dict[str, Any]]:
        """Execute a sandboxed Study Studio turn via ``ToolboxAgentRunner.stream_turn``."""
        if not topic_id or topic_dir is None:
            raise ValueError("topic_id and topic_dir are required for StudyAgentRunner.run_turn")
        with turn_user_email_scope(user_email):
            async for ev in self.stream_turn(
                prompt=prompt,
                scope_id=topic_id,
                user_id=user_id,
                user_role=user_role,
                workspace_dir=topic_dir,
                conversation_id=conversation_id,
                model=model,
                effort=effort,
                active_tab=active_tab,
                turn_id=turn_id,
                fallback_prompt=fallback_prompt,
                user_suite_notes=user_suite_notes,
            ):
                etype = ev.get("type")
                was_reset = bool(ev.get("conversation_reset"))
                if etype == "status":
                    status = str(ev.get("status") or "")
                    if status == "running":
                        yield {
                            "type": "init",
                            "conversation_id": str(ev.get("conversation_id") or ""),
                            "model": str(ev.get("model") or model),
                        }
                    elif status == "cancelled":
                        yield {
                            "type": "result",
                            "conversation_id": str(ev.get("conversation_id") or conversation_id),
                            "status": "CANCELLED",
                            "response": str(ev.get("content") or ""),
                            "error": "Turn cancelled.",
                            "usage": {},
                            "usage_is_cumulative": bool(conversation_id) and not was_reset,
                            "duration_seconds": float(ev.get("duration_seconds") or 0.0),
                        }
                elif etype == "text_delta":
                    yield {"type": "delta", "text": str(ev.get("text") or "")}
                elif etype == "proposal_building":
                    yield {
                        "type": "proposal_building",
                        "building": bool(ev.get("building")),
                        "count": int(ev.get("count") or 0),
                        "titles": list(ev.get("titles") or []),
                    }
                elif etype == "proposals":
                    yield {"type": "proposals", "items": list(ev.get("items") or [])}
                elif etype in {"tool_start", "tool_end"}:
                    step = ev.get("step")
                    if isinstance(step, dict):
                        yield {"type": "step", "step": step}
                elif etype == "error":
                    yield {"type": "error", "error": str(ev.get("error") or ev.get("message") or "Agent error.")}
                elif etype == "done":
                    raw_usage = ev.get("usage") or {}
                    usage = {
                        "input_tokens": int(raw_usage.get("input_tokens") or 0),
                        "output_tokens": int(raw_usage.get("output_tokens") or 0),
                        "thinking_tokens": int(raw_usage.get("thinking_tokens") or 0),
                        "cache_read_tokens": int(
                            raw_usage.get("cache_read_tokens") or raw_usage.get("cached_tokens") or 0
                        ),
                    }
                    proposals_out = list(ev.get("proposals") or [])
                    resp_text = (
                        str(ev.get("clean_text") or ev.get("content") or "")
                        if proposals_out
                        else str(ev.get("raw_text") or ev.get("content") or "")
                    )
                    yield {
                        "type": "result",
                        "conversation_id": str(ev.get("conversation_id") or conversation_id),
                        "status": "SUCCESS",
                        "response": resp_text,
                        "proposals": proposals_out,
                        "error": "",
                        "usage": usage,
                        "usage_is_cumulative": bool(conversation_id) and not was_reset,
                        "duration_seconds": float(ev.get("duration_seconds") or 0.0),
                    }


# Backwards-compatible alias for callers/tests importing DockerAgyRunner
DockerAgyRunner = StudyAgentRunner
