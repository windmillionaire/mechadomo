"""AI Portfolio Advisor threads, attachments, zero-leak SSE streaming, and 1-click proposal routes."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request

from app.db import new_id
from app.prompts import (
    StreamingProposalSanitizer,
    build_advisor_prompt,
    extract_proposals_from_response,
)
from app.proposals import PortfolioProposalContext, ensure_canonical_envelope
from app.routes.deps import (
    MAX_UPLOAD_BYTES,
    build_full_overview,
    check_usage_limits,
    get_current_user,
    parse_upload_request,
    request_tz,
    safe_filename,
)
from toolbox_core.agent_runner import ToolboxAgentRunner, format_recovery_transcript
from toolbox_core.app_routes import TurnPrepResult, register_advisor_routes
from toolbox_core.config import format_model_tier_label
from toolbox_core.overrides import load_custom_prompt
from toolbox_core.tz import today_in_tz, today_iso_in_tz
from toolbox_core.uploads import UploadError, process_image_bytes

router = APIRouter()


class _PortfolioRunnerProxy(ToolboxAgentRunner):
    """Dynamic proxy to ``app.state.runner`` preserving ``stream_turn`` and monkeypatched ``run_turn``."""

    def __init__(self, app: FastAPI) -> None:
        self._app = app

    def _target(self) -> Any:
        return self._app.state.runner

    def auth_mode_for_role(self, user_role: str) -> str:
        target = self._target()
        if hasattr(target, "auth_mode_for_role"):
            return str(target.auth_mode_for_role(user_role))
        return "subscription" if user_role == "admin" else "api_key"

    def is_running(self, scope_id: str) -> bool:
        target = self._target()
        return bool(target.is_running(scope_id)) if hasattr(target, "is_running") else False

    async def cancel(self, scope_id: str) -> bool:
        target = self._target()
        return bool(await target.cancel(scope_id)) if hasattr(target, "cancel") else False

    async def stream_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        target = self._target()
        has_stream = hasattr(target, "stream_turn") and callable(target.stream_turn)
        patched_run_turn = "run_turn" in getattr(target, "__dict__", {})
        if has_stream and not patched_run_turn:
            stream_kwargs = dict(kwargs)
            user_id = str(stream_kwargs.get("user_id") or "")
            user_role = str(stream_kwargs.get("user_role") or "member")
            if (
                isinstance(target, ToolboxAgentRunner)
                and "isolate_gemini_dir" not in stream_kwargs
                and self.auth_mode_for_role(user_role) == "subscription"
                and hasattr(self._app.state.settings, "users_dir")
            ):
                stream_kwargs["isolate_gemini_dir"] = (
                    self._app.state.settings.users_dir / user_id / "gemini-state" / "admin"
                )
            if not isinstance(target, ToolboxAgentRunner):
                stream_kwargs.pop("fallback_prompt", None)
            saw_init = False
            model = str(stream_kwargs.get("model") or "")
            conv_id = str(stream_kwargs.get("conversation_id") or "")
            async for ev in target.stream_turn(**stream_kwargs):
                etype = ev.get("type")
                if etype == "status" and (
                    not saw_init or (ev.get("status") == "running" and ev.get("conversation_reset"))
                ):
                    saw_init = True
                    yield {
                        "type": "init",
                        "conversation_id": ev.get("conversation_id", conv_id),
                        "model": ev.get("model", model),
                    }
                yield ev
            return

        # Backwards-compatible adapter for unit tests that monkeypatch `app.state.runner.run_turn`
        steps: list[dict[str, Any]] = []
        chunks: list[str] = []
        sanitizer = StreamingProposalSanitizer("portfolio-proposal")
        conv_id = str(kwargs.get("conversation_id") or "")
        active_model = str(kwargs.get("model") or "")
        final_text = ""
        pre_parsed_proposals: list[dict[str, Any]] = []
        error_text = ""
        usage: dict[str, Any] = {}
        duration = 0.0

        run_kwargs: dict[str, Any] = {
            "scope_key": kwargs.get("scope_id", ""),
            "turn_id": kwargs.get("turn_id") or new_id("c"),
            "user_id": kwargs.get("user_id", ""),
            "user_role": kwargs.get("user_role", "member"),
            "workspace_dir": kwargs.get("workspace_dir"),
            "prompt": kwargs.get("prompt", ""),
            "conversation_id": conv_id,
            "model": active_model,
            "active_tab": kwargs.get("active_tab", ""),
        }
        if "fallback_prompt" in kwargs:
            run_kwargs["fallback_prompt"] = kwargs["fallback_prompt"]

        async for ev in target.run_turn(**run_kwargs):
            kind = ev.get("type")
            if kind == "init":
                if ev.get("conversation_id"):
                    conv_id = str(ev["conversation_id"])
                if ev.get("model"):
                    active_model = str(ev["model"])
                yield ev
            elif kind == "delta":
                piece = str(ev.get("text") or "")
                chunks.append(piece)
                safe_delta, prop_ev = sanitizer.feed_chunk(piece)
                if safe_delta:
                    yield {"type": "delta", "text": safe_delta}
                if prop_ev:
                    yield {"type": "proposal_building", **prop_ev}
            elif kind == "proposal_building":
                yield {"type": "proposal_building", "titles": list(ev.get("titles") or [])}
            elif kind == "step":
                step_obj = ev.get("step") or ev
                steps.append(step_obj)
                yield {"type": "step", "step": step_obj}
            elif kind == "error":
                error_text = str(ev.get("error") or "Advisor error")
                yield {"type": "error", "error": error_text}
            elif kind == "result":
                if ev.get("conversation_id"):
                    conv_id = str(ev["conversation_id"])
                if ev.get("model"):
                    active_model = str(ev["model"])
                final_text = str(ev.get("response") or "") or "".join(chunks)
                if isinstance(ev.get("proposals"), list) and ev["proposals"]:
                    pre_parsed_proposals = list(ev["proposals"])
                error_text = str(ev.get("error") or "") or error_text
                usage = dict(ev.get("usage") or {})
                duration = float(ev.get("duration_seconds") or 0.0)

        if error_text and not final_text:
            yield {"type": "error", "error": error_text}
            return

        tail = sanitizer.flush_chunk()
        if tail:
            yield {"type": "delta", "text": tail}

        clean_md, parsed_proposals = extract_proposals_from_response(final_text)
        if not parsed_proposals and pre_parsed_proposals:
            parsed_proposals = [ensure_canonical_envelope(p) for p in pre_parsed_proposals]

        yield {
            "type": "done",
            "clean_text": clean_md or final_text,
            "proposals": parsed_proposals,
            "steps": steps,
            "model": active_model,
            "conversation_id": conv_id,
            "usage": usage,
            "duration_seconds": duration,
        }


def _proposal_ctx(
    request: Request,
    user: dict[str, Any],
    body: Any = None,
    summary: str = "",
) -> PortfolioProposalContext:
    extra = (getattr(body, "model_extra", None) or {}) if body is not None else {}
    selected_plan_id = str(
        extra.get("selected_plan_id")
        or request.query_params.get("selected_plan_id")
        or ""
    ).strip()
    raw_pricing = str(
        extra.get("pricing_mode")
        or request.query_params.get("pricing_mode")
        or "statement"
    ).strip().lower()
    pricing_mode = "live" if raw_pricing == "live" else "statement"
    tz = request_tz(request, user)
    return PortfolioProposalContext(
        user_id=user["id"],
        user_email=str(user.get("email") or ""),
        db=request.app.state.db,
        market=request.app.state.market,
        suite_prefs_db=getattr(request.app.state, "suite_prefs_db", None),
        today_iso=today_iso_in_tz(tz),
        today_date=today_in_tz(tz),
        selected_plan_id=selected_plan_id,
        pricing_mode=pricing_mode,
        proposal_summary=summary,
    )


@router.get("/api/chat/thread")
def get_chat_thread(
    request: Request,
    thread_id: str = Query(default=""),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = request.app.state.settings
    db = request.app.state.db
    runner = request.app.state.runner
    prefs_db = getattr(request.app.state, "suite_prefs_db", None)
    suite_ai_tier = (
        str(prefs_db.get_prefs(user["email"]).get("ai_tier") or "auto")
        if prefs_db is not None
        else "auto"
    )
    thread = db.get_chat_thread(user["id"], thread_id) if thread_id else None
    if not thread:
        thread = db.get_or_create_default_thread(user["id"])
    messages = db.list_chat_messages(user["id"], thread["id"])
    threads = db.list_chat_threads(user["id"])
    resolved_model = cfg.resolve_auto_model(user["role"], workflow="chat", tier=suite_ai_tier)
    return {
        "thread": thread,
        "threads": threads,
        "messages": messages,
        "is_running": runner.is_running(f"chat:{user['id']}"),
        "default_model": format_model_tier_label(resolved_model),
    }


@router.post("/api/chat/reset")
def reset_chat(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    db = request.app.state.db
    thread = db.reset_chat_thread(user["id"])
    return {"thread": thread, "threads": db.list_chat_threads(user["id"]), "messages": []}


@router.delete("/api/chat/threads/{thread_id}")
def delete_chat_thread(
    request: Request,
    thread_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = request.app.state.db
    if not db.delete_chat_thread(user["id"], thread_id):
        raise HTTPException(status_code=404, detail="Thread not found.")
    next_thread = db.get_or_create_default_thread(user["id"])
    return {
        "ok": True,
        "thread": next_thread,
        "threads": db.list_chat_threads(user["id"]),
        "messages": db.list_chat_messages(user["id"], next_thread["id"]),
    }


@router.post("/api/chat/attachments")
async def upload_chat_attachment(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = request.app.state.settings
    _fields, uploaded_file = await parse_upload_request(request, allow_json=False)
    if uploaded_file is None:
        raise HTTPException(status_code=400, detail="Attachment file is required.")
    raw_bytes, raw_filename, _raw_mime = uploaded_file
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Attachment is empty.")
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Attachment exceeds 25 MB limit.")

    orig_name = safe_filename(raw_filename or "attachment.png")
    ext = Path(orig_name).suffix.lower()
    allowed_exts = {".png", ".jpg", ".jpeg", ".webp", ".heic", ".heif", ".txt", ".md", ".pdf", ".csv"}
    if ext not in allowed_exts:
        raise HTTPException(status_code=400, detail=f"Unsupported attachment type: {ext}")

    att_id = new_id("att")

    def _save_attachment() -> str:
        ws_dir = cfg.user_workspace_dir(user["id"]) / "advisor"
        att_dir = ws_dir / "attachments"
        att_dir.mkdir(parents=True, exist_ok=True)
        out_name = f"{att_id}_{orig_name}"
        payload = raw_bytes
        if ext in {".heic", ".heif"}:
            payload, out_ext, _mime = process_image_bytes(raw_bytes, ext)
            out_name = f"{att_id}_{Path(orig_name).stem}{out_ext}"
        out_path = att_dir / out_name
        out_path.write_bytes(payload)
        os.chmod(out_path, 0o600)
        return out_name

    try:
        out_name = await asyncio.to_thread(_save_attachment)
    except UploadError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "attachment": {
            "id": att_id,
            "filename": orig_name,
            "relpath": f"attachments/{out_name}",
        }
    }


def register_portfolio_advisor_routes(app: FastAPI) -> None:
    """Register Portfolio Planner's canonical advisor routes via toolbox_core."""
    cfg = app.state.settings
    db = app.state.db
    proposal_registry = app.state.proposal_registry
    proxy_runner = _PortfolioRunnerProxy(app)

    def _check_budget(user: dict[str, Any], auth_mode: str, request: Request) -> None:
        check_usage_limits(request.app.state.settings, request.app.state.db, user, auth_mode=auth_mode)

    def _prepare_turn(
        user: dict[str, Any],
        body: Any,
        _workspace_dir: Any,
        thread: dict[str, Any] | None,
        request: Request,
    ) -> TurnPrepResult:
        cur_cfg = request.app.state.settings
        cur_db = request.app.state.db
        market = request.app.state.market
        runner = request.app.state.runner
        uid = user["id"]
        tid = str((thread or {}).get("id") or body.thread_id or "")

        extra = body.model_extra or {}
        pricing_mode = str(extra.get("pricing_mode") or "statement")
        raw_context = extra.get("context")
        client_context: dict[str, Any] = dict(raw_context) if isinstance(raw_context, dict) else {}
        raw_attachments = extra.get("attachments")
        attachments_in = list(raw_attachments) if isinstance(raw_attachments, list) else []
        active_tab = str(body.active_tab or client_context.get("active_tab") or "").strip()

        ws_dir = cur_cfg.user_workspace_dir(uid) / "advisor"
        ws_dir.mkdir(parents=True, exist_ok=True)
        valid_attachments: list[dict[str, str]] = []
        att_root = (ws_dir / "attachments").resolve()
        for att in attachments_in:
            if not isinstance(att, dict):
                continue
            rel = str(att.get("relpath") or "").strip()
            if not rel:
                continue
            try:
                candidate = (ws_dir / rel).resolve()
                candidate.relative_to(att_root)
                if candidate.is_file():
                    valid_attachments.append(
                        {"filename": str(att.get("filename") or candidate.name), "relpath": rel}
                    )
            except (OSError, ValueError):
                continue

        all_msgs = cur_db.list_chat_messages(uid, tid) if tid else []
        prior_msgs = all_msgs[:-1] if all_msgs else []
        if valid_attachments and all_msgs:
            last_msg = all_msgs[-1]
            if last_msg.get("role") == "user":
                att_names = ", ".join(a["filename"] for a in valid_attachments)
                cur_db.update_message_content(
                    uid,
                    str(last_msg["id"]),
                    f"{body.message.strip()}\n\n_(Attached: {att_names})_",
                )

        overview = build_full_overview(
            cur_db,
            market,
            uid,
            pricing_mode=pricing_mode,
            suite_prefs_db=getattr(request.app.state, "suite_prefs_db", None),
            user_email=str(user.get("email") or ""),
        )
        plans = cur_db.list_rebalance_plans(uid)
        sel_plan_id = str(client_context.get("selected_plan_id") or "").strip()
        active_plan = next((p for p in plans if p["id"] == sel_plan_id), None) if sel_plan_id else None
        if not active_plan:
            active_plan = next((p for p in plans if p["status"] == "active"), plans[0] if plans else None)
        whatif_scenarios = cur_db.list_whatif_scenarios(uid)
        treasury_curve = market.get_treasury_yield_curve()

        prompt = build_advisor_prompt(
            user_message=body.message.strip(),
            overview=overview,
            policy=overview["policy"],
            target_buckets=overview["target_buckets"],
            active_plan=active_plan,
            client_context=client_context,
            attachments=valid_attachments,
            treasury_curve=treasury_curve,
            whatif_scenarios=whatif_scenarios,
            custom_prompt=load_custom_prompt(cur_cfg.data_dir),
        )

        # Drop an up-to-date sanitized portfolio JSON summary inside /workspace for Python verification scripts
        (ws_dir / "portfolio_state.json").write_text(
            json.dumps(
                {
                    "total_value_usd": overview["total_value_usd"],
                    "pricing_mode": overview["pricing_mode"],
                    "allocations": overview["leaf_allocations"],
                    "tax_buckets": overview["tax_buckets"],
                    "guardrails": overview["guardrails"],
                    "policy": overview["policy"],
                    "fee_summary": {
                        "weighted_expense_ratio_pct": (overview.get("fee_summary") or {}).get("weighted_expense_ratio_pct", 0.0),
                        "annual_fee_usd": (overview.get("fee_summary") or {}).get("annual_fee_usd", 0.0),
                        "er_coverage_pct": (overview.get("fee_summary") or {}).get("er_coverage_pct", 0.0),
                    },
                    "top_underlying_stocks": (overview.get("top_underlying_stocks") or [])[:10],
                    "treasury_yield_curve": treasury_curve,
                    "active_checklist": active_plan,
                    "saved_checklists": [
                        {
                            "id": p["id"],
                            "title": p["title"],
                            "status": p["status"],
                            "action_count": len(p.get("actions") or []),
                        }
                        for p in plans
                    ],
                    "whatif_scenarios": [
                        {
                            "id": sc["id"],
                            "name": sc["name"],
                            "ticker": sc["ticker"],
                            "funding_source": sc["funding_source"],
                            "target_account_id": sc.get("target_account_id") or "",
                            "trim_holding_id": sc.get("trim_holding_id") or "",
                            "sizing_mode": sc["sizing_mode"],
                            "sizing_value": sc["sizing_value"],
                            "notes": sc.get("notes") or "",
                            "trade_usd": (sc.get("last_result") or {}).get("trade_usd"),
                            "trade_pct_portfolio": (sc.get("last_result") or {}).get("trade_pct_portfolio"),
                            "effective_pct": ((sc.get("last_result") or {}).get("overlap") or {}).get("total_effective_pct"),
                            "updated_at": sc.get("updated_at") or "",
                        }
                        for sc in whatif_scenarios
                    ],
                    "accounts": [
                        {
                            "id": a["id"],
                            "name": a["name"],
                            "institution": a["institution"],
                            "tax_bucket": a["tax_bucket"],
                            "is_auto_rebalancing": a.get("is_auto_rebalancing", False),
                            "total_value_usd": a["total_value_usd"],
                        }
                        for a in overview["accounts"]
                    ],
                    "holdings": [
                        {
                            "account_name": h["account_name"],
                            "tax_bucket": h["tax_bucket"],
                            "ticker": h["ticker"],
                            "name": h["name"],
                            "asset_kind": h.get("asset_kind", ""),
                            "rebalance_policy": h.get("rebalance_policy", "normal"),
                            "daf_priority": h.get("daf_priority", False),
                            "shares": h["shares"],
                            "value_usd": h["effective_value_usd"],
                            "cost_basis_usd": h["cost_basis_usd"],
                            "unrealized_gain_usd": h["unrealized_gain_usd"],
                            "has_short_term_lots": h["has_short_term_lots"],
                            "splits": h["splits"],
                        }
                        for h in overview["holdings"]
                    ],
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        if hasattr(runner, "prepare_workspace"):
            runner.prepare_workspace(ws_dir, user_role=user["role"], active_tab=active_tab)

        def _build_recovery_prompt() -> str:
            transcript = format_recovery_transcript(prior_msgs)
            return f"{transcript}\n\n{prompt}" if transcript else prompt

        return TurnPrepResult(
            prompt=prompt,
            workspace_dir=ws_dir,
            active_tab=active_tab,
            fallback_prompt=_build_recovery_prompt,
        )

    def _record_usage(
        user: dict[str, Any],
        model: str,
        usage: dict[str, Any],
        request: Request,
        auth_mode: str = "subscription",
    ) -> None:
        request.app.state.db.log_usage(
            user_id=user["id"],
            email=user["email"],
            user_role=user["role"],
            auth_mode=auth_mode,
            workflow="chat",
            model=model,
            usage=usage,
            duration_seconds=0.0,
        )

    register_advisor_routes(
        app,
        settings=cfg,
        get_current_user=get_current_user,
        runner=proxy_runner,
        store=db,
        proposal_registry=proposal_registry,
        prefix="/api/advisor",
        owner_key_fn=lambda user: str(user["id"]),
        scope_id_builder=lambda user, _tid: f"chat:{user['id']}",
        proposal_context_builder=lambda user, request, body: _proposal_ctx(request, user, body=body),
        prepare_turn=_prepare_turn,
        check_budget=_check_budget,
        record_usage=_record_usage,
        default_thread_title="Portfolio Advisor",
        suite_prefs_db=getattr(app.state, "suite_prefs_db", None),
    )
