"""Shared FastAPI route dependencies and runtime helpers for Picks."""

from __future__ import annotations

from typing import Any

from fastapi import Request, Response
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.config import check_usage_budget
from toolbox_core.proposals import ProposalRegistry

from app.config import Settings
from app.db import PicksDB
from app.sync_hooks import ExternalSyncManager


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> PicksDB:
    return request.app.state.db


def get_sync_mgr(request: Request) -> ExternalSyncManager:
    return request.app.state.sync_mgr


def get_runner(request: Request) -> ToolboxAgentRunner:
    return request.app.state.runner


def get_proposal_registry(request: Request) -> ProposalRegistry:
    return request.app.state.proposal_registry


def get_current_user(request: Request, response: Response) -> dict[str, Any]:
    return request.app.state.current_user(request, response)


def get_monthly_usage_for_budget(db: PicksDB, user_email: str | None) -> dict[str, Any]:
    """Return monthly usage with both ``est_usd`` and ``cost_usd`` for ``toolbox_core.check_usage_budget``."""
    usage = db.monthly_usage(user_email)
    return {**usage, "cost_usd": usage["est_usd"]}


def check_picks_usage_budget(cfg: Settings, db: PicksDB, user: dict[str, Any]) -> None:
    check_usage_budget(cfg, user, lambda email: get_monthly_usage_for_budget(db, email))


def record_ai_usage(
    db: PicksDB,
    user_email: str,
    *,
    workflow: str,
    model: str,
    usage: dict[str, Any] | None,
    auth_mode: str,
) -> None:
    clean_mode = (auth_mode or "api_key").strip().lower()
    if clean_mode == "fallback" and not (usage and any(usage.values())):
        return
    db.record_usage(
        user_email,
        workflow=workflow,
        model=model,
        usage=usage,
        auth_mode=clean_mode,
    )
