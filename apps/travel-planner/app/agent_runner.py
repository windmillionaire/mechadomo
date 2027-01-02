from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from app.config import Settings
from toolbox_core.agent_runner import ToolboxAgentRunner, turn_user_email_scope
from toolbox_core.sandbox import summarize_tool_step

_summarize_tool_step = summarize_tool_step


class TravelAgentRunner(ToolboxAgentRunner):
    """Sandboxed multi-speaker Travel Planner agent runner built on ``ToolboxAgentRunner``."""

    def __init__(self, settings: Settings) -> None:
        super().__init__(
            app_key="travel",
            settings=settings,
            proposal_fence_tag="travel-proposal",
            extra_fence_tags=("plan_updates",),
            backend="docker",
            enable_feedback=True,
            inject_custom_prompt=True,
            write_manifest=True,
            default_timeout="10m",
            default_memory="2g",
            default_cpus="1.5",
            default_pids_limit=256,
            repo_root=Path(__file__).resolve().parents[3],
            capabilities=[
                "trip_boards",
                "multi_stage_decisions",
                "schedule_itinerary",
                "plan_updates_json",
                "pocket_offline_plan",
                "uploads",
            ],
        )
        self._turn_metadata: dict[str, dict[str, Any]] = {}

    def active_turn_info(self, trip_id: str) -> dict[str, Any] | None:
        info = self._turn_metadata.get(trip_id)
        if not info:
            return None
        return {
            "turn_id": info["turn_id"],
            "user_email": info["user_email"],
            "user_name": info["user_name"],
        }

    def _build_docker_cmd(
        self,
        *,
        container_name: str,
        user_id: str,
        user_role: str,
        trip_id: str,
        trip_dir: Path,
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
            scope_id=trip_id,
            workspace_dir=trip_dir,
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
        user_name: str = "",
        user_role: str = "member",
        trip_id: str = "",
        trip_dir: Path | None = None,
        prompt: str = "",
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
        active_tab: str = "",
        fallback_prompt: str | Callable[[], str] | None = None,
        user_suite_notes: str = "",
        **_extra: Any,
    ) -> AsyncIterator[dict[str, Any]]:
        if not trip_id or trip_dir is None:
            raise ValueError("trip_id and trip_dir are required for TravelAgentRunner.run_turn")
        if self.is_running(trip_id):
            yield {"type": "error", "error": "Another turn is already running in this trip."}
            return

        self._turn_metadata[trip_id] = {
            "turn_id": turn_id,
            "user_email": user_email,
            "user_name": user_name,
        }
        try:
            with turn_user_email_scope(user_email):
                async for ev in self.stream_turn(
                    prompt=prompt,
                    scope_id=trip_id,
                    user_id=user_id,
                    user_role=user_role,
                    workspace_dir=trip_dir,
                    conversation_id=conversation_id,
                    model=model,
                    effort=effort,
                    active_tab=active_tab,
                    turn_id=turn_id,
                    fallback_prompt=fallback_prompt,
                    user_suite_notes=user_suite_notes,
                ):
                    ev_type = ev.get("type")
                    was_reset = bool(ev.get("conversation_reset"))
                    if ev_type == "status":
                        status_name = str(ev.get("status") or "")
                        if status_name == "running":
                            yield {
                                "type": "init",
                                "conversation_id": ev.get("conversation_id", ""),
                                "model": ev.get("model") or model,
                            }
                        elif status_name == "cancelled":
                            yield {
                                "type": "result",
                                "conversation_id": ev.get("conversation_id", conversation_id),
                                "status": "ERROR",
                                "response": ev.get("content", ""),
                                "error": "Turn cancelled.",
                                "usage": {},
                                "usage_is_cumulative": bool(conversation_id) and not was_reset,
                                "duration_seconds": float(ev.get("duration_seconds") or 0.0),
                            }
                    elif ev_type == "text_delta":
                        yield {"type": "delta", "text": str(ev.get("text") or "")}
                    elif ev_type == "proposal_building":
                        yield {
                            "type": "proposal_building",
                            "building": bool(ev.get("building")),
                            "count": int(ev.get("count") or 0),
                            "titles": list(ev.get("titles") or []),
                        }
                    elif ev_type == "proposals":
                        yield {"type": "proposals", "items": list(ev.get("items") or [])}
                    elif ev_type in {"tool_start", "tool_end"}:
                        yield {"type": "step", "step": dict(ev.get("step") or {})}
                    elif ev_type == "done":
                        yield {
                            "type": "result",
                            "conversation_id": ev.get("conversation_id", conversation_id),
                            "status": "SUCCESS",
                            "response": str(ev.get("clean_text") or ev.get("content") or ""),
                            "proposals": list(ev.get("proposals") or []),
                            "error": "",
                            "usage": dict(ev.get("usage") or {}),
                            "usage_is_cumulative": bool(conversation_id) and not was_reset,
                            "duration_seconds": float(ev.get("duration_seconds") or 0.0),
                        }
                    elif ev_type == "error":
                        yield {
                            "type": "result",
                            "conversation_id": conversation_id,
                            "status": "ERROR",
                            "response": "",
                            "error": str(ev.get("error") or ev.get("message") or "Agent error"),
                            "usage": {},
                            "usage_is_cumulative": bool(conversation_id) and not was_reset,
                            "duration_seconds": float(ev.get("duration_seconds") or 0.0),
                        }
        finally:
            self._turn_metadata.pop(trip_id, None)


# Backwards-compatible alias for tests & external imports
DockerAgyRunner = TravelAgentRunner
