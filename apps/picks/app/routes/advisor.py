"""AI Curator advisor routes backed by ``toolbox_core.app_routes.register_advisor_routes``."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, Request
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.app_routes import TurnPrepResult, register_advisor_routes
from toolbox_core.preferences import SuitePrefsDB
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.tz import today_iso_in_tz

from app.config import Settings
from app.db import VALID_MEDIA, PicksDB
from app.prompts import write_workspace_context
from app.proposals import PicksProposalContext
from app.routes.deps import get_monthly_usage_for_budget, record_ai_usage, resolve_picks_tz
from app.sync_hooks import ExternalSyncManager


def register_picks_advisor_routes(
    app: FastAPI,
    *,
    cfg: Settings,
    db: PicksDB,
    sync_mgr: ExternalSyncManager,
    runner: ToolboxAgentRunner,
    proposal_registry: ProposalRegistry,
    get_current_user_dep: Callable[..., Any],
    suite_prefs_db: SuitePrefsDB | None = None,
) -> APIRouter:
    """Register Picks' AI Curator thread, SSE stream, and proposal routes via ``register_advisor_routes``."""

    def _prepare_turn(
        user: dict[str, Any],
        body: Any,
        workspace_dir: Path,
        thread: dict[str, Any] | None,
        request: Request | None = None,
    ) -> TurnPrepResult:
        raw_medium = str(getattr(body, "medium", "") or "").strip().lower()
        thread_medium = str((thread or {}).get("medium") or "book").strip().lower()
        medium = (
            raw_medium
            if raw_medium in VALID_MEDIA
            else (thread_medium if thread_medium in VALID_MEDIA else "book")
        )
        taste_summaries = {
            m: db.compute_taste_summary(user["email"], m)
            for m in VALID_MEDIA
        }
        raw_trail_id = str(getattr(body, "trail_id", "") or "").strip()
        active_trail = db.get_trail(user["email"], raw_trail_id) if raw_trail_id else None
        tz_name = resolve_picks_tz(request, user, suite_prefs_db)
        write_workspace_context(
            workspace_dir,
            data_dir=cfg.data_dir,
            medium=medium,
            taste_summaries=taste_summaries,
            active_trail=active_trail,
            today_iso=today_iso_in_tz(tz_name),
            timezone=tz_name,
        )
        active_tab = str(getattr(body, "active_tab", "") or "").strip() or "explore"
        return TurnPrepResult(active_tab=active_tab)

    def _record_advisor_usage(
        user: dict[str, Any],
        used_model: str,
        usage: dict[str, Any],
        *,
        auth_mode: str = "",
    ) -> None:
        role = str(user.get("role") or "member")
        resolved_mode = auth_mode or (
            "subscription" if (role == "admin" and cfg.admin_auth_mode != "api_key") else "api_key"
        )
        record_ai_usage(
            db,
            user["email"],
            workflow="advisor_chat",
            model=used_model,
            usage=usage,
            auth_mode=resolved_mode,
        )

    return register_advisor_routes(
        app,
        settings=cfg,
        get_current_user=get_current_user_dep,
        runner=runner,
        proposal_registry=proposal_registry,
        store=db,
        owner_key_fn=lambda user: str(user["email"]),
        proposal_context_builder=lambda user: PicksProposalContext(
            user_email=user["email"],
            db=db,
            sync_mgr=sync_mgr,
        ),
        prepare_turn=_prepare_turn,
        default_thread_title="Curator Chat",
        get_monthly_usage=lambda email: get_monthly_usage_for_budget(db, email),
        record_usage=_record_advisor_usage,
        suite_prefs_db=suite_prefs_db,
    )
