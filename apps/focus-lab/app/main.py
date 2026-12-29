from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.routing import APIRoute

from app.agent_runner import DockerCoachRunner, FocusAgentRunner
from app.config import (
    Settings,
    get_suite_apps_for_user,
    load_settings,
    make_session_signer,
)
from app.db import FocusDB
from app.extractor import FocusExtractor
from app.proposals import build_proposal_registry
from app.routes import ALL_ROUTERS
from app.routes.deps import AppRuntime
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

logger = logging.getLogger("focus.main")

__all__ = ["create_focus_app"]


class _CookieOnlyAuthSettings:
    """Delegate settings to ``make_current_user_dependency`` without implicit loopback auto-login."""

    dev_bypass_email: str = ""

    def __init__(self, cfg: Settings) -> None:
        self._cfg = cfg

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cfg, name)


def create_focus_app(
    settings: Settings | None = None,
    *,
    coach_runner: DockerCoachRunner | Any | None = None,
    extractor: Any = None,
    proposal_undo_window_seconds: float = 10.0,
) -> FastAPI:
    cfg = settings or load_settings()
    db = FocusDB(cfg.db_path)
    signer = make_session_signer(cfg.app_secret_key)
    proposal_registry = build_proposal_registry(undo_window_seconds=proposal_undo_window_seconds)
    coach = coach_runner or FocusAgentRunner(cfg, proposal_registry=proposal_registry)
    ext = extractor or FocusExtractor(cfg)

    app = FastAPI(title="Focus Lab", docs_url=None, redoc_url=None)
    install_origin_csrf_middleware(
        app,
        get_allowed_origins=lambda: (
            cfg.app_origin,
            "http://127.0.0.1:8130",
            "http://localhost:8130",
        ),
    )

    static_dir = Path(__file__).resolve().parent / "static"

    def _rewrite_icons(html: str, _static_url: Callable[[str], str]) -> str:
        icon_url = _static_url("icon.svg")
        return html.replace('href="/static/icon.svg"', f'href="{icon_url}"').replace(
            'src="/static/icon.svg"', f'src="{icon_url}"'
        )

    register_shell_routes(
        app,
        settings=cfg,
        static_dir=static_dir,
        include_advisor=True,
        extra_precache=["/", "/manifest.json", "/static/icon.svg"],
        extra_sw_routes_js=(
            'self.__TOOLBOX_SW__.cacheableApiPaths = ['
            '"/api/dashboard", "/api/pulses", "/api/catalog/deal", "/api/catalog/all", "/api/experiments"'
            '];\n'
            'self.__TOOLBOX_SW__.offlineHeader = "X-Focus-Offline-Cache";'
        ),
        auto_precache_static=True,
        html_transform=_rewrite_icons,
    )

    @app.get("/favicon.ico")
    def favicon() -> FileResponse:
        return FileResponse(
            static_dir / "icon.svg",
            media_type="image/svg+xml",
            headers={"Cache-Control": "no-cache"},
        )

    def _public_config() -> dict[str, Any]:
        return {
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "wake_origin": cfg.wake_origin,
            "base_domain": cfg.base_domain,
            "has_wake_hub": cfg.has_wake_hub,
            "dev_bypass_enabled": bool(cfg.dev_bypass_email and not cfg.secure_cookies),
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
            "advisor_enabled": bool(cfg.gemini_api_key or cfg.admin_auth_mode == "antigravity"),
        }

    def _suite_for_user(user: dict[str, Any]) -> dict[str, Any]:
        return get_suite_apps_for_user(
            email=user["email"],
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="focus",
            base_domain=cfg.base_domain,
            user_role=user.get("role", ""),
        )

    def _capabilities_for_user(user: dict[str, Any]) -> dict[str, Any]:
        return {
            "advisor": bool(cfg.gemini_api_key or cfg.admin_auth_mode == "antigravity"),
            "extract": bool(cfg.gemini_api_key),
            "offline": True,
            "is_admin": str(user.get("role") or "") == "admin",
        }

    def _hydrate_db_user(user: dict[str, Any]) -> dict[str, Any]:
        uid = str(user.get("uid") or "")
        db_user = db.get_user(uid) if uid else None
        if not db_user:
            raise HTTPException(status_code=401, detail="Sign in required.")
        live_role = cfg.role_for_email(db_user["email"])
        if not live_role:
            raise HTTPException(status_code=401, detail="Sign in required.")
        if live_role != db_user["role"]:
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

    @app.get("/api/public-config")
    def focus_public_config(request: Request) -> dict[str, Any]:
        return {
            **_public_config(),
            "app_key": cfg.app_key,
            "app_name": cfg.app_name,
            "tagline": cfg.tagline,
            "dev_bypass_active": is_dev_bypass_allowed(
                cfg.dev_bypass_email,
                cfg.secure_cookies,
                request=request,
            ),
        }

    register_auth_routes(
        app,
        settings=cfg,
        signer=signer,
        get_current_user=_current_user,
        capabilities=_capabilities_for_user,
        extra_builder=lambda _u: {"ok": True, "config": _public_config()},
        suite_builder=_suite_for_user,
        on_login=_on_login,
        also_auth_me=True,
        include_dev_login=True,
    )

    # Keep Focus Lab's enriched /api/public-config as the single registered handler.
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
    def auth_dev_login(request: Request) -> JSONResponse:
        if not is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request):
            raise HTTPException(status_code=404, detail="Dev bypass is disabled.")
        role = cfg.role_for_email(cfg.dev_bypass_email) or "admin"
        user = db.upsert_user(
            email=cfg.dev_bypass_email,
            name="Local Dev",
            picture="",
            role=role,
        )
        resp = JSONResponse(
            {
                "ok": True,
                "user": {
                    "id": user["id"],
                    "email": user["email"],
                    "name": user["name"],
                    "picture": user["picture"],
                    "role": user["role"],
                },
                "suite": _suite_for_user(user),
            }
        )
        token = signer.sign_session(user["id"], user["email"], user["role"], name=user["name"])
        signer.set_session_cookie(resp, token, secure=cfg.secure_cookies)
        return resp

    app.state.current_user = _current_user
    app.state.runtime = AppRuntime(
        cfg=cfg,
        db=db,
        signer=signer,
        proposal_registry=proposal_registry,
        coach=coach,
        extractor=ext,
    )

    for router in ALL_ROUTERS:
        app.include_router(router)

    return app
