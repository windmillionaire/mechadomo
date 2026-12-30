"""AI Guide advisor routes backed by ``toolbox_core.app_routes.register_advisor_routes``."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict

from app.artifact_auth import LearnTokenSigner
from app.config import Settings
from app.db import Database
from app.prompts import list_lesson_artifacts, write_workspace_context
from app.proposals import LearnProposalContext
from app.routes.deps import check_usage_caps, make_proposal_ctx
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.app_routes import TurnPrepResult, register_advisor_routes
from toolbox_core.preferences import SuitePrefsDB
from toolbox_core.proposals import ProposalError, ProposalRegistry


class _LearnApplyProposalAliasPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    proposal: dict[str, Any] | None = None
    proposal_id: str = ""
    id: str = ""
    action: str = ""
    proposal_type: str = ""
    action_type: str = ""
    title: str = ""
    summary: str = ""
    payload: dict[str, Any] | None = None


class _LearnAdvisorRunnerProxy(ToolboxAgentRunner):
    """Delegates dynamically to ``app.state.runner`` while preserving ``ToolboxAgentRunner`` hooks."""

    def __init__(self, app: FastAPI) -> None:
        self._app = app

    def auth_mode_for_role(self, user_role: str) -> str:
        target = self._app.state.runner
        if hasattr(target, "auth_mode_for_role") and callable(target.auth_mode_for_role):
            return str(target.auth_mode_for_role(user_role))
        return "api_key"

    def is_running(self, scope_id: str) -> bool:
        target = self._app.state.runner
        if hasattr(target, "is_running") and callable(target.is_running):
            return bool(target.is_running(scope_id))
        return False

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
        backend: Literal["docker", "gemini_api"] | None = None,
        fallback_prompt: str | Callable[[], str] | None = None,
        user_suite_notes: str = "",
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
        if user_suite_notes and isinstance(target, ToolboxAgentRunner):
            call_kwargs["user_suite_notes"] = user_suite_notes

        async for ev in target.stream_turn(**call_kwargs):
            yield ev


def register_learn_advisor_routes(
    app: FastAPI,
    *,
    cfg: Settings,
    db: Database,
    signer: LearnTokenSigner,
    proposal_registry: ProposalRegistry,
    get_current_user_dep: Callable[..., Any],
    suite_prefs_db: SuitePrefsDB | None = None,
) -> APIRouter:
    """Register Learn's AI Guide routes via ``toolbox_core.app_routes.register_advisor_routes``."""
    runner_proxy = _LearnAdvisorRunnerProxy(app)

    def _thread_list_filter(_user: dict[str, Any], request: Request) -> dict[str, Any] | None:
        raw_lid = (request.query_params.get("lesson_id") or "").strip()
        return {"lesson_id": raw_lid} if raw_lid else None

    def _proposal_ctx(
        user: dict[str, Any],
        _request: Request,
        body: Any = None,
    ) -> LearnProposalContext:
        extra = dict(getattr(body, "model_extra", None) or {}) if body is not None else {}
        raw_lid = extra.get("lesson_id")
        clean_lid = str(raw_lid).strip() if raw_lid else None
        return make_proposal_ctx(cfg, db, signer, user, lesson_id=clean_lid or None)

    def _proposal_error_status(exc: ProposalError, ctx: Any) -> int:
        return int(getattr(ctx, "last_http_status", 0) or exc.status_code)

    def _prepare_turn(
        user: dict[str, Any],
        body: Any,
        workspace_dir: Path,
        thread: dict[str, Any] | None,
    ) -> TurnPrepResult:
        thread_id = str((thread or {}).get("id") or "")
        if thread_id and runner_proxy.is_running(thread_id):
            raise HTTPException(status_code=409, detail="A guide turn is already running on this thread.")

        extra = dict(getattr(body, "model_extra", None) or {})
        raw_lid = extra.get("lesson_id") or (thread.get("lesson_id") if thread else None)
        active_lesson_id = str(raw_lid).strip() if raw_lid else ""
        lesson_bundle = (
            db.get_lesson_bundle(user["id"], active_lesson_id)
            if active_lesson_id
            else None
        )
        eff_workspace = (
            cfg.lesson_dir(user["id"], active_lesson_id)
            if active_lesson_id and lesson_bundle
            else workspace_dir
        )
        atlas_snap = None if lesson_bundle else db.get_atlas_payload(user["id"])["stats"]
        write_workspace_context(
            eff_workspace,
            data_dir=cfg.data_dir,
            lesson_bundle=lesson_bundle,
            atlas_summary=atlas_snap,
        )

        req_model = (getattr(body, "model", "") or "auto").strip()
        resolved_model = "" if req_model in {"", "auto"} else req_model
        artifact_context = str(extra.get("artifact_context") or "").strip()
        build_artifact = bool(extra.get("build_artifact"))

        prompt_parts = [body.message.strip()]
        if suite_prefs_db is not None and user.get("email"):
            app_notes = str(
                suite_prefs_db.get_app_override(str(user["email"]), "learn").get("ai_notes") or ""
            ).strip()
            if app_notes:
                prompt_parts.append(f"\n[Learning preferences: {app_notes}]")
        if artifact_context:
            prompt_parts.append(f"\n[Current interactive artifact state: {artifact_context}]")
        if build_artifact and lesson_bundle:
            prompt_parts.append(
                "\nPlease create a clean, phone-and-desktop-responsive interactive HTML artifact at "
                "`artifacts/<slug>/index.html` and `artifacts/<slug>/meta.json` that makes this topic click visually."
            )
        full_prompt = "\n".join(prompt_parts)
        active_tab = (getattr(body, "active_tab", "") or "").strip() or (
            "explore" if lesson_bundle else ""
        )
        return TurnPrepResult(
            prompt=full_prompt,
            workspace_dir=eff_workspace,
            model=resolved_model,
            effort="medium",
            active_tab=active_tab,
        )

    def _record_usage(
        user: dict[str, Any],
        used_model: str,
        usage: dict[str, Any],
        *,
        auth_mode: str = "",
        body: Any = None,
    ) -> None:
        extra = dict(getattr(body, "model_extra", None) or {}) if body is not None else {}
        build_artifact = bool(extra.get("build_artifact"))
        role = str(user.get("role") or "member")
        resolved_mode = auth_mode or (
            "subscription" if (role == "admin" and cfg.admin_auth_mode != "api_key") else "api_key"
        )
        db.record_usage(
            user["id"],
            workflow="advisor_artifact" if build_artifact else "advisor_chat",
            model=used_model,
            usage=usage,
            auth_mode=resolved_mode,
        )

    def _on_turn_done(
        user: dict[str, Any],
        body: Any,
        done_ev: dict[str, Any],
        thread: dict[str, Any] | None,
        workspace_dir: Path,
    ) -> dict[str, Any] | None:
        final_model = str(done_ev.get("model") or "")
        if thread and thread.get("id") and final_model:
            db.update_advisor_thread(
                user["id"],
                str(thread["id"]),
                conversation_id=str(done_ev.get("conversation_id") or "") or None,
                model=final_model,
            )
        extra = dict(getattr(body, "model_extra", None) or {}) if body is not None else {}
        raw_lid = extra.get("lesson_id") or (thread.get("lesson_id") if thread else None)
        active_lesson_id = str(raw_lid).strip() if raw_lid else ""
        if active_lesson_id and db.get_lesson_bundle(user["id"], active_lesson_id):
            return {
                "artifacts": list_lesson_artifacts(workspace_dir),
                "artifact_token": signer.sign_artifact_scope(user["id"], active_lesson_id),
                "artifact_origin": cfg.artifact_origin,
            }
        return None

    primary_router = register_advisor_routes(
        app,
        settings=cfg,
        get_current_user=get_current_user_dep,
        runner=runner_proxy,
        proposal_registry=proposal_registry,
        store=db,
        owner_key_fn=lambda user: str(user["id"]),
        thread_list_filter=_thread_list_filter,
        proposal_context_builder=_proposal_ctx,
        prepare_turn=_prepare_turn,
        default_thread_title="Curiosity Guide",
        check_budget=lambda user, _auth_mode: check_usage_caps(cfg, db, user),
        record_usage=_record_usage,
        on_turn_done=_on_turn_done,
        proposal_error_status=_proposal_error_status,
        async_apply=True,
        suite_prefs_db=suite_prefs_db,
    )

    def _find_route_endpoint(router: APIRouter, suffix: str) -> Callable[..., Any]:
        stack = list(router.routes)
        while stack:
            route = stack.pop()
            if isinstance(route, APIRoute) and route.path.endswith(suffix):
                return route.endpoint
            nested = getattr(route, "original_router", None)
            if nested is not None and hasattr(nested, "routes"):
                stack.extend(nested.routes)
        raise RuntimeError(f"Expected advisor route ending with {suffix!r} was not registered.")

    apply_endpoint = _find_route_endpoint(primary_router, "/proposals/apply")
    alias_router = APIRouter()

    @alias_router.post("/api/proposals/apply")
    async def apply_proposal_legacy_alias(
        body: _LearnApplyProposalAliasPayload,
        request: Request,
        user: dict[str, Any] = Depends(get_current_user_dep),
    ) -> dict[str, Any]:
        return await apply_endpoint(body=body, request=request, user=user)

    app.include_router(alias_router)
    return primary_router
