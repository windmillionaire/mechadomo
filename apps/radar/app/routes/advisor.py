"""AI Scout advisor streaming, proposal enrichment, and thread routes backed by toolbox_core.app_routes."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, FastAPI, Request
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.app_routes import register_advisor_routes
from toolbox_core.preferences import SuitePrefsDB
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.tz import today_iso_in_tz

from app.config import Settings
from app.db import RadarDB
from app.prompts import write_workspace_context
from app.proposals import RadarProposalContext, enrich_chat_proposals
from app.routes.deps import resolve_radar_tz


class _RadarAdvisorRunnerProxy(ToolboxAgentRunner):
    """Delegates to ``app.state.runner`` and emits a Places verification status frame before ``done``."""

    def __init__(self, app: FastAPI) -> None:
        self._app = app

    async def cancel(self, scope_id: str) -> bool:
        target = self._app.state.runner
        if hasattr(target, "cancel"):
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
        user_suite_notes: str = "",
        backend: Literal["docker", "gemini_api"] | None = None,
        fallback_prompt: str | Callable[[], str] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        target = self._app.state.runner
        call_kwargs: dict[str, Any] = {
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
        if turn_id:
            call_kwargs["turn_id"] = turn_id
        if timeout_str is not None:
            call_kwargs["timeout_str"] = timeout_str
        if memory is not None:
            call_kwargs["memory"] = memory
        if cpus is not None:
            call_kwargs["cpus"] = cpus
        if isolate_gemini_dir is not None:
            call_kwargs["isolate_gemini_dir"] = isolate_gemini_dir
        if extra_mounts:
            call_kwargs["extra_mounts"] = extra_mounts
        if bridges_status is not None:
            call_kwargs["bridges_status"] = bridges_status
        if capabilities is not None:
            call_kwargs["capabilities"] = capabilities
        if system_prompt:
            call_kwargs["system_prompt"] = system_prompt
        if backend is not None:
            call_kwargs["backend"] = backend
        if fallback_prompt is not None and isinstance(target, ToolboxAgentRunner):
            call_kwargs["fallback_prompt"] = fallback_prompt
        if user_suite_notes:
            try:
                sig_params = inspect.signature(target.stream_turn).parameters
                if "user_suite_notes" in sig_params or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_params.values()
                ):
                    call_kwargs["user_suite_notes"] = user_suite_notes
            except (TypeError, ValueError):
                pass

        async for ev in target.stream_turn(**call_kwargs):
            if ev.get("type") == "done" and ev.get("proposals"):
                yield {
                    "type": "status",
                    "message": "Verifying proposed places with Google Places…",
                }
            yield ev


def register_radar_advisor_routes(
    app: FastAPI,
    *,
    cfg: Settings,
    db: RadarDB,
    get_current_user_dep: Callable[..., Any],
    proposal_registry: ProposalRegistry,
    suite_prefs_db: SuitePrefsDB | None = None,
) -> APIRouter:
    """Register Radar's AI Scout routes via ``toolbox_core.app_routes.register_advisor_routes``."""

    def _prepare_turn(
        user: dict[str, Any],
        body: Any,
        workspace_dir: Path,
        _thread: dict[str, Any] | None,
        request: Request | None = None,
    ) -> None:
        eff_today = (getattr(body, "today", "") or "").strip() or today_iso_in_tz(
            resolve_radar_tz(request, user, suite_prefs_db)
        )
        active_tab = (getattr(body, "active_tab", "") or "").strip() or "now"
        taste_summary = db.build_taste_summary(user["email"])
        places = db.list_places(user["email"])
        events = db.list_events(user["email"], window="all", today_iso=eff_today)
        write_workspace_context(
            workspace_dir,
            data_dir=cfg.data_dir,
            taste_summary=taste_summary,
            places=places,
            events=events,
            active_tab=active_tab,
            today_iso=eff_today,
        )

    async def _enrich_proposals(
        raw_props: list[dict[str, Any]],
        user: dict[str, Any],
    ) -> list[dict[str, Any]]:
        return await asyncio.to_thread(
            enrich_chat_proposals,
            raw_props,
            api_key=cfg.google_places_api_key,
            db=db,
            user_email=user["email"],
        )

    def _record_usage(user: dict[str, Any], used_model: str, usage: dict[str, Any]) -> None:
        db.record_usage(
            user["email"],
            workflow="advisor_chat",
            model=used_model,
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            cached_tokens=int(usage.get("cached_tokens") or 0),
        )

    return register_advisor_routes(
        app,
        settings=cfg,
        get_current_user=get_current_user_dep,
        runner=_RadarAdvisorRunnerProxy(app),
        proposal_registry=proposal_registry,
        store=db,
        proposal_context_builder=lambda user: RadarProposalContext(
            user_email=user["email"],
            db=db,
            google_places_api_key=cfg.google_places_api_key,
        ),
        prepare_turn=_prepare_turn,
        enrich_proposals=_enrich_proposals,
        default_thread_title="AI Scout",
        get_monthly_usage=db.get_monthly_usage,
        record_usage=_record_usage,
        suite_prefs_db=suite_prefs_db,
    )
