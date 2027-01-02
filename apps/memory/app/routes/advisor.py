"""AI Memory Coach advisor route registration."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Request
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.app_routes import register_advisor_routes
from toolbox_core.config import check_usage_budget
from toolbox_core.preferences import SuitePrefsDB, effective_suite_tz
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.tz import resolve_request_tz

from app.config import Settings
from app.db import MemoryDB
from app.prompts import build_system_prompt, export_advisor_workspace
from app.proposals import MemoryProposalContext


def register_memory_advisor_routes(
    app: FastAPI,
    *,
    cfg: Settings,
    db: MemoryDB,
    runner: ToolboxAgentRunner,
    proposal_registry: ProposalRegistry,
    get_current_user: Callable[..., Any],
    suite_prefs_db: SuitePrefsDB,
) -> None:
    def _prepare_turn(user: dict[str, Any], _thread: Any, body: Any, request: Request) -> dict[str, Any]:
        tz_name = resolve_request_tz(request, suite_tz=effective_suite_tz(suite_prefs_db.get_prefs(user["email"])))
        ws_dir = cfg.user_workspace_dir(user["id"])
        export_advisor_workspace(
            db,
            ws_dir,
            user=user,
            tz_name=tz_name,
            proposal_registry=proposal_registry,
        )
        ctx = dict(getattr(body, "context", None) or {})
        return {
            "workspace_dir": ws_dir,
            "active_tab": str(ctx.get("active_tab") or "review"),
            "system_prompt": build_system_prompt(ctx),
        }

    register_advisor_routes(
        app,
        settings=cfg,
        get_current_user=get_current_user,
        runner=runner,
        proposal_registry=proposal_registry,
        store=db,
        owner_key_fn=lambda user: str(user["id"]),
        prepare_turn=_prepare_turn,
        proposal_context_builder=lambda user, _req, _body: MemoryProposalContext(user=user, db=db),
        check_budget=lambda user: check_usage_budget(cfg, user, lambda uid: db.get_monthly_usage(uid)),
        record_usage=lambda user, model, usage: db.record_usage(
            user["id"], workflow="advisor", model=model, usage=usage
        ),
        default_thread_title="Memory Coach",
        filter_unregistered_proposals=True,
        suite_prefs_db=suite_prefs_db,
    )
