"""FastAPI entrypoint for Language Lab (backed by toolbox_core shared UI chassis & agent kernel)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request

from app.agent_runner import DockerAgyRunner, LanguageAgentRunner
from app.audio_coach import GeminiAudioCoach, GeminiTTSClient
from app.config import (
    Settings,
    get_suite_apps_for_user,
    load_settings,
    make_session_signer,
)
from app.db import Database
from app.db.sample_data import build_language_sample_provider
from app.proposals import build_proposal_registry
from app.routes import ALL_ROUTERS, register_tutor_routes
from app.routes.deps import (
    AppRuntime,
    overlay_profiles_memory_stats,
    public_boot_config,
    push_starter_cards_to_memory,
)
from app.routes.export_admin import build_language_usage
from app.starter_decks import PRESET_CATALOG
from app.youtube import YouTubeCurator
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_settings_routes,
    register_shell_routes,
)
from toolbox_core.auth import (
    install_origin_csrf_middleware,
    is_dev_bypass_allowed,
)
from toolbox_core.csp import CSPPolicy
from toolbox_core.memory import MemoryBridgeClient, register_memory_routes
from toolbox_core.preferences import SuitePrefsDB, effective_suite_tz, resolve_settings_suite_prefs_db
from toolbox_core.sample_workspace import is_sample_email
from toolbox_core.tz import resolve_request_tz

STATIC_DIR = Path(__file__).resolve().parent / "static"

_LANGUAGE_CSP_POLICY = CSPPolicy(
    script_src=("https://www.youtube.com",),
    img_src=("https://*.ytimg.com",),
    frame_src=("https://www.youtube-nocookie.com", "https://www.youtube.com"),
)

__all__ = ["STATIC_DIR", "create_language_app"]


def create_language_app(
    settings: Settings | None = None,
    *,
    audio_coach: GeminiAudioCoach | None = None,
    tts_client: GeminiTTSClient | None = None,
    youtube_curator: YouTubeCurator | None = None,
    runner: DockerAgyRunner | None = None,
    memory_client: MemoryBridgeClient | None = None,
    proposal_undo_window_seconds: float = 10.0,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    suite_prefs_db = SuitePrefsDB(resolve_settings_suite_prefs_db(cfg))
    signer = make_session_signer(cfg.app_secret_key)
    coach = audio_coach or GeminiAudioCoach(cfg)
    tts = tts_client or GeminiTTSClient(cfg)
    yt = youtube_curator or YouTubeCurator(cfg)
    mem_client = memory_client or MemoryBridgeClient(settings=cfg)
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    agy_runner: Any = runner or LanguageAgentRunner(cfg, proposal_registry=proposal_registry)

    app = FastAPI(title="Language Lab", docs_url=None, redoc_url=None, openapi_url=None)
    install_origin_csrf_middleware(
        app,
        get_allowed_origins=lambda: (cfg.language_origin,),
        referrer_policy="strict-origin-when-cross-origin",
    )

    register_shell_routes(
        app,
        settings=cfg,
        static_dir=STATIC_DIR,
        include_advisor=True,
        extra_precache=["/", "/manifest.json", "/static/icon.svg"],
        extra_sw_routes_file="sw-extra.js",
        auto_precache_static=True,
        csp_policy=_LANGUAGE_CSP_POLICY,
    )

    def _hydrate_db_user(user: dict[str, Any], request: Request) -> dict[str, Any]:
        uid = str(user.get("uid") or "")
        db_user = db.get_user(uid) if uid else None
        if not db_user:
            raise HTTPException(status_code=401, detail="Session expired.")
        if user.get("is_sample_workspace") is True:
            live_role: str | None = str(user.get("role") or "member")
        else:
            live_role = cfg.role_for_email(db_user["email"])
            if not live_role and not (
                is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request)
                and db_user["email"] == cfg.dev_bypass_email
            ):
                raise HTTPException(status_code=403, detail="Account is no longer on the allowlist.")
        if live_role and live_role != db_user["role"]:
            db_user = db.upsert_user(
                email=db_user["email"],
                name=db_user["name"],
                picture=db_user["picture"],
                role=live_role,
            )
        return db_user

    _current_user = make_current_user_dependency(
        cfg,
        signer,
        on_authenticated=_hydrate_db_user,
        allow_implicit_dev_bypass=False,
        allow_dev_bypass_session_email=True,
        enforce_queue_owner=True,
    )

    def _on_login(user: dict[str, Any]) -> dict[str, Any]:
        norm_email = str(user["email"]).strip().lower()
        with db.connect() as conn:
            existed = conn.execute("SELECT 1 FROM users WHERE email = ?", (norm_email,)).fetchone() is not None
        db_user = db.upsert_user(
            email=norm_email,
            name=str(user.get("name") or norm_email.split("@")[0]),
            picture=str(user.get("picture") or ""),
            role=str(user["role"]),
        )
        if not existed and not is_sample_email(norm_email) and runtime.memory_client.is_configured:
            starter_prof = db.get_active_profile(db_user["id"])
            preset_key = str(starter_prof.get("preset_key") or "spanish_travel")
            push_starter_cards_to_memory(runtime, db_user, starter_prof, preset_key)
        return db_user

    def _capabilities_for_user(_user: dict[str, Any]) -> dict[str, Any]:
        return {
            "gemini_configured": bool(cfg.gemini_api_key),
            "youtube_search_configured": bool(cfg.youtube_api_key),
            "accent_model": cfg.accent_model,
            "fast_accent_model": cfg.fast_accent_model,
            "tts_model": cfg.tts_model,
        }

    def _bootstrap_extra_for_user(user: dict[str, Any], request: Request) -> dict[str, Any]:
        suite_tz = effective_suite_tz(suite_prefs_db.get_prefs(str(user.get("email") or "")))
        tz = resolve_request_tz(request, suite_tz=suite_tz)
        profiles = db.list_profiles_with_stats(user["id"], tz_name=tz)
        active_profile = next((p for p in profiles if p.get("is_active")), None)
        if active_profile is None:
            active_profile = db.get_active_profile(user["id"])
            profiles = db.list_profiles_with_stats(user["id"], tz_name=tz)
            active_profile = next((p for p in profiles if p["id"] == active_profile["id"]), active_profile)
        overlay_profiles_memory_stats(runtime, user, profiles)
        active_profile = next((p for p in profiles if p["id"] == active_profile["id"]), active_profile)
        return {
            "config": public_boot_config(cfg, request=request),
            "profile": active_profile,
            "profiles": profiles,
            "presets": list(PRESET_CATALOG.values()),
        }

    def _suite_for_user(user: dict[str, Any]) -> dict[str, Any]:
        return get_suite_apps_for_user(
            user["email"],
            cfg.allowlist_file,
            cfg.wake_origin,
            "language",
            base_domain=cfg.base_domain,
            user_role=str(user.get("role") or ""),
        )

    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=_current_user,
        capabilities=_capabilities_for_user,
        extra_builder=_bootstrap_extra_for_user,
        suite_builder=_suite_for_user,
        on_login=_on_login,
        include_dev_login=True,
        public_config_extra=lambda req: public_boot_config(cfg, request=req),
        suite_prefs_db=suite_prefs_db,
        sample_provider=build_language_sample_provider(db, cfg),
    )

    def _get_language_app_settings(user: dict[str, Any]) -> dict[str, Any]:
        raw_mode = str(user.get("accent_mode") or "deep").strip().lower()
        return {"accent_mode": "fast" if raw_mode == "fast" else "deep"}

    def _patch_language_app_settings(
        user: dict[str, Any],
        values: Mapping[str, Any],
    ) -> dict[str, Any]:
        if "accent_mode" in values:
            raw_mode = str(values["accent_mode"] or "").strip().lower()
            if raw_mode not in {"deep", "fast", "neon"}:
                raise ValueError("accent_mode must be 'deep' or 'fast'.")
            saved = db.set_user_accent_mode(user["id"], raw_mode)
            user["accent_mode"] = saved
        return _get_language_app_settings(user)

    register_settings_routes(
        app,
        settings=cfg,
        get_current_user=_current_user,
        suite_prefs_db=suite_prefs_db,
        suite_builder=_suite_for_user,
        app_schema=(
            {
                "key": "accent_mode",
                "label": "Accent evaluation mode",
                "type": "select",
                "options": [
                    {"value": "deep", "label": "Detailed 2-Pass"},
                    {"value": "fast", "label": "Fast"},
                ],
                "default": "deep",
            },
        ),
        get_app_settings=_get_language_app_settings,
        patch_app_settings=_patch_language_app_settings,
        ai_notes_config={
            "label": "Tutor notes",
            "placeholder": "Grammar style, topics, or goals",
        },
        deep_links=(
            {
                "label": "Language Profiles",
                "description": "Manage profiles, dialects, and placement",
                "tab": "profile",
            },
        ),
        usage_builder=lambda user, month, is_admin=False: build_language_usage(
            db, user, month, is_admin=is_admin
        ),
        data_actions={
            "exports": [
                {"label": "Export JSON", "url": "/api/export?format=json", "format": "json"},
            ],
            "print": False,
            "sample": None,
            "reset": None,
        },
        allow_admin_prompt_edit=True,
    )

    runtime = AppRuntime(
        cfg=cfg,
        db=db,
        suite_prefs_db=suite_prefs_db,
        signer=signer,
        coach=coach,
        tts=tts,
        yt=yt,
        proposal_registry=proposal_registry,
        agy_runner=agy_runner,
        memory_client=mem_client,
    )
    app.state.suite_prefs_db = suite_prefs_db
    app.state.current_user = _current_user
    app.state.runtime = runtime

    register_memory_routes(
        app,
        settings=cfg,
        get_current_user=_current_user,
        app_key="language",
        client=mem_client,
    )
    register_tutor_routes(app, rt=runtime, get_current_user_dep=_current_user)

    for router in ALL_ROUTERS:
        app.include_router(router)

    return app
