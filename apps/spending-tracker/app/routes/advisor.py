"""AI Finance Advisor threads, SSE streaming, workspace sanitization, and 10s Undo proposal routes."""

from __future__ import annotations

import asyncio
import csv
import io
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.analytics import compute_overview
from app.db import new_id
from app.parsers import scrub_text
from app.portfolio_bridge import fetch_portfolio_context
from app.prompts import (
    StreamingProposalSanitizer,
    build_advisor_prompt,
    extract_proposals_from_response,
)
from app.proposals import SpendingProposalContext
from app.routes.deps import (
    AppDeps,
    check_spending_usage_budget,
    reapply_rules_to_user_transactions,
    sse_event,
)
from toolbox_core.agent_runner import ToolboxAgentRunner, format_recovery_transcript
from toolbox_core.proposals import ProposalError
from toolbox_core.tz import resolve_request_tz, today_in_tz


class ChatStreamRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=32000)
    thread_id: str = ""
    scope: str = "combined"
    timeframe: str = "12m"
    year: int | None = None
    month: str = ""
    context: dict[str, Any] = Field(default_factory=dict)


class ProposalApplyRequest(BaseModel):
    proposal_id: str = ""
    id: str = ""


class ProposalBatchRequest(BaseModel):
    proposal_ids: list[str] = Field(default_factory=list)


class ProposalDismissRequest(BaseModel):
    proposal_id: str = ""
    proposal_ids: list[str] = Field(default_factory=list)


def write_sanitized_advisor_workspace(
    ws_dir: Path,
    *,
    all_transactions: list[dict[str, Any]],
    overview: dict[str, Any],
    accounts: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    rules: list[dict[str, Any]],
    user_settings: dict[str, Any],
    portfolio_context: dict[str, Any] | None,
) -> None:
    ws_dir.mkdir(parents=True, exist_ok=True)
    csv_buf = io.StringIO()
    writer = csv.writer(csv_buf)
    writer.writerow(
        [
            "id",
            "tx_date",
            "account_name",
            "entity_scope",
            "flow_kind",
            "transfer_subtype",
            "amount_usd",
            "merchant_name",
            "merchant_key",
            "category_slug",
            "category_name",
            "is_one_off",
            "is_opaque",
            "memo",
            "raw_description",
        ]
    )
    for t in all_transactions:
        writer.writerow(
            [
                t["id"],
                t["tx_date"],
                t.get("account_name", ""),
                t.get("entity_scope", "personal"),
                t.get("flow_kind", "expense"),
                t.get("transfer_subtype", ""),
                f"{float(t.get('amount_usd') or 0.0):.2f}",
                scrub_text(t.get("merchant_name") or ""),
                t.get("merchant_key", ""),
                t.get("category_slug") or "",
                t.get("category_name") or "",
                "1" if t.get("is_one_off") else "0",
                "1" if t.get("is_opaque") else "0",
                scrub_text(t.get("memo") or ""),
                scrub_text(t.get("raw_description") or ""),
            ]
        )
    (ws_dir / "transactions.csv").write_text(csv_buf.getvalue(), encoding="utf-8")

    state = {
        "overview": overview,
        "accounts": [
            {
                "id": a["id"],
                "name": a["name"],
                "institution": a["institution"],
                "account_type": a["account_type"],
                "entity_scope": a["entity_scope"],
                "tx_count": a.get("tx_count", 0),
            }
            for a in accounts
        ],
        "categories": [
            {"id": c["id"], "slug": c["slug"], "name": c["name"], "entity_scope": c["entity_scope"]}
            for c in categories
        ],
        "rules_count": len(rules),
        "user_settings": user_settings,
        "portfolio_context": portfolio_context or {},
    }
    (ws_dir / "spending_state.json").write_text(json.dumps(state, indent=2), encoding="utf-8")


def build_advisor_router(deps: AppDeps) -> APIRouter:
    router = APIRouter()
    cfg = deps.settings
    db = deps.db
    runner = deps.runner
    proposal_registry = deps.proposal_registry
    dup_review_manager = deps.duplicate_review_manager
    user_dep = Depends(deps.get_current_user)

    @router.get("/api/chat/threads")
    def list_chat_threads(user: dict[str, Any] = user_dep) -> dict[str, Any]:
        return {"threads": db.list_chat_threads(user["id"])}

    @router.get("/api/chat/thread")
    def get_chat_thread(
        thread_id: str = Query(default=""),
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        thread = db.get_or_create_active_thread(user["id"], thread_id=thread_id)
        messages = db.list_chat_messages(user["id"], thread["id"])
        threads = db.list_chat_threads(user["id"])
        return {"thread": thread, "messages": messages, "threads": threads}

    @router.post("/api/chat/reset")
    def reset_chat_thread(user: dict[str, Any] = user_dep) -> dict[str, Any]:
        thread = db.create_chat_thread(user["id"], title="Finance Advisor")
        return {"thread": thread, "messages": [], "threads": db.list_chat_threads(user["id"])}

    @router.delete("/api/chat/threads/{thread_id}")
    def delete_chat_thread(thread_id: str, user: dict[str, Any] = user_dep) -> dict[str, Any]:
        db.delete_chat_thread(user["id"], thread_id)
        active = db.get_or_create_active_thread(user["id"])
        return {
            "thread": active,
            "messages": db.list_chat_messages(user["id"], active["id"]),
            "threads": db.list_chat_threads(user["id"]),
        }

    @router.post("/api/chat/cancel")
    async def cancel_chat(user: dict[str, Any] = user_dep) -> dict[str, bool]:
        ok = await runner.cancel(f"advisor:{user['id']}")
        return {"cancelled": ok}

    @router.post("/api/chat/stream")
    async def chat_stream(
        request: Request,
        body: ChatStreamRequest,
        user: dict[str, Any] = user_dep,
    ) -> StreamingResponse:
        check_spending_usage_budget(db, cfg, user, auth_mode=runner.auth_mode_for_role(user["role"]))

        thread = db.get_or_create_active_thread(user["id"], thread_id=body.thread_id)
        existing_msgs = db.list_chat_messages(user["id"], thread["id"])
        if not existing_msgs and thread.get("title") in {"", "Finance Advisor"}:
            auto_title = " ".join(body.message.strip().split())[:64]
            if auto_title:
                db.update_chat_thread(user["id"], thread["id"], title=auto_title)
                thread["title"] = auto_title

        user_msg = db.add_chat_message(user["id"], thread["id"], role="user", content=body.message)

        all_txs = db.list_transactions(user["id"], limit=25000)
        accounts = db.list_accounts(user["id"])
        categories = db.list_categories(user["id"])
        rules = db.list_rules(user["id"])
        user_settings = db.get_settings(user["id"])

        dup_reviews = db.list_duplicate_reviews(user["id"])
        ref_today = today_in_tz(resolve_request_tz(request))
        overview = compute_overview(
            all_transactions=all_txs,
            accounts=accounts,
            categories=categories,
            user_settings=user_settings,
            scope=body.scope if body.scope in {"combined", "personal", "llc"} else "combined",
            timeframe=body.timeframe or "12m",
            year=body.year,
            month=body.month,
            duplicate_reviews=dup_reviews,
            require_ai_review=dup_review_manager.enabled,
            today=ref_today,
        )
        overview.pop("unreviewed_duplicate_candidates", None)
        all_time_ov = compute_overview(
            all_transactions=all_txs,
            accounts=accounts,
            categories=categories,
            user_settings=user_settings,
            scope="combined",
            timeframe="all",
            duplicate_reviews=dup_reviews,
            require_ai_review=dup_review_manager.enabled,
            today=ref_today,
        )
        all_time_ov.pop("unreviewed_duplicate_candidates", None)
        portfolio_ctx = await asyncio.to_thread(fetch_portfolio_context, cfg, user["email"])

        ws_dir = cfg.user_workspace_dir(user["id"])
        write_sanitized_advisor_workspace(
            ws_dir,
            all_transactions=all_txs,
            overview=overview,
            accounts=accounts,
            categories=categories,
            rules=rules,
            user_settings=user_settings,
            portfolio_context=portfolio_ctx,
        )

        prompt = build_advisor_prompt(
            user_message=body.message,
            overview=overview,
            all_time_overview=all_time_ov,
            accounts=accounts,
            categories=categories,
            user_settings=user_settings,
            portfolio_context=portfolio_ctx,
            client_context=body.context,
            custom_prompt="",
        )
        model = cfg.resolve_auto_model(user["role"], workflow="chat")
        effort = cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort
        turn_id = new_id("trn")
        active_tab = str((body.context or {}).get("active_tab") or "")
        runner.prepare_workspace(ws_dir, user_role=user["role"], active_tab=active_tab)

        async def event_gen() -> AsyncIterator[str]:
            sanitizer = StreamingProposalSanitizer("spending-proposal")
            streamed_clean = ""
            yield sse_event(
                "meta",
                {
                    "thread_id": thread["id"],
                    "thread_title": thread["title"],
                    "user_message_id": user_msg["id"],
                    "model": model,
                },
            )

            def _build_recovery_prompt() -> str:
                prior = [
                    m for m in db.list_chat_messages(user["id"], thread["id"])
                    if m.get("id") != user_msg.get("id")
                ]
                transcript = format_recovery_transcript(prior)
                return f"{transcript}\n\n{prompt}" if transcript else prompt

            runner_dict = getattr(runner, "__dict__", {})
            legacy_run_turn: Any = runner_dict.get("run_turn")
            if callable(legacy_run_turn):
                turn_stream = legacy_run_turn(
                    scope_key=f"advisor:{user['id']}",
                    turn_id=turn_id,
                    user_id=user["id"],
                    user_role=user["role"],
                    workspace_dir=ws_dir,
                    prompt=prompt,
                    conversation_id=thread.get("agy_conversation_id") or "",
                    model=model,
                    effort=effort,
                    active_tab=active_tab,
                )
            else:
                stream_kwargs: dict[str, Any] = {
                    "scope_id": f"advisor:{user['id']}",
                    "turn_id": turn_id,
                    "user_id": user["id"],
                    "user_role": user["role"],
                    "workspace_dir": ws_dir,
                    "prompt": prompt,
                    "conversation_id": thread.get("agy_conversation_id") or "",
                    "model": model,
                    "effort": effort,
                    "active_tab": active_tab,
                }
                if isinstance(runner, ToolboxAgentRunner):
                    stream_kwargs["fallback_prompt"] = _build_recovery_prompt
                turn_stream = runner.stream_turn(**stream_kwargs)

            async for ev in turn_stream:
                ev_type = ev.get("type")
                if ev_type == "text_delta":
                    chunk = str(ev.get("text") or "")
                    if chunk:
                        streamed_clean += chunk
                        yield sse_event("delta", {"content": streamed_clean, "text": chunk})
                elif ev_type == "delta":
                    safe_content, prop_ev = sanitizer.feed_snapshot(ev.get("content") or "")
                    streamed_clean = safe_content
                    yield sse_event("delta", {"content": safe_content})
                    if prop_ev:
                        yield sse_event("proposal_building", prop_ev)
                elif ev_type in {"tool_start", "tool_end"}:
                    step = dict(ev.get("step") or ev)
                    yield sse_event("step", step)
                elif ev_type == "proposal_building":
                    yield sse_event("proposal_building", ev)
                elif ev_type == "proposals":
                    continue
                elif ev_type == "done":
                    raw_content = str(ev.get("raw_text") or ev.get("content") or "")
                    clean_content, parsed_props = extract_proposals_from_response(raw_content)
                    if ev.get("conversation_id"):
                        db.update_chat_thread(
                            user["id"],
                            thread["id"],
                            agy_conversation_id=ev["conversation_id"],
                        )
                    asst_msg = db.add_chat_message(
                        user["id"],
                        thread["id"],
                        role="assistant",
                        content=clean_content,
                        steps=ev.get("steps") or [],
                        context={
                            "model": ev.get("model", model),
                            "portfolio_connected": bool(portfolio_ctx.get("found")),
                        },
                    )
                    saved_props = [
                        db.create_chat_proposal(
                            user["id"],
                            thread["id"],
                            asst_msg["id"],
                            proposal_type=p["proposal_type"],
                            action=p.get("action") or p["proposal_type"],
                            title=p["title"],
                            summary=p["summary"],
                            payload=p["payload"],
                        )
                        for p in parsed_props
                    ]
                    asst_msg["proposals"] = saved_props
                    usage = ev.get("usage") or {}
                    db.record_usage(
                        user_id=user["id"],
                        email=user["email"],
                        user_role=user["role"],
                        auth_mode=ev.get("auth_mode") or "subscription",
                        workflow="chat",
                        model=ev.get("model") or model,
                        input_tokens=int(usage.get("input_tokens") or 0),
                        output_tokens=int(usage.get("output_tokens") or 0),
                        cached_tokens=int(usage.get("cached_tokens") or 0),
                        duration_seconds=float(ev.get("duration_seconds") or 0.0),
                    )
                    yield sse_event(
                        "done",
                        {
                            "message": asst_msg,
                            "usage": usage,
                            "model": ev.get("model") or model,
                            "duration_seconds": float(ev.get("duration_seconds") or 0.0),
                        },
                    )
                else:
                    yield sse_event(str(ev_type or "status"), ev)

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def _apply_proposal_for_user(user_id: str, proposal_id: str) -> dict[str, Any]:
        prop = db.get_chat_proposal(user_id, proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        if prop["status"] == "applied":
            return {
                "ok": True,
                "proposal": prop,
                "detail": "Already applied.",
                "summary": "Already applied.",
                "refresh_hints": [],
            }
        ctx = SpendingProposalContext(
            db=db,
            user_id=user_id,
            reapply_rules_fn=reapply_rules_to_user_transactions,
        )
        try:
            res = proposal_registry.apply_one(prop, context=ctx, raise_on_error=True)
        except ProposalError as exc:
            cause = exc.__cause__
            if isinstance(cause, ProposalError):
                raise HTTPException(status_code=cause.status_code, detail=str(cause)) from exc
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        norm = res["proposal"]
        saved = db.update_proposal_state(
            user_id,
            proposal_id,
            status=norm["status"],
            applied_at=norm.get("applied_at") or "",
            undo_payload=norm.get("undo_payload"),
            meta=norm.get("meta") or {},
        )
        return {
            "ok": True,
            "proposal": saved or norm,
            "detail": res["summary"],
            "summary": res["summary"],
            "refresh_hints": res.get("refresh_hints") or [],
            "data": res.get("data") or {},
        }

    def _undo_proposal_for_user(user_id: str, proposal_id: str) -> dict[str, Any]:
        prop = db.get_chat_proposal(user_id, proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        ctx = SpendingProposalContext(
            db=db,
            user_id=user_id,
            reapply_rules_fn=reapply_rules_to_user_transactions,
        )
        try:
            res = proposal_registry.undo_applied(prop, context=ctx)
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        norm = res["proposal"]
        saved = db.update_proposal_state(
            user_id,
            proposal_id,
            status=norm["status"],
            meta=norm.get("meta") or {},
        )
        return {
            "ok": True,
            "proposal": saved or norm,
            "detail": res["summary"],
            "summary": res["summary"],
            "refresh_hints": res.get("refresh_hints") or [],
        }

    @router.post("/api/chat/proposals/{proposal_id}/apply")
    def apply_chat_proposal(proposal_id: str, user: dict[str, Any] = user_dep) -> dict[str, Any]:
        return _apply_proposal_for_user(user["id"], proposal_id)

    @router.post("/api/chat/proposals/{proposal_id}/dismiss")
    def dismiss_chat_proposal(proposal_id: str, user: dict[str, Any] = user_dep) -> dict[str, Any]:
        updated = db.update_proposal_status(user["id"], proposal_id, "dismissed")
        if not updated:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        return {"ok": True, "proposal": updated}

    @router.post("/api/advisor/apply-proposal")
    def advisor_apply_proposal(
        body: ProposalApplyRequest,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        pid = (body.proposal_id or body.id).strip()
        if not pid:
            raise HTTPException(status_code=400, detail="proposal_id is required.")
        return _apply_proposal_for_user(user["id"], pid)

    @router.post("/api/advisor/proposals/batch-apply")
    def advisor_batch_apply_proposals(
        body: ProposalBatchRequest,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        applied_count = 0
        failed_count = 0
        refresh_hints: list[str] = []
        for raw_pid in body.proposal_ids:
            pid = str(raw_pid).strip()
            if not pid:
                continue
            try:
                res = _apply_proposal_for_user(user["id"], pid)
                results.append(
                    {
                        "proposal_id": pid,
                        "ok": True,
                        "proposal": res["proposal"],
                        "summary": res["summary"],
                    }
                )
                applied_count += 1
                for hint in res.get("refresh_hints") or []:
                    if hint not in refresh_hints:
                        refresh_hints.append(hint)
            except HTTPException as exc:
                failed_count += 1
                results.append(
                    {
                        "proposal_id": pid,
                        "ok": False,
                        "status_code": exc.status_code,
                        "detail": str(exc.detail),
                    }
                )
        return {
            "ok": failed_count == 0,
            "applied_count": applied_count,
            "failed_count": failed_count,
            "results": results,
            "refresh_hints": refresh_hints,
        }

    @router.post("/api/advisor/proposals/dismiss")
    def advisor_dismiss_proposals(
        body: ProposalDismissRequest,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        ids = [str(pid).strip() for pid in body.proposal_ids if str(pid).strip()]
        if body.proposal_id.strip():
            ids.append(body.proposal_id.strip())
        ids = list(dict.fromkeys(ids))
        if not ids:
            raise HTTPException(status_code=400, detail="proposal_id or proposal_ids is required.")
        dismissed: list[dict[str, Any]] = []
        for pid in ids:
            updated = db.update_proposal_status(user["id"], pid, "dismissed")
            if updated:
                dismissed.append(updated)
        if not dismissed:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        return {"ok": True, "dismissed": dismissed, "proposal": dismissed[0]}

    @router.post("/api/advisor/proposals/{proposal_id}/undo")
    def advisor_undo_proposal(
        proposal_id: str,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        return _undo_proposal_for_user(user["id"], proposal_id)

    return router
