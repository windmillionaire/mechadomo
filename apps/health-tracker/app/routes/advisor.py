"""AI Health Advisor threads, SSE streaming, proposals, weekly reviews, and evening check-in routes."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import StreamingResponse

from app.db import new_id
from app.parsers import now_in_tz
from app.prompts import (
    StreamingProposalSanitizer,
    build_advisor_prompt,
    build_instant_checkin_content,
    build_today_checkin_context,
    build_weekly_review_prompt,
    extract_proposals_from_response,
)
from app.proposals import (
    ALLOWED_HEALTH_PROPOSAL_ACTIONS,
    PROPOSAL_FENCE_TAG,
    HealthProposalContext,
)
from app.routes.deps import (
    check_usage_limits,
    commit_parsed_items,
    export_user_workspace,
    fire_push_daily_summary,
    fire_push_mark_done,
    get_current_user,
    get_db,
    get_effective_profile,
    get_push,
    get_settings,
    get_suite_prefs_db,
    sanitize_user_ai_error,
    user_tz,
)
from app.routes.schemas import DailyCheckinRequest, ThreadCreateRequest
from toolbox_core.agent_runner import ToolboxAgentRunner, format_recovery_transcript, format_sse_event
from toolbox_core.app_routes import TurnPrepResult, register_advisor_routes
from toolbox_core.overrides import load_custom_prompt
from toolbox_core.sample_workspace import is_sample_user
from toolbox_core.tz import today_in_tz

router = APIRouter()


class _HealthRunnerProxy(ToolboxAgentRunner):
    """Dynamic proxy to ``app.state.runner`` adapting both ``stream_turn`` and test ``run_turn`` fakes."""

    def __init__(self, app: FastAPI) -> None:
        self._app = app

    def _target(self) -> Any:
        return self._app.state.runner

    def auth_mode_for_role(self, user_role: str) -> str:
        target = self._target()
        if hasattr(target, "auth_mode_for_role"):
            return str(target.auth_mode_for_role(user_role))
        return "subscription" if user_role == "admin" else "api_key"

    async def cancel(self, scope_id: str) -> bool:
        target = self._target()
        if hasattr(target, "cancel"):
            return bool(await target.cancel(scope_id))
        return False

    async def stream_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        error_context = str(kwargs.pop("error_context", "advisor") or "advisor")
        target = self._target()
        has_stream = hasattr(target, "stream_turn") and callable(target.stream_turn)
        patched_run_turn = "run_turn" in getattr(target, "__dict__", {})
        if has_stream and not patched_run_turn:
            stream_kwargs = dict(kwargs)
            if not isinstance(target, ToolboxAgentRunner):
                stream_kwargs.pop("fallback_prompt", None)
            acc_clean = ""
            try:
                async for ev in target.stream_turn(**stream_kwargs):
                    etype = ev.get("type")
                    if etype == "text_delta":
                        chunk = str(ev.get("text") or "")
                        if chunk:
                            acc_clean += chunk
                            yield {"type": "delta", "text": chunk, "content": acc_clean}
                    elif etype in {"tool_start", "tool_end"}:
                        yield {"type": "step", "step": ev.get("step") or ev}
                    elif etype == "error":
                        safe_msg = sanitize_user_ai_error(
                            ev.get("error") or ev.get("message") or "",
                            context=error_context,
                        )
                        yield {"type": "error", "error": safe_msg, "message": safe_msg}
                    elif etype == "done":
                        raw_props = [
                            p
                            for p in (ev.get("proposals") or [])
                            if isinstance(p, dict) and p.get("action") in ALLOWED_HEALTH_PROPOSAL_ACTIONS
                        ]
                        yield {
                            **ev,
                            "clean_text": str(ev.get("clean_text") if ev.get("clean_text") is not None else acc_clean),
                            "proposals": raw_props,
                        }
                    else:
                        yield ev
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                safe_msg = sanitize_user_ai_error(exc, context=error_context)
                yield {"type": "error", "error": safe_msg, "message": safe_msg}
            return

        # Backwards-compatible adapter for unit-test FakeRunner classes implementing run_turn()
        sanitizer = StreamingProposalSanitizer(PROPOSAL_FENCE_TAG)
        raw_prompt = str(kwargs.get("prompt", ""))
        suite_notes = str(kwargs.get("user_suite_notes") or "").strip()
        if suite_notes and suite_notes not in raw_prompt:
            raw_prompt = f"{raw_prompt}\n\n## Personal Suite Instructions\n{suite_notes}"
        run_kwargs = {
            "scope_key": kwargs.get("scope_id", ""),
            "turn_id": kwargs.get("turn_id") or new_id("trn"),
            "user_id": kwargs.get("user_id", ""),
            "user_role": kwargs.get("user_role", "member"),
            "workspace_dir": kwargs.get("workspace_dir"),
            "prompt": raw_prompt,
            "conversation_id": kwargs.get("conversation_id", ""),
            "model": kwargs.get("model", ""),
            "effort": kwargs.get("effort", "high"),
            "active_tab": kwargs.get("active_tab", ""),
        }
        try:
            async for ev in target.run_turn(**run_kwargs):
                etype = ev.get("type")
                if etype == "delta":
                    safe_content, prop_ev = sanitizer.feed_snapshot(ev.get("content") or "")
                    yield {"type": "delta", "content": safe_content}
                    if prop_ev:
                        yield {"type": "proposal_building", **prop_ev}
                elif etype == "error":
                    safe_msg = sanitize_user_ai_error(
                        ev.get("error") or ev.get("message") or "",
                        context=error_context,
                    )
                    yield {"type": "error", "error": safe_msg, "message": safe_msg}
                elif etype == "done":
                    clean_md, raw_props = extract_proposals_from_response(ev.get("content") or "")
                    yield {**ev, "clean_text": clean_md, "proposals": raw_props}
                else:
                    yield ev
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            safe_msg = sanitize_user_ai_error(exc, context=error_context)
            yield {"type": "error", "error": safe_msg, "message": safe_msg}


def _make_proposal_ctx(request: Request, user: dict[str, Any]) -> HealthProposalContext:
    db = get_db(request)
    push = get_push(request)
    uid = user["id"]
    tz = user_tz(request, db, uid)

    def _on_checkin_logged(u: str, eff_date: str, eff_tz: str) -> None:
        if is_sample_user(user):
            return
        fire_push_mark_done(push, u, "evening", eff_date)
        fire_push_daily_summary(db, push, u, eff_tz)

    return HealthProposalContext(
        user_id=uid,
        db=db,
        tz=tz,
        today_dt=today_in_tz(tz),
        commit_parsed_items_fn=commit_parsed_items,
        on_checkin_logged=_on_checkin_logged,
    )


def register_health_advisor_routes(app: FastAPI) -> None:
    """Register Health Tracker's canonical advisor routes via toolbox_core."""
    cfg = app.state.settings
    db = app.state.db
    proposal_registry = app.state.proposal_registry
    proxy_runner = _HealthRunnerProxy(app)

    # Preserve legacy top-level thread fields (`th["id"]`) alongside canonical `{"ok": True, "thread": ...}`.
    @app.post("/api/advisor/threads")
    def create_thread_compat(
        request: Request,
        req: ThreadCreateRequest | None = None,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        title = (req.title.strip() if req is not None else "") or "Health Advisor"
        created = get_db(request).create_thread(user["id"], title)
        return {**created, "ok": True, "thread": created}

    def _check_budget(user: dict[str, Any], auth_mode: str, request: Request) -> None:
        check_usage_limits(get_db(request), get_settings(request), user, auth_mode)

    def _prepare_turn(
        user: dict[str, Any],
        body: Any,
        _workspace_dir: Any,
        thread: dict[str, Any] | None,
        request: Request,
    ) -> TurnPrepResult:
        cur_db = get_db(request)
        cur_cfg = get_settings(request)
        uid = user["id"]
        tid = str((thread or {}).get("id") or body.thread_id or "")
        all_msgs = cur_db.list_messages(uid, tid) if tid else []
        prior_msgs = all_msgs[:-1] if all_msgs else []
        is_followup = bool((thread or {}).get("conversation_id") and prior_msgs)

        profile = get_effective_profile(request, cur_db, uid, user=user)
        tz = user_tz(request, cur_db, uid, profile, user=user)
        ws, dashboard = export_user_workspace(cur_db, cur_cfg, uid, tz_name=tz)
        custom_prompt = load_custom_prompt(cur_cfg.data_dir)
        msg_text = body.message.strip()

        is_checkin_thread = (thread or {}).get("kind") == "daily_checkin"
        request.state.health_checkin_followup_day = (
            str((thread or {}).get("checkin_date") or dashboard["today"]) if is_checkin_thread else ""
        )
        checkin_ctx = build_today_checkin_context(dashboard) if is_checkin_thread else ""

        prompt = build_advisor_prompt(
            user_message=msg_text,
            profile=profile,
            dashboard=dashboard,
            is_followup=is_followup,
            custom_prompt=custom_prompt,
            extra_context=checkin_ctx,
        )

        def _build_recovery_prompt() -> str:
            full_prompt = build_advisor_prompt(
                user_message=msg_text,
                profile=profile,
                dashboard=dashboard,
                is_followup=False,
                custom_prompt=load_custom_prompt(cur_cfg.data_dir),
                extra_context=checkin_ctx,
            )
            transcript = format_recovery_transcript(prior_msgs)
            return f"{transcript}\n\n{full_prompt}" if transcript else full_prompt

        return TurnPrepResult(
            prompt=prompt,
            workspace_dir=ws,
            fallback_prompt=_build_recovery_prompt,
        )

    def _enrich_proposals(
        raw_props: list[dict[str, Any]],
        _user: dict[str, Any],
        request: Request,
    ) -> list[dict[str, Any]]:
        tid = str(request.path_params.get("thread_id") or "")
        if not tid:
            return raw_props
        out: list[dict[str, Any]] = []
        for p in raw_props:
            item = dict(p)
            meta = dict(item.get("meta") or {}) if isinstance(item.get("meta"), dict) else {}
            meta.setdefault("thread_id", tid)
            item["meta"] = meta
            out.append(item)
        return out

    def _record_usage(
        user: dict[str, Any],
        model: str,
        usage: dict[str, Any],
        request: Request,
        auth_mode: str = "subscription",
    ) -> None:
        get_db(request).record_usage(
            user["id"],
            workflow="advisor_chat",
            model=model,
            auth_mode=auth_mode,
            usage=usage,
        )

    def _on_turn_done(
        user: dict[str, Any],
        _body: Any,
        done_ev: dict[str, Any],
        thread: dict[str, Any] | None,
        _workspace_dir: Any,
        request: Request,
    ) -> None:
        checkin_day = str(getattr(request.state, "health_checkin_followup_day", "") or "")
        if not checkin_day or not thread:
            return
        props = done_ev.get("proposals") or []
        if any(isinstance(p, dict) and p.get("action") == "log_checkin_items" for p in props):
            return
        uid = user["id"]
        get_db(request).mark_checkin_thread_completed(uid, str(thread["id"]))
        if not is_sample_user(user):
            fire_push_mark_done(get_push(request), uid, "evening", checkin_day)

    register_advisor_routes(
        app,
        settings=cfg,
        get_current_user=get_current_user,
        runner=proxy_runner,
        store=db,
        proposal_registry=proposal_registry,
        prefix="/api/advisor",
        owner_key_fn=lambda user: str(user["id"]),
        scope_id_builder=lambda user, _tid: str(user["id"]),
        proposal_context_builder=lambda user, request, _body: _make_proposal_ctx(request, user),
        prepare_turn=_prepare_turn,
        enrich_proposals=_enrich_proposals,
        on_turn_done=_on_turn_done,
        check_budget=_check_budget,
        record_usage=_record_usage,
        default_thread_title="Health Advisor",
        filter_unregistered_proposals=True,
        suite_prefs_db=getattr(app.state, "suite_prefs_db", None),
    )


@router.get("/api/weekly-reviews")
def list_weekly_reviews(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return {"reviews": get_db(request).list_weekly_reviews(user["id"])}


@router.post("/api/weekly-reviews/generate")
async def generate_weekly_review(
    request: Request, user: dict[str, Any] = Depends(get_current_user)
) -> StreamingResponse:
    cfg = get_settings(request)
    db = get_db(request)
    proxy = _HealthRunnerProxy(request.app)
    uid = user["id"]
    auth_mode = proxy.auth_mode_for_role(user["role"])

    def _prepare() -> tuple[Any, dict[str, Any], str, str, str, str]:
        check_usage_limits(db, cfg, user, auth_mode)
        profile = get_effective_profile(request, db, uid, user=user)
        tz = user_tz(request, db, uid, profile, user=user)
        ws_dir, dash = export_user_workspace(db, cfg, uid, tz_name=tz)
        prompt_txt = build_weekly_review_prompt(
            profile=profile,
            dashboard=dash,
            custom_prompt=load_custom_prompt(cfg.data_dir),
        )
        prefs_db = get_suite_prefs_db(request)
        suite_prefs = prefs_db.get_prefs(user["email"]) if prefs_db is not None else {}
        ai_tier = str(suite_prefs.get("ai_tier") or "auto").strip().lower()
        suite_notes = str(suite_prefs.get("suite_ai_notes") or "").strip()
        mdl = cfg.resolve_auto_model(user["role"], "heavy", tier=ai_tier)
        eff = cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort
        return ws_dir, dash, prompt_txt, mdl, eff, suite_notes

    ws, dashboard, prompt, model, effort, suite_notes = await asyncio.to_thread(_prepare)
    turn_id = new_id("wrev")

    def _persist_done(ev: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], str, str]:
        clean_md = str(ev.get("clean_text") or "")
        raw_proposals = list(ev.get("proposals") or [])
        used_model = str(ev.get("model") or model)
        review = db.create_weekly_review(
            uid,
            week_end_date=dashboard["today"],
            content=clean_md,
            model=used_model,
        )
        saved_props: list[dict[str, Any]] = []
        proposal_thread_id = ""
        if raw_proposals:
            th = db.create_thread(uid, f"Weekly Review ({dashboard['today']})")
            proposal_thread_id = th["id"]
            msg = db.append_message(
                uid,
                th["id"],
                role="assistant",
                content=clean_md,
                proposals=raw_proposals,
                model=used_model,
                auto_title=False,
            )
            saved_props = list(msg.get("proposals") or [])
        db.record_usage(
            uid,
            workflow="weekly_review",
            model=used_model,
            auth_mode=str(ev.get("auth_mode") or auth_mode),
            usage=ev.get("usage"),
        )
        return review, saved_props, proposal_thread_id, used_model

    async def _stream() -> AsyncIterator[str]:
        try:
            async for ev in proxy.stream_turn(
                scope_id=f"{uid}:review",
                turn_id=turn_id,
                user_id=uid,
                user_role=user["role"],
                workspace_dir=ws,
                prompt=prompt,
                model=model,
                effort=effort,
                active_tab="trends",
                user_suite_notes=suite_notes,
                error_context="weekly_review",
            ):
                if ev["type"] == "done":
                    review, saved_props, proposal_thread_id, used_model = await asyncio.to_thread(_persist_done, ev)
                    yield format_sse_event(
                        {
                            "type": "done",
                            "review": review,
                            "proposals": saved_props,
                            "proposal_thread_id": proposal_thread_id,
                            "model": used_model,
                            "duration_seconds": ev.get("duration_seconds", 0),
                        }
                    )
                else:
                    yield format_sse_event(ev)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            safe_msg = sanitize_user_ai_error(exc, context="weekly_review")
            yield format_sse_event({"type": "error", "error": safe_msg, "message": safe_msg})

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/advisor/daily-checkin")
async def start_daily_checkin(
    request: Request,
    req: DailyCheckinRequest | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    cfg = get_settings(request)
    db = get_db(request)
    body = req or DailyCheckinRequest()
    uid = user["id"]

    def _prepare() -> dict[str, Any]:
        profile = db.get_profile(uid)
        tz = user_tz(request, db, uid, profile)
        now_local = now_in_tz(tz)
        today_str = now_local.date().isoformat()
        if body.force_new:
            th = db.create_thread(
                uid,
                title=f"Evening Check-In ({today_str})",
                kind="daily_checkin",
                checkin_date=today_str,
            )
            existing_msgs: list[dict[str, Any]] = []
        else:
            th, _ = db.get_or_create_checkin_thread(uid, today_str)
            existing_msgs = db.list_messages(uid, th["id"])

        if existing_msgs:
            return {
                "reused": True,
                "thread": th,
                "messages": existing_msgs,
                "proposals": db.list_proposals(uid, th["id"]),
            }

        _, dash = export_user_workspace(db, cfg, uid, tz_name=tz)
        content_md, raw_proposals = build_instant_checkin_content(
            profile=profile,
            dashboard=dash,
            current_time_str=now_local.strftime("%H:%M"),
        )
        msg = db.append_message(
            uid,
            th["id"],
            role="assistant",
            content=content_md,
            proposals=raw_proposals,
            model="instant",
            auto_title=False,
        )
        return {
            "reused": False,
            "thread": th,
            "message": msg,
            "proposals": list(msg.get("proposals") or []),
            "content": content_md,
        }

    prep = await asyncio.to_thread(_prepare)
    if prep["reused"]:

        async def _reuse_stream() -> AsyncIterator[str]:
            yield format_sse_event(
                {
                    "type": "reused",
                    "thread": prep["thread"],
                    "messages": prep["messages"],
                    "proposals": prep["proposals"],
                }
            )

        return StreamingResponse(_reuse_stream(), media_type="text/event-stream")

    th = prep["thread"]
    msg = prep["message"]
    saved_props = prep["proposals"]
    content_md = prep["content"]

    async def _instant_stream() -> AsyncIterator[str]:
        yield format_sse_event({"type": "thread", "thread": th})
        yield format_sse_event({"type": "delta", "content": content_md})
        yield format_sse_event(
            {
                "type": "done",
                "thread": th,
                "message": msg,
                "proposals": saved_props,
                "model": "instant",
                "duration_seconds": 0,
                "elapsed_ms": 0,
            }
        )

    return StreamingResponse(
        _instant_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/advisor/daily-checkin/complete")
def complete_daily_checkin(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    tz = user_tz(request, db, uid)
    today_str = today_in_tz(tz).isoformat()
    db.mark_daily_checkin_completed(uid, today_str)
    th = db.get_checkin_thread(uid, today_str)
    if th:
        db.mark_checkin_thread_completed(uid, th["id"])
    if not is_sample_user(user):
        fire_push_mark_done(get_push(request), uid, "evening", today_str)
    return {"ok": True, "date": today_str, "thread_id": th["id"] if th else ""}
