"""AI Advisor threads, SSE streaming, cancel, and proposal routes backed by toolbox_core.app_routes."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, FastAPI, Request

from app.db import new_id
from app.prompts import (
    StreamingProposalSanitizer,
    build_advisor_prompt,
    extract_proposals_from_response,
)
from app.proposals import PROPOSAL_FENCE_TAG, FocusProposalContext
from app.routes.deps import (
    check_usage_limits,
    export_user_workspace,
    user_tz,
    validate_date,
)
from app.routes.reminders import resync_user_push_safe
from toolbox_core.agent_runner import ToolboxAgentRunner, format_recovery_transcript
from toolbox_core.app_routes import TurnPrepResult, register_advisor_routes
from toolbox_core.overrides import load_custom_prompt
from toolbox_core.tz import today_iso_in_tz


class _FocusRunnerProxy(ToolboxAgentRunner):
    """Delegates dynamically to ``app.state.runtime.coach`` across ``stream_turn`` and test fakes."""

    def __init__(self, app: FastAPI) -> None:
        self._app = app

    def auth_mode_for_role(self, user_role: str) -> str:
        target = self._app.state.runtime.coach
        if hasattr(target, "auth_mode_for_role") and callable(target.auth_mode_for_role):
            return str(target.auth_mode_for_role(user_role))
        return "subscription" if user_role == "admin" else "api_key"

    async def cancel(self, scope_id: str) -> bool:
        target = self._app.state.runtime.coach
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
        target = self._app.state.runtime.coach
        if isinstance(target, ToolboxAgentRunner) or (
            hasattr(target, "stream_turn") and callable(target.stream_turn)
        ):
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
            if user_suite_notes and isinstance(target, ToolboxAgentRunner):
                stream_kwargs["user_suite_notes"] = user_suite_notes
            async for ev in target.stream_turn(**stream_kwargs):
                if ev.get("type") == "done":
                    yield {
                        **ev,
                        "duration_seconds": ev.get("elapsed_s", ev.get("duration_seconds", 0)),
                    }
                else:
                    yield ev
            return

        # Backwards-compatible adapter for unit-test FakeCoachRunner implementing run_turn()
        sanitizer = StreamingProposalSanitizer(PROPOSAL_FENCE_TAG)
        ws_path = Path(workspace_dir) if workspace_dir is not None else Path(".")
        effective_prompt = prompt
        clean_suite_notes = (user_suite_notes or "").strip()
        if clean_suite_notes and clean_suite_notes not in effective_prompt:
            effective_prompt = f"{effective_prompt}\n\n## Personal Suite Instructions\n{clean_suite_notes}"
        async for ev in target.run_turn(
            scope_key=scope_id,
            turn_id=turn_id or new_id("trn"),
            user_id=user_id,
            user_role=user_role,
            workspace_dir=ws_path,
            prompt=effective_prompt,
            conversation_id=conversation_id,
            model=model,
            effort=effort,
            active_tab=active_tab,
        ):
            ev_type = ev.get("type")
            if ev_type == "delta":
                safe_content, prop_ev = sanitizer.feed_snapshot(str(ev.get("content") or ""))
                yield {"type": "delta", "content": safe_content}
                if prop_ev:
                    yield {"type": "proposal_building", **prop_ev}
            elif ev_type == "cancelled":
                safe_partial, _ = sanitizer.feed_snapshot(str(ev.get("content") or ""))
                yield {
                    "type": "cancelled",
                    "content": safe_partial.strip(),
                    "duration_seconds": ev.get("duration_seconds", 0),
                }
            elif ev_type == "done":
                clean_md, raw_props = extract_proposals_from_response(str(ev.get("content") or ""))
                yield {
                    **ev,
                    "type": "done",
                    "clean_text": clean_md,
                    "proposals": raw_props,
                    "model": str(ev.get("model") or model),
                }
            else:
                yield ev


def register_focus_advisor_routes(app: FastAPI) -> APIRouter:
    """Register Habits' AI Advisor routes via ``toolbox_core.app_routes.register_advisor_routes``."""
    rt = app.state.runtime
    current_user_dep = app.state.current_user

    def _prepare_turn(
        user: dict[str, Any],
        body: Any,
        _workspace_dir: Path,
        thread: dict[str, Any] | None,
        request: Request,
    ) -> TurnPrepResult:
        uid = user["id"]
        profile = rt.db.get_profile(uid)
        tz = user_tz(rt, request, uid, profile)
        today_str = validate_date(getattr(body, "today", ""), fallback=today_iso_in_tz(tz))

        tid = str((thread or {}).get("id") or "")
        all_msgs = rt.db.list_messages(uid, tid) if tid else []
        prior_msgs = all_msgs[:-1] if all_msgs else []
        is_followup = bool((thread or {}).get("conversation_id") and prior_msgs)

        gm = rt.db.get_goal_and_metrics(uid)
        health_bridge_cfg = bool(
            rt.bridge_hub is not None and "health" in rt.bridge_hub.configured_apps()
        )
        if health_bridge_cfg:
            from app.routes.deps import sync_health_metrics_for_user

            sync_health_metrics_for_user(
                rt,
                user,
                gm["metrics"],
                force=False,
                experiments=rt.db.list_experiments(uid),
            )
        ws, analytics = export_user_workspace(rt, uid, today_str, tz_name=tz)
        health_catalog = rt.db.get_cached_health_catalog(uid)
        user_tags = rt.db.list_user_tags(uid)
        reminders = rt.db.list_reminders(uid)
        use_shared_runner = isinstance(rt.coach, ToolboxAgentRunner)
        custom_prompt = "" if use_shared_runner else load_custom_prompt(rt.cfg.data_dir)
        msg_text = str(body.message).strip()

        prompt = build_advisor_prompt(
            user_message=msg_text,
            profile=profile,
            analytics=analytics,
            user_tags=user_tags,
            goal_and_metrics=gm,
            reminders=reminders,
            health_catalog=health_catalog,
            health_bridge_configured=health_bridge_cfg,
            is_followup=is_followup,
            custom_prompt=custom_prompt,
        )

        def _build_recovery_prompt() -> str:
            full_prompt = build_advisor_prompt(
                user_message=msg_text,
                profile=profile,
                analytics=analytics,
                user_tags=user_tags,
                goal_and_metrics=gm,
                reminders=reminders,
                health_catalog=health_catalog,
                health_bridge_configured=health_bridge_cfg,
                is_followup=False,
                custom_prompt=custom_prompt,
            )
            transcript = format_recovery_transcript(prior_msgs)
            return f"{transcript}\n\n{full_prompt}" if transcript else full_prompt

        return TurnPrepResult(
            prompt=prompt,
            workspace_dir=ws,
            active_tab=str(getattr(body, "active_tab", "") or "").strip(),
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
        runner=_FocusRunnerProxy(app),
        proposal_registry=rt.proposal_registry,
        store=rt.db,
        prefix="/api/advisor",
        owner_key_fn=lambda u: str(u["id"]),
        scope_id_builder=lambda user, _tid: str(user["id"]),
        check_budget=lambda user, auth_mode: check_usage_limits(rt, user, auth_mode),
        prepare_turn=_prepare_turn,
        proposal_context_builder=lambda user, request: FocusProposalContext(
            user_id=user["id"],
            db=rt.db,
            today_str=today_iso_in_tz(user_tz(rt, request, user["id"])),
            on_reminders_changed=lambda: resync_user_push_safe(request, user),
        ),
        default_thread_title="Advisor",
        record_usage=_record_usage,
        suite_prefs_db=getattr(app.state, "suite_prefs_db", None),
    )
