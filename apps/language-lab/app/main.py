"""FastAPI entrypoint for Language Lab (backed by toolbox_core shared UI chassis & agent kernel)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.routing import APIRoute

from app.agent_runner import DockerAgyRunner, LanguageAgentRunner
from app.audio_coach import GeminiAudioCoach, GeminiTTSClient
from app.config import (
    Settings,
    get_suite_apps_for_user,
    load_settings,
    make_session_signer,
    touch_activity,
)
from app.db import Database
from app.proposals import build_proposal_registry
from app.routes import ALL_ROUTERS, LANGUAGE_SW_EXTRA_JS
from app.routes.deps import AppRuntime, public_boot_config
from app.starter_decks import PRESET_CATALOG
from app.youtube import YouTubeCurator
from toolbox_core.app_routes import (
    make_current_user_dependency,
    register_auth_routes,
    register_shell_routes,
)
from toolbox_core.auth import (
    check_queue_owner,
    install_origin_csrf_middleware,
    is_dev_bypass_allowed,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"

__all__ = ["STATIC_DIR", "create_language_app"]


class _CookieOnlyAuthSettings:
    """Delegate settings to ``make_current_user_dependency`` without implicit loopback auto-login."""

    dev_bypass_email: str = ""

    def __init__(self, cfg: Settings) -> None:
        self._cfg = cfg

    def role_for_email(self, email: str) -> str | None:
        live = self._cfg.role_for_email(email)
        if live:
            return live
        if (
            not self._cfg.secure_cookies
            and self._cfg.dev_bypass_email
            and email == self._cfg.dev_bypass_email
        ):
            return "admin"
        return None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cfg, name)


def create_language_app(
    settings: Settings | None = None,
    *,
    audio_coach: GeminiAudioCoach | None = None,
    tts_client: GeminiTTSClient | None = None,
    youtube_curator: YouTubeCurator | None = None,
    runner: DockerAgyRunner | None = None,
    proposal_undo_window_seconds: float = 10.0,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    signer = make_session_signer(cfg.app_secret_key)
    coach = audio_coach or GeminiAudioCoach(cfg)
    tts = tts_client or GeminiTTSClient(cfg)
    yt = youtube_curator or YouTubeCurator(cfg)
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    agy_runner: Any = runner or LanguageAgentRunner(cfg, proposal_registry=proposal_registry)

    app = FastAPI(title="Language Lab", docs_url=None, redoc_url=None)
    install_origin_csrf_middleware(app, get_allowed_origins=lambda: (cfg.language_origin,))

    register_shell_routes(
        app,
        settings=cfg,
        static_dir=STATIC_DIR,
        include_advisor=True,
        extra_precache=["/", "/manifest.json", "/static/icon.svg"],
        extra_sw_routes_js=LANGUAGE_SW_EXTRA_JS,
        auto_precache_static=True,
    )

    def _hydrate_db_user(user: dict[str, Any]) -> dict[str, Any]:
        uid = str(user.get("uid") or "")
        db_user = db.get_user(uid) if uid else None
        if not db_user:
            raise HTTPException(status_code=401, detail="Session expired.")
        live_role = cfg.role_for_email(db_user["email"])
        if not live_role and not (
            not cfg.secure_cookies and cfg.dev_bypass_email and db_user["email"] == cfg.dev_bypass_email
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

    _base_current_user = make_current_user_dependency(
        _CookieOnlyAuthSettings(cfg),
        signer,
        on_authenticated=_hydrate_db_user,
    )

    def _current_user(request: Request, response: Response) -> dict[str, Any]:
        user = _base_current_user(request, response)
        check_queue_owner(request, user["id"])
        return user

    def _on_login(user: dict[str, Any]) -> dict[str, Any]:
        return db.upsert_user(
            email=str(user["email"]),
            name=str(user.get("name") or str(user["email"]).split("@")[0]),
            picture=str(user.get("picture") or ""),
            role=str(user["role"]),
        )

    def _capabilities_for_user(_user: dict[str, Any]) -> dict[str, Any]:
        return {
            "gemini_configured": bool(cfg.gemini_api_key),
            "youtube_search_configured": bool(cfg.youtube_api_key),
            "accent_model": cfg.accent_model,
            "fast_accent_model": cfg.fast_accent_model,
            "tts_model": cfg.tts_model,
        }

    def _bootstrap_extra_for_user(user: dict[str, Any], request: Request) -> dict[str, Any]:
        profile = db.get_active_profile(user["id"])
        profiles = db.list_profiles(user["id"])
        return {
            "config": public_boot_config(cfg, request=request),
            "profile": profile,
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

    @app.get("/api/public-config")
    def public_config(request: Request) -> dict[str, Any]:
        return public_boot_config(cfg, request=request)

    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=_current_user,
        capabilities=_capabilities_for_user,
        extra_builder=_bootstrap_extra_for_user,
        suite_builder=_suite_for_user,
        on_login=_on_login,
        also_auth_me=True,
        include_dev_login=True,
    )

    # Deduplicate /api/public-config so Language Lab's full public_boot_config payload is the single handler.
    seen_pub = False
    deduped_routes = []
    for route in app.router.routes:
        if isinstance(route, APIRoute) and route.path == "/api/public-config" and "GET" in (route.methods or set()):
            if seen_pub:
                continue
            seen_pub = True
        deduped_routes.append(route)
    app.router.routes[:] = deduped_routes

    @app.post("/api/auth/dev-login")
    def auth_dev_login(request: Request, response: Response) -> dict[str, Any]:
        if not is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request):
            raise HTTPException(status_code=403, detail="Local dev bypass is disabled.")
        role = cfg.role_for_email(cfg.dev_bypass_email) or "admin"
        user = db.upsert_user(
            email=cfg.dev_bypass_email,
            name="Local Learner",
            picture="",
            role=role,
        )
        token = signer.sign_session(user["id"], user["email"], user["role"], name=user["name"])
        signer.set_session_cookie(response, token, secure=cfg.secure_cookies)
        touch_activity(cfg.activity_file, data_dir=cfg.data_dir)
        return {"ok": True, "user": user}

    app.state.current_user = _current_user
    app.state.runtime = AppRuntime(
        cfg=cfg,
        db=db,
        signer=signer,
        coach=coach,
        tts=tts,
        yt=yt,
        proposal_registry=proposal_registry,
        agy_runner=agy_runner,
    )

    for router in ALL_ROUTERS:
        app.include_router(router)

    return app
