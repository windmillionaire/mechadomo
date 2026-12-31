"""Shared FastAPI dependencies and runtime helpers for Decisions routes."""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request, Response

from app.analytics import build_calibration_summary, evaluate_decision
from app.config import Settings, get_suite_apps_for_user
from app.db import DecisionsDB, utc_now_iso
from app.guided import ai_context_bundle
from toolbox_core.auth import DEFAULT_SESSION_MAX_AGE, TokenSigner, is_dev_bypass_allowed
from toolbox_core.bootstrap import build_bootstrap_payload
from toolbox_core.config import check_usage_budget, touch_activity
from toolbox_core.preferences import SuitePrefsDB, effective_suite_tz
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.tz import resolve_request_tz, today_iso_in_tz

SESSION_COOKIE = "decisions_session"
SESSION_MAX_AGE = DEFAULT_SESSION_MAX_AGE
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> DecisionsDB:
    return request.app.state.db


def get_suite_prefs_db(request: Request) -> SuitePrefsDB | None:
    prefs_db = getattr(request.app.state, "suite_prefs_db", None)
    return prefs_db if isinstance(prefs_db, SuitePrefsDB) else None


def get_signer(request: Request) -> TokenSigner:
    return request.app.state.signer


def get_proposal_registry(request: Request) -> ProposalRegistry:
    return request.app.state.proposal_registry


def get_coach(request: Request) -> Any:
    return request.app.state.coach


def get_priority_generator(request: Request) -> Any:
    return request.app.state.prio_gen


def get_guided_advisor(request: Request) -> Any:
    return request.app.state.guide


def get_current_user(request: Request, response: Response) -> dict[str, Any]:
    return request.app.state.current_user(request, response)


def touch_app_activity(cfg: Settings) -> None:
    touch_activity(cfg.activity_touch_path, data_dir=cfg.data_dir)


def sse_event(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def validate_date(raw: str | None, fallback: str = "") -> str:
    val = (raw or "").strip()[:10]
    if val and DATE_RE.match(val):
        try:
            date.fromisoformat(val)
            return val
        except ValueError:
            pass
    return fallback


def user_tz(
    request: Request,
    db: DecisionsDB,
    user_id: str,
    profile: dict[str, Any] | None = None,
    *,
    user: dict[str, Any] | None = None,
) -> str:
    prof = profile if profile is not None else db.get_profile(user_id)
    suite_tz: str | None = None
    prefs_db = get_suite_prefs_db(request)
    if prefs_db is not None:
        email = str(user.get("email") or "").strip().lower() if isinstance(user, dict) else ""
        if not email:
            u_row = db.get_user(user_id)
            email = str(u_row.get("email") or "").strip().lower() if u_row else ""
        if email:
            suite_tz = effective_suite_tz(prefs_db.get_prefs(email))
    return resolve_request_tz(request, pinned_tz=prof.get("timezone", ""), suite_tz=suite_tz)


def bundle_response(bundle: dict[str, Any]) -> dict[str, Any]:
    return {
        "decision": bundle,
        "analysis": evaluate_decision(bundle),
    }


def check_usage_limits(db: DecisionsDB, cfg: Settings, user: dict[str, Any], auth_mode: str) -> None:
    if auth_mode != "api_key":
        return

    def _usage_for(key: str | None) -> dict[str, Any]:
        usage = db.monthly_usage(None if key is None else user["id"])
        return {
            "total_tokens": usage["total_tokens"],
            "cost_usd": usage["total_usd"],
        }

    # Direct api_key endpoints enforce per-user monthly caps for every role.
    effective_user = {**user, "role": "member"}
    check_usage_budget(cfg, effective_user, _usage_for)


def record_guide_usage(db: DecisionsDB, uid: str, workflow: str, usage: dict[str, int], model_attr: Any) -> None:
    if usage:
        db.record_usage(
            uid,
            workflow=workflow,
            model=getattr(model_attr, "usage_model", "gemini-4-neon-high"),
            auth_mode="api_key",
            usage=usage,
        )


def ensure_scores(
    db: DecisionsDB,
    cfg: Settings,
    prio_gen: Any,
    uid: str,
    decision_id: str,
    bundle: dict[str, Any],
) -> dict[str, Any]:
    """Pre-fill any missing option × priority ratings so tensions can be found."""
    analysis = evaluate_decision(bundle)
    if analysis["active_option_count"] < 2 or analysis["criteria_count"] < 1:
        return bundle
    scores = bundle.get("scores") or []
    all_placeholder = bool(scores) and all(
        int(s.get("score") or 0) == 3 and str(s.get("note") or "") == "Starting neutral baseline" for s in scores
    )
    has_api_key = bool(cfg.gemini_api_key.strip())
    if analysis["unscored_pairs"] == 0 and not (all_placeholder and has_api_key):
        return bundle
    items, source, usage = prio_gen.generate_scores(
        ai_context_bundle(bundle),
        only_missing=(not all_placeholder),
    )
    if has_api_key and source == "fallback":
        # Never poison decision_scores with fake all-3 fallback ratings when live Gemini is configured
        raise HTTPException(
            status_code=503,
            detail="Could not rate your options right now. Click Try again in a moment.",
        )
    for item in items:
        db.upsert_score(
            uid,
            decision_id,
            option_id=item["option_id"],
            criterion_id=item["criterion_id"],
            score=int(item.get("score") or 3),
            note=item.get("note", ""),
        )
    record_guide_usage(db, uid, "generate_scores", usage, prio_gen)
    refreshed = db.get_decision_bundle(uid, decision_id)
    if not refreshed:
        raise HTTPException(status_code=404, detail="Decision not found.")
    return refreshed


def export_user_workspace(
    db: DecisionsDB,
    cfg: Settings,
    user_id: str,
    today_str: str,
    active_decision_id: str = "",
) -> tuple[Path, dict[str, Any] | None, dict[str, Any] | None, dict[str, Any], list[dict[str, Any]]]:
    ws = cfg.user_workspace_dir(user_id)
    decisions = db.list_decisions(user_id)
    outcomes = db.list_all_outcomes(user_id)
    calibration = build_calibration_summary(decisions, outcomes, today_str)
    active_bundle = db.get_decision_bundle(user_id, active_decision_id) if active_decision_id else None
    active_analysis = evaluate_decision(active_bundle) if active_bundle else None

    snapshot = {
        "generated_at": utc_now_iso(),
        "today": today_str,
        "calibration": calibration,
        "active_decision": active_bundle,
        "active_analysis": active_analysis,
        "decisions": decisions[:50],
    }
    (ws / "decisions_snapshot.json").write_text(
        json.dumps(snapshot, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return ws, active_bundle, active_analysis, calibration, decisions


def public_config_payload(cfg: Settings, request: Request | None = None) -> dict[str, Any]:
    dev_bypass = is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request)
    return {
        "app_key": cfg.app_key,
        "app_name": cfg.app_name,
        "tagline": cfg.tagline,
        "google_oauth_client_id": cfg.google_oauth_client_id,
        "google_client_id": cfg.google_oauth_client_id,
        "dev_bypass_active": dev_bypass,
        "dev_bypass": dev_bypass,
        "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
        "sentry_environment": cfg.sentry_environment,
        "sentry_release": cfg.sentry_release,
    }


def capabilities_for_user(
    cfg: Settings,
    user: dict[str, Any],
    *,
    push_configured: bool | None = None,
    share_enabled: bool | None = None,
) -> dict[str, Any]:
    return {
        "gemini_configured": bool(cfg.gemini_api_key),
        "guided_mode": True,
        "extract_supported": True,
        "push_configured": bool(cfg.push_configured if push_configured is None else push_configured),
        "share_enabled": bool(cfg.share_configured if share_enabled is None else share_enabled),
        "admin_subscription_active": user.get("role") == "admin" and cfg.admin_auth_mode != "api_key",
    }


def suite_for_user(cfg: Settings, user: dict[str, Any]) -> dict[str, Any]:
    return get_suite_apps_for_user(
        user["email"],
        cfg.allowlist_file,
        cfg.wake_origin,
        "decisions",
        base_domain=cfg.base_domain,
        user_role=user["role"],
    )


def extra_bootstrap_for_user(
    cfg: Settings,
    db: DecisionsDB,
    user: dict[str, Any],
    request: Request | None = None,
) -> dict[str, Any]:
    profile = db.get_profile(user["id"])
    tz = user_tz(request, db, user["id"], profile, user=user) if request is not None else (profile.get("timezone") or "UTC")
    return {
        "profile": {
            **profile,
            "effective_timezone": tz,
        },
        "today": today_iso_in_tz(tz),
        "google_client_id": cfg.google_oauth_client_id,
        "dev_bypass": is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request),
        "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
        "sentry_environment": cfg.sentry_environment,
        "sentry_release": cfg.sentry_release,
    }


def build_authed_payload(cfg: Settings, db: DecisionsDB, request: Request, user: dict[str, Any]) -> dict[str, Any]:
    return build_bootstrap_payload(
        "decisions",
        user["email"],
        is_admin=(user["role"] == "admin"),
        user_name=user["name"],
        user_role=user["role"],
        user_extra={"id": user["id"], "picture": user.get("picture", "")},
        suite=suite_for_user(cfg, user),
        capabilities=capabilities_for_user(cfg, user),
        extra=extra_bootstrap_for_user(cfg, db, user, request),
    )
