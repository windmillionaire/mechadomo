"""AI Giving Advisor routes backed by ``toolbox_core.app_routes.register_advisor_routes``."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, FastAPI, Request

from app.config import Settings
from app.db import Database
from app.prompts import build_advisor_prompt, export_advisor_workspace
from app.proposals import GivingProposalContext
from app.routes.deps import (
    build_user_overview,
    check_usage_limits,
    estimate_cost_usd,
    request_tz,
)
from app.routes.schemas import AdvisorThreadCreateRequest
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.app_routes import TurnPrepResult, register_advisor_routes
from toolbox_core.bridges import BridgeHub
from toolbox_core.preferences import SuitePrefsDB
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.tz import today_in_tz

_OPTIONAL_THREAD_BODY = Body(default=None)


class _GivingAdvisorRunnerProxy(ToolboxAgentRunner):
    """Delegates dynamically to ``app.state.runner`` while preserving ``ToolboxAgentRunner`` hooks."""

    def __init__(self, app: FastAPI) -> None:
        self._app = app

    def auth_mode_for_role(self, user_role: str) -> str:
        target = self._app.state.runner
        if hasattr(target, "auth_mode_for_role") and callable(target.auth_mode_for_role):
            return str(target.auth_mode_for_role(user_role))
        return "api_key"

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
        if user_suite_notes:
            call_kwargs["user_suite_notes"] = user_suite_notes
        if backend is not None:
            call_kwargs["backend"] = backend
        if fallback_prompt is not None and isinstance(target, ToolboxAgentRunner):
            call_kwargs["fallback_prompt"] = fallback_prompt

        async for ev in target.stream_turn(**call_kwargs):
            yield ev


def register_giving_advisor_routes(
    app: FastAPI,
    *,
    cfg: Settings,
    db: Database,
    proposal_registry: ProposalRegistry,
    bridge_hub: BridgeHub,
    get_current_user_dep: Callable[..., Any],
) -> APIRouter:
    """Register Giving Planner's AI Advisor routes via ``toolbox_core.app_routes.register_advisor_routes``."""
    runner_proxy = _GivingAdvisorRunnerProxy(app)

    def _prepare_turn(
        user: dict[str, Any],
        body: Any,
        workspace_dir: Path,
        _thread: dict[str, Any] | None,
        request: Request,
    ) -> TurnPrepResult:
        uid = str(user["id"])
        extra = dict(getattr(body, "model_extra", None) or {})
        timeframe = str(extra.get("timeframe") or "12m")
        raw_year = extra.get("year")
        year = int(raw_year) if raw_year not in (None, "") else None
        channel = str(extra.get("channel") or "all")
        custom_from = str(extra.get("custom_from") or "")
        custom_to = str(extra.get("custom_to") or "")
        client_context = extra.get("client_context")
        if not isinstance(client_context, dict):
            client_context = {}

        prefs_db = getattr(request.app.state, "suite_prefs_db", None)
        ref_today = today_in_tz(request_tz(request, user))
        ov, p_ctx = build_user_overview(
            cfg,
            db,
            user,
            timeframe=timeframe,
            year=year,
            channel=channel,
            custom_from=custom_from,
            custom_to=custom_to,
            reference_date=ref_today,
            suite_prefs_db=prefs_db,
        )
        causes = db.list_causes(uid)
        user_settings = ov["settings"]
        export_advisor_workspace(
            workspace_dir=workspace_dir,
            overview=ov,
            grants=db.list_grants(uid),
            contributions=db.list_contributions(uid),
            orgs=ov["organizations"],
            causes=causes,
            slates=db.list_slates(uid),
            settings=user_settings,
            org_docs=db.list_org_documents_for_user(uid),
            portfolio_context=p_ctx,
        )
        prompt = build_advisor_prompt(
            user_message=body.message.strip(),
            overview=ov,
            causes=causes,
            settings=user_settings,
            portfolio_context=p_ctx,
            client_context=client_context,
        )
        suite_ai_tier = "auto"
        email = str(user.get("email") or "").strip().lower()
        if isinstance(prefs_db, SuitePrefsDB) and email:
            suite_ai_tier = str(prefs_db.get_prefs(email).get("ai_tier") or "auto").strip().lower()
        if suite_ai_tier in {"fast", "deep"}:
            model = cfg.resolve_auto_model(user["role"], workflow="chat", tier=suite_ai_tier)
            effort = "medium"
            for tier_suffix in ("low", "medium", "high", "xhigh"):
                if model.endswith(f"-{tier_suffix}"):
                    effort = tier_suffix
                    break
        else:
            model, effort = cfg.effective_models_for_role(user["role"])
        active_tab = str(client_context.get("active_tab") or getattr(body, "active_tab", "") or "")
        bridges_manifest = bridge_hub.manifest_summary({"portfolio": p_ctx} if p_ctx else None)
        return TurnPrepResult(
            prompt=prompt,
            workspace_dir=workspace_dir,
            model=model,
            effort=effort,
            active_tab=active_tab,
            bridges_status=bridges_manifest,
        )

    def _record_usage(
        user: dict[str, Any],
        used_model: str,
        usage: dict[str, Any],
        *,
        auth_mode: str = "",
    ) -> None:
        resolved_mode = auth_mode or runner_proxy.auth_mode_for_role(str(user.get("role") or "member"))
        cost = estimate_cost_usd(usage, used_model)
        db.record_usage(
            user["id"],
            model=used_model,
            auth_mode=resolved_mode,
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            cached_tokens=int(usage.get("cached_tokens") or 0),
            cost_usd=cost,
        )

    user_dep = Depends(get_current_user_dep)
    compat_router = APIRouter(prefix="/api/advisor")

    @compat_router.get("/threads")
    def list_threads_compat(user: dict[str, Any] = user_dep) -> list[dict[str, Any]]:
        return db.list_threads(str(user["id"]))

    @compat_router.post("/threads", status_code=201)
    def create_thread_compat(
        body: AdvisorThreadCreateRequest | None = _OPTIONAL_THREAD_BODY,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        title = (body.title.strip() if body is not None else "") or "New Giving Audit"
        created = db.create_thread(str(user["id"]), title=title)
        return {**created, "ok": True, "thread": created}

    app.include_router(compat_router)

    return register_advisor_routes(
        app,
        settings=cfg,
        get_current_user=get_current_user_dep,
        runner=runner_proxy,
        proposal_registry=proposal_registry,
        store=db,
        owner_key_fn=lambda user: str(user["id"]),
        scope_id_builder=lambda user, _tid: str(user["id"]),
        proposal_context_builder=lambda user: GivingProposalContext(user_id=user["id"], db=db),
        prepare_turn=_prepare_turn,
        default_thread_title="New Giving Audit",
        check_budget=lambda user, auth_mode: check_usage_limits(cfg, db, user, auth_mode=auth_mode),
        record_usage=_record_usage,
        filter_unregistered_proposals=True,
        suite_prefs_db=getattr(app.state, "suite_prefs_db", None),
    )
