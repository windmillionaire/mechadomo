"""AI Finance Advisor threads, SSE streaming, workspace sanitization, and 10s Undo proposal routes."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, Query, Request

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
)
from toolbox_core.agent_runner import ToolboxAgentRunner, format_recovery_transcript
from toolbox_core.app_routes import TurnPrepResult, register_advisor_routes
from toolbox_core.proposals import ProposalError
from toolbox_core.tz import resolve_request_tz, today_in_tz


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


class _SpendingRunnerProxy(ToolboxAgentRunner):
    """Dynamic proxy to ``app.state.runner`` preserving ``stream_turn`` and monkeypatched ``run_turn``."""

    def __init__(self, app: FastAPI, fallback_runner: Any) -> None:
        self._app = app
        self._fallback = fallback_runner

    def _target(self) -> Any:
        return getattr(self._app.state, "runner", self._fallback)

    def auth_mode_for_role(self, user_role: str) -> str:
        target = self._target()
        if hasattr(target, "auth_mode_for_role"):
            return str(target.auth_mode_for_role(user_role))
        return "subscription" if user_role == "admin" else "api_key"

    async def cancel(self, scope_id: str) -> bool:
        target = self._target()
        return bool(await target.cancel(scope_id)) if hasattr(target, "cancel") else False

    async def stream_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        target = self._target()
        model = str(kwargs.get("model") or "")
        yield {"type": "meta", "model": model}

        runner_dict = getattr(target, "__dict__", {})
        legacy_run_turn: Any = runner_dict.get("run_turn")
        has_stream = hasattr(target, "stream_turn") and callable(target.stream_turn)

        if callable(legacy_run_turn) or not has_stream:
            fn = legacy_run_turn if callable(legacy_run_turn) else target.run_turn
            sanitizer = StreamingProposalSanitizer("spending-proposal")
            run_kwargs = {
                "scope_key": kwargs.get("scope_id", ""),
                "turn_id": kwargs.get("turn_id") or new_id("trn"),
                "user_id": kwargs.get("user_id", ""),
                "user_role": kwargs.get("user_role", "member"),
                "workspace_dir": kwargs.get("workspace_dir"),
                "prompt": kwargs.get("prompt", ""),
                "conversation_id": kwargs.get("conversation_id", ""),
                "model": model,
                "effort": kwargs.get("effort", "high"),
                "active_tab": kwargs.get("active_tab", ""),
            }
            async for ev in fn(**run_kwargs):
                ev_type = ev.get("type")
                if ev_type == "delta":
                    safe_content, prop_ev = sanitizer.feed_snapshot(ev.get("content") or "")
                    yield {"type": "delta", "content": safe_content}
                    if prop_ev:
                        yield {"type": "proposal_building", **prop_ev}
                elif ev_type == "done":
                    raw_content = str(ev.get("raw_text") or ev.get("content") or "")
                    clean_content, parsed_props = extract_proposals_from_response(raw_content)
                    yield {
                        **ev,
                        "clean_text": clean_content,
                        "proposals": parsed_props,
                    }
                else:
                    yield ev
            return

        stream_kwargs = dict(kwargs)
        if not isinstance(target, ToolboxAgentRunner):
            stream_kwargs.pop("fallback_prompt", None)
        streamed_clean = ""
        async for ev in target.stream_turn(**stream_kwargs):
            ev_type = ev.get("type")
            if ev_type == "text_delta":
                chunk = str(ev.get("text") or "")
                if chunk:
                    streamed_clean += chunk
                    yield {"type": "delta", "content": streamed_clean, "text": chunk}
            elif ev_type in {"tool_start", "tool_end"}:
                yield {"type": "step", "step": dict(ev.get("step") or ev)}
            elif ev_type == "done":
                raw_content = str(ev.get("raw_text") or ev.get("content") or "")
                if raw_content:
                    clean_content, parsed_props = extract_proposals_from_response(raw_content)
                else:
                    clean_content = str(ev.get("clean_text") or streamed_clean)
                    parsed_props = list(ev.get("proposals") or [])
                yield {
                    **ev,
                    "clean_text": clean_content,
                    "proposals": parsed_props,
                }
            else:
                yield ev


def build_advisor_router(deps: AppDeps) -> APIRouter:
    """Thin legacy `/api/chat/{thread,reset}` and thread-delete compatibility endpoints."""
    router = APIRouter()
    db = deps.db
    user_dep = Depends(deps.get_current_user)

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

    return router


def register_spending_advisor_routes(app: FastAPI, deps: AppDeps) -> None:
    """Register Spending Tracker's canonical + `/api/chat` advisor routes via toolbox_core."""
    cfg = deps.settings
    db = deps.db
    dup_review_manager = deps.duplicate_review_manager
    proposal_registry = deps.proposal_registry
    proxy_runner = _SpendingRunnerProxy(app, deps.runner)

    def _check_budget(user: dict[str, Any], auth_mode: str) -> None:
        check_spending_usage_budget(db, cfg, user, auth_mode=auth_mode)

    def _prepare_turn(
        user: dict[str, Any],
        body: Any,
        _workspace_dir: Any,
        thread: dict[str, Any] | None,
        request: Request,
    ) -> TurnPrepResult:
        uid = user["id"]
        tid = str((thread or {}).get("id") or body.thread_id or "")
        extra = body.model_extra or {}
        scope_in = str(extra.get("scope") or "combined")
        timeframe_in = str(extra.get("timeframe") or "12m")
        year_in = extra.get("year")
        month_in = str(extra.get("month") or "")
        raw_context = extra.get("context")
        client_context: dict[str, Any] = dict(raw_context) if isinstance(raw_context, dict) else {}
        active_tab = str(body.active_tab or client_context.get("active_tab") or "").strip()

        all_msgs = db.list_chat_messages(uid, tid) if tid else []
        prior_msgs = all_msgs[:-1] if all_msgs else []

        all_txs = db.list_transactions(uid, limit=25000)
        accounts = db.list_accounts(uid)
        categories = db.list_categories(uid)
        rules = db.list_rules(uid)
        user_settings = db.get_settings(uid)
        dup_reviews = db.list_duplicate_reviews(uid)
        ref_today = today_in_tz(resolve_request_tz(request))

        overview = compute_overview(
            all_transactions=all_txs,
            accounts=accounts,
            categories=categories,
            user_settings=user_settings,
            scope=scope_in if scope_in in {"combined", "personal", "llc"} else "combined",
            timeframe=timeframe_in or "12m",
            year=int(year_in) if isinstance(year_in, int) else None,
            month=month_in,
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
        portfolio_ctx = fetch_portfolio_context(cfg, user["email"])

        ws_dir = cfg.user_workspace_dir(uid)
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
            user_message=body.message.strip(),
            overview=overview,
            all_time_overview=all_time_ov,
            accounts=accounts,
            categories=categories,
            user_settings=user_settings,
            portfolio_context=portfolio_ctx,
            client_context=client_context,
            custom_prompt="",
        )
        model = cfg.resolve_auto_model(user["role"], workflow="chat")
        effort = cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort
        live_runner = getattr(app.state, "runner", deps.runner)
        if hasattr(live_runner, "prepare_workspace"):
            live_runner.prepare_workspace(ws_dir, user_role=user["role"], active_tab=active_tab)

        def _build_recovery_prompt() -> str:
            transcript = format_recovery_transcript(prior_msgs)
            return f"{transcript}\n\n{prompt}" if transcript else prompt

        return TurnPrepResult(
            prompt=prompt,
            workspace_dir=ws_dir,
            model=model,
            effort=effort,
            active_tab=active_tab,
            fallback_prompt=_build_recovery_prompt,
        )

    def _record_usage(
        user: dict[str, Any],
        model: str,
        usage: dict[str, Any],
        auth_mode: str = "subscription",
    ) -> None:
        db.record_usage(
            user_id=user["id"],
            email=user["email"],
            user_role=user["role"],
            auth_mode=auth_mode,
            workflow="chat",
            model=model,
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            cached_tokens=int(usage.get("cached_tokens") or 0),
            duration_seconds=0.0,
        )

    def _proposal_error_status(exc: ProposalError, _ctx: Any) -> int:
        cause = exc.__cause__
        if isinstance(cause, ProposalError):
            return cause.status_code
        return exc.status_code

    register_advisor_routes(
        app,
        settings=cfg,
        get_current_user=deps.get_current_user,
        runner=proxy_runner,
        store=db,
        proposal_registry=proposal_registry,
        prefix="/api/advisor",
        legacy_prefixes=("/api/chat",),
        owner_key_fn=lambda user: str(user["id"]),
        scope_id_builder=lambda user, _tid: f"advisor:{user['id']}",
        proposal_context_builder=lambda user, _req, _body: SpendingProposalContext(
            db=db,
            user_id=user["id"],
            reapply_rules_fn=reapply_rules_to_user_transactions,
        ),
        prepare_turn=_prepare_turn,
        check_budget=_check_budget,
        record_usage=_record_usage,
        proposal_error_status=_proposal_error_status,
        default_thread_title="Finance Advisor",
        include_thread_chat_aliases=True,
    )
