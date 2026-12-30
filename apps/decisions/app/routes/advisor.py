"""AI Adviser thread, SSE streaming, cancel, and proposal routes backed by toolbox_core.app_routes."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request

from app.db import new_id
from app.prompts import (
    StreamingProposalSanitizer,
    build_advisor_prompt,
    extract_proposals_from_response,
)
from app.proposals import PROPOSAL_FENCE_TAG, DecisionsProposalContext
from app.routes.deps import (
    check_usage_limits,
    export_user_workspace,
    get_current_user,
    user_tz,
    validate_date,
)
from toolbox_core.agent_runner import ToolboxAgentRunner, format_recovery_transcript
from toolbox_core.app_routes import TurnPrepResult, register_advisor_routes
from toolbox_core.overrides import load_custom_prompt
from toolbox_core.proposals import ProposalError, ProposalUndoExpiredError
from toolbox_core.tz import today_iso_in_tz


class _DecisionsRunnerProxy(ToolboxAgentRunner):
    """Delegates dynamically to ``app.state.coach`` across ``stream_turn`` and legacy test fakes."""

    def __init__(self, app: FastAPI) -> None:
        self._app = app

    def auth_mode_for_role(self, user_role: str) -> str:
        target = self._app.state.coach
        if hasattr(target, "auth_mode_for_role") and callable(target.auth_mode_for_role):
            return str(target.auth_mode_for_role(user_role))
        return "subscription" if user_role == "admin" else "api_key"

    async def cancel(self, scope_id: str) -> bool:
        target = self._app.state.coach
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
        target = self._app.state.coach
        if hasattr(target, "stream_turn") and callable(target.stream_turn):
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


def register_decisions_advisor_routes(app: FastAPI) -> APIRouter:
    """Register Decisions' AI Adviser routes via ``toolbox_core.app_routes.register_advisor_routes``."""
    cfg = app.state.settings
    db = app.state.db
    proposal_registry = app.state.proposal_registry
    current_user_dep = app.state.current_user

    # Thin compatibility route preserving top-level ``result`` alongside ``data`` on undo
    # for the current Decisions frontend bundle until Phase 7 migrates it to createAdvisorController.
    compat_router = APIRouter()

    @compat_router.post("/api/advisor/proposals/{proposal_id}/undo")
    def undo_proposal_compat(
        proposal_id: str,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        with db.transaction():
            prop = db.get_proposal(uid, proposal_id)
            if not prop:
                raise HTTPException(status_code=404, detail="Proposal not found.")
            ctx = DecisionsProposalContext(
                user_id=uid,
                db=db,
                default_decision_id=str(prop.get("decision_id") or ""),
            )
            try:
                res = proposal_registry.undo_applied(prop, context=ctx)
            except ProposalUndoExpiredError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except ProposalError as exc:
                cause = exc.__cause__
                if isinstance(cause, HTTPException):
                    raise cause from exc
                if isinstance(cause, ProposalError):
                    raise HTTPException(status_code=cause.status_code, detail=str(cause)) from exc
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

            updated_env = res["proposal"]
            data = dict(res.get("data") or {})
            marked = db.mark_proposal(
                uid,
                proposal_id,
                "undone",
                data,
                undo_payload=None,
                meta=updated_env.get("meta"),
                applied_at=str(updated_env.get("applied_at") or ""),
            )
            return {
                "ok": True,
                "proposal": marked or updated_env,
                "summary": res.get("summary", ""),
                "data": data,
                "result": data,
                "refresh_hints": list(res.get("refresh_hints") or []),
            }

    app.include_router(compat_router)

    def _prepare_turn(
        user: dict[str, Any],
        body: Any,
        _workspace_dir: Path,
        thread: dict[str, Any] | None,
        request: Request,
    ) -> TurnPrepResult:
        uid = user["id"]
        profile = db.get_profile(uid)
        tz = user_tz(request, db, uid, profile, user=user)
        today_str = validate_date(getattr(body, "today", ""), fallback=today_iso_in_tz(tz))
        req_dec_id = str(getattr(body, "decision_id", "") or "").strip()
        target_dec_id = (req_dec_id or str((thread or {}).get("decision_id") or "")).strip()
        request.state.advisor_decision_id = target_dec_id

        tid = str((thread or {}).get("id") or "")
        all_msgs = db.list_messages(uid, tid) if tid else []
        prior_msgs = all_msgs[:-1] if all_msgs else []
        is_followup = bool((thread or {}).get("conversation_id") and prior_msgs)
        if tid and target_dec_id and target_dec_id != str((thread or {}).get("decision_id") or ""):
            db.update_thread(uid, tid, decision_id=target_dec_id)

        ws, active_bundle, active_analysis, calibration, all_decisions = export_user_workspace(
            db, cfg, uid, today_str, active_decision_id=target_dec_id
        )
        coach = app.state.coach
        uses_shared_runner = hasattr(coach, "stream_turn")
        custom_prompt = "" if uses_shared_runner else load_custom_prompt(cfg.data_dir)
        msg_text = str(body.message).strip()
        prompt = build_advisor_prompt(
            user_message=msg_text,
            active_decision=active_bundle,
            active_analysis=active_analysis,
            calibration=calibration,
            all_decisions=all_decisions,
            is_followup=is_followup,
            custom_prompt=custom_prompt,
        )

        def _build_recovery_prompt() -> str:
            full_prompt = build_advisor_prompt(
                user_message=msg_text,
                active_decision=active_bundle,
                active_analysis=active_analysis,
                calibration=calibration,
                all_decisions=all_decisions,
                is_followup=False,
                custom_prompt=custom_prompt,
            )
            transcript = format_recovery_transcript(prior_msgs)
            return f"{transcript}\n\n{full_prompt}" if transcript else full_prompt

        return TurnPrepResult(
            prompt=prompt,
            workspace_dir=ws,
            active_tab=str(getattr(body, "active_tab", "") or "").strip() or "work",
            fallback_prompt=_build_recovery_prompt,
        )

    def _enrich_proposals(
        raw_props: list[dict[str, Any]],
        _user: dict[str, Any],
        request: Request,
    ) -> list[dict[str, Any]]:
        target_dec_id = str(getattr(request.state, "advisor_decision_id", "") or "").strip()
        out: list[dict[str, Any]] = []
        for item in raw_props:
            prop = dict(item)
            payload = dict(prop.get("payload") or {}) if isinstance(prop.get("payload"), dict) else {}
            meta = dict(prop.get("meta") or {}) if isinstance(prop.get("meta"), dict) else {}
            eff_dec_id = str(payload.get("decision_id") or target_dec_id or "").strip()
            if eff_dec_id:
                meta["decision_id"] = eff_dec_id
                if prop.get("action") != "create_decision" and not payload.get("decision_id"):
                    payload["decision_id"] = eff_dec_id
            prop["payload"] = payload
            prop["meta"] = meta
            out.append(prop)
        return out

    def _record_usage(
        user: dict[str, Any],
        used_model: str,
        usage: dict[str, Any],
        auth_mode: str = "api_key",
    ) -> None:
        db.record_usage(
            user["id"],
            workflow="advisor_chat",
            model=used_model,
            auth_mode=auth_mode,
            usage=usage,
        )

    return register_advisor_routes(
        app,
        settings=cfg,
        get_current_user=current_user_dep,
        runner=_DecisionsRunnerProxy(app),
        proposal_registry=proposal_registry,
        store=db,
        prefix="/api/advisor",
        owner_key_fn=lambda u: str(u["id"]),
        scope_id_builder=lambda user, _tid: str(user["id"]),
        check_budget=lambda user, auth_mode: check_usage_limits(db, cfg, user, auth_mode),
        prepare_turn=_prepare_turn,
        enrich_proposals=_enrich_proposals,
        proposal_context_builder=lambda user: DecisionsProposalContext(
            user_id=user["id"],
            db=db,
        ),
        default_thread_title="AI Adviser",
        record_usage=_record_usage,
        suite_prefs_db=getattr(app.state, "suite_prefs_db", None),
    )
