"""AI Advisor threads, streaming, usage, and canonical proposal routes backed by toolbox_core.app_routes."""

from __future__ import annotations

import inspect
import json
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, FastAPI, HTTPException, Request

from app.agent_runner import ScheduleAgentRunner
from app.prompts import build_advisor_prompt
from app.proposals import ScheduleProposalContext
from app.routes.deps import (
    build_board_payload,
    check_usage_limits,
    user_today,
)
from toolbox_core.agent_runner import ToolboxAgentRunner, format_recovery_transcript
from toolbox_core.app_routes import TurnPrepResult, register_advisor_routes
from toolbox_core.overrides import load_custom_prompt

router = APIRouter()


class _ScheduleRunnerProxy(ToolboxAgentRunner):
    """Delegates dynamically to ``app.state.runtime.runner`` with Schedule SSE compatibility."""

    def __init__(self, app: FastAPI) -> None:
        self._app = app

    def auth_mode_for_role(self, user_role: str) -> str:
        target = self._app.state.runtime.runner
        if hasattr(target, "auth_mode_for_role") and callable(target.auth_mode_for_role):
            return str(target.auth_mode_for_role(user_role))
        return "subscription" if user_role == "admin" else "api_key"

    async def cancel(self, scope_id: str) -> bool:
        target = self._app.state.runtime.runner
        if hasattr(target, "cancel") and callable(target.cancel):
            return bool(await target.cancel(scope_id))
        return False

    async def stream_turn(
        self,
        *,
        prompt: str,
        scope_id: str,
        user_id: str = "user",
        user_role: str = "member",
        workspace_dir: Path | str | None = None,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
        active_tab: str = "",
        turn_id: str = "",
        timeout_str: str | None = None,
        memory: str | None = None,
        cpus: str | None = None,
        isolate_gemini_dir: Path | str | None = None,
        extra_mounts: Sequence[str | tuple[Path | str, str] | tuple[Path | str, str, str]] = (),
        bridges_status: Mapping[str, Any] | None = None,
        capabilities: Mapping[str, Any] | Sequence[str] | None = None,
        system_prompt: str = "",
        backend: Literal["docker", "gemini_api"] | None = None,
        fallback_prompt: str | Callable[[], str] | None = None,
        user_suite_notes: str = "",
    ) -> AsyncIterator[dict[str, Any]]:
        target = self._app.state.runtime.runner
        stream_kwargs: dict[str, Any] = {
            "prompt": prompt,
            "scope_id": scope_id,
            "user_id": user_id,
            "user_role": user_role,
            "workspace_dir": workspace_dir,
            "conversation_id": conversation_id,
            "model": model,
            "effort": effort,
            "active_tab": active_tab,
        }
        if fallback_prompt is not None and isinstance(target, ToolboxAgentRunner):
            stream_kwargs["fallback_prompt"] = fallback_prompt
        if user_suite_notes:
            if isinstance(target, ToolboxAgentRunner):
                stream_kwargs["user_suite_notes"] = user_suite_notes
            else:
                try:
                    st_params = inspect.signature(target.stream_turn).parameters
                    if "user_suite_notes" in st_params or any(
                        p.kind == inspect.Parameter.VAR_KEYWORD for p in st_params.values()
                    ):
                        stream_kwargs["user_suite_notes"] = user_suite_notes
                except (TypeError, ValueError):
                    pass

        async for ev in target.stream_turn(**stream_kwargs):
            ev_type = ev.get("type")
            if ev_type == "proposals":
                continue
            if ev_type == "done" and ev.get("cancelled"):
                yield {
                    "type": "cancelled",
                    "content": str(ev.get("clean_text") or "").strip(),
                    "duration_seconds": ev.get("duration_seconds", 0),
                }
                continue
            yield ev


def register_schedule_advisor_routes(app: FastAPI) -> APIRouter:
    """Register Schedule's AI Advisor routes via ``toolbox_core.app_routes.register_advisor_routes``."""
    rt = app.state.runtime
    current_user_dep = app.state.current_user

    def _scope_id(user: dict[str, Any], thread_id: str) -> str:
        tid = (thread_id or "").strip()
        return f"{user['id']}:{tid}" if tid else str(user["id"])

    def _prepare_turn(
        user: dict[str, Any],
        body: Any,
        _workspace_dir: Path,
        thread: dict[str, Any] | None,
        request: Request,
    ) -> TurnPrepResult:
        db = rt.db
        cfg = rt.cfg
        runner = rt.runner
        uid = user["id"]
        tid = str((thread or {}).get("id") or "")
        scope_key = _scope_id(user, tid)
        if hasattr(runner, "is_running") and callable(runner.is_running) and runner.is_running(scope_key):
            raise HTTPException(status_code=409, detail="An advisor turn is already running in this thread.")

        today_iso = user_today(request, db, uid)
        board = build_board_payload(db, uid, today_iso=today_iso, start_iso=today_iso, days=7)

        workspace_dir = cfg.user_workspace_dir(uid)
        snapshot_path = workspace_dir / "schedule_snapshot.json"
        snapshot_path.write_text(json.dumps(board, ensure_ascii=False, indent=2), encoding="utf-8")

        all_msgs = db.list_messages(uid, tid) if tid else []
        prior_msgs = all_msgs[:-1] if all_msgs else []
        custom_prompt = "" if isinstance(runner, ScheduleAgentRunner) else load_custom_prompt(cfg.data_dir)
        is_followup = bool((thread or {}).get("conversation_id"))
        msg_text = str(body.message)

        prompt = build_advisor_prompt(
            user_message=msg_text,
            today_iso=today_iso,
            profile=board["profile"],
            active_preset=board["active_preset"],
            days_board=board["days"],
            carryover=board["carryover"],
            backlog=board["backlog"],
            is_followup=is_followup,
            custom_prompt=custom_prompt,
        )

        role = str(user["role"])
        default_model = cfg.admin_default_model if role == "admin" else cfg.member_default_model
        effort = cfg.admin_default_effort if role == "admin" else cfg.member_default_effort
        model = "" if default_model == "auto" else default_model

        def _build_recovery_prompt() -> str:
            full_prompt = build_advisor_prompt(
                user_message=msg_text,
                today_iso=today_iso,
                profile=board["profile"],
                active_preset=board["active_preset"],
                days_board=board["days"],
                carryover=board["carryover"],
                backlog=board["backlog"],
                is_followup=False,
                custom_prompt=custom_prompt,
            )
            transcript = format_recovery_transcript(prior_msgs)
            return f"{transcript}\n\n{full_prompt}" if transcript else full_prompt

        return TurnPrepResult(
            prompt=prompt,
            workspace_dir=workspace_dir,
            model=model,
            effort=effort,
            active_tab=str(getattr(body, "active_tab", "") or "").strip() or "today",
            fallback_prompt=_build_recovery_prompt,
        )

    def _record_usage(
        user: dict[str, Any],
        used_model: str,
        usage: dict[str, Any],
        auth_mode: str = "api_key",
    ) -> None:
        rt.db.record_usage(
            user["id"],
            workflow="advisor_chat",
            model=used_model,
            auth_mode=auth_mode,
            usage=usage,
        )

    return register_advisor_routes(
        app,
        settings=rt.cfg,
        get_current_user=current_user_dep,
        runner=_ScheduleRunnerProxy(app),
        proposal_registry=rt.proposal_registry,
        store=rt.db,
        prefix="/api/advisor",
        owner_key_fn=lambda u: str(u["id"]),
        scope_id_builder=_scope_id,
        check_budget=lambda user, _auth_mode: check_usage_limits(rt.db, rt.cfg, user),
        prepare_turn=_prepare_turn,
        proposal_context_builder=lambda user, request: ScheduleProposalContext(
            user_id=user["id"],
            db=rt.db,
            today_iso=user_today(request, rt.db, user["id"]),
        ),
        default_thread_title="New planning chat",
        record_usage=_record_usage,
        suite_prefs_db=getattr(app.state, "suite_prefs_db", None),
    )
