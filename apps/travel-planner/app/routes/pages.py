"""Shell, PWA Service Worker, and Pocket Itinerary HTML page routes for Travel Planner."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse

from app.config import Settings
from toolbox_core.app_routes import register_shell_routes
from toolbox_core.ui import toolbox_ui_head_tags


def build_boot_payload(cfg: Settings) -> str:
    return json.dumps({
        "googleClientId": cfg.google_oauth_client_id,
        "travelOrigin": cfg.travel_origin,
        "wakeOrigin": cfg.wake_origin,
        "baseDomain": cfg.base_domain,
        "hasWakeHub": cfg.has_wake_hub,
        "adminAuthMode": cfg.admin_auth_mode,
        "memberDefaultModel": cfg.member_default_model,
        "memberDefaultEffort": cfg.member_default_effort,
        "adminDefaultModel": cfg.admin_default_model,
        "adminDefaultEffort": cfg.admin_default_effort,
        "sentryDsn": cfg.sentry_frontend_dsn,
        "sentryEnvironment": cfg.sentry_environment,
        "sentryRelease": cfg.sentry_release,
    }).replace("</", "<\\/")


def register_travel_shell_routes(
    app: FastAPI,
    *,
    settings: Settings,
    static_dir: Path,
) -> Callable[[str], str]:
    """Mount shared Toolbox UI + Travel shell routes, offline /plan pages, and /favicon.ico."""

    def _transform_index_html(html: str, static_url_fn: Callable[[str], str]) -> str:
        return (
            html.replace("__TRAVEL_BOOT_JSON__", build_boot_payload(settings))
            .replace('href="/static/icon.svg"', f'href="{static_url_fn("icon.svg")}"')
            .replace('src="/static/icon.svg"', f'src="{static_url_fn("icon.svg")}"')
        )

    static_url = register_shell_routes(
        app,
        settings=settings,
        static_dir=static_dir,
        include_advisor=True,
        extra_precache=["/", "/plan", "/manifest.json", "/favicon.ico"],
        extra_sw_routes_file="sw-extra.js",
        auto_precache_static=True,
        html_transform=_transform_index_html,
    )

    @app.get("/plan", response_class=HTMLResponse)
    @app.get("/plan/{trip_id}", response_class=HTMLResponse)
    def offline_plan_page(trip_id: str = "") -> HTMLResponse:
        del trip_id
        plan_file = static_dir / "plan.html"
        if not plan_file.is_file():
            return HTMLResponse("<h1>Offline Travel Plan</h1><p>UI not built yet.</p>")
        head_tags = toolbox_ui_head_tags("travel", include_advisor=False, include_importmap=True)
        boot = json.dumps({
            "wakeOrigin": settings.wake_origin,
            "baseDomain": settings.base_domain,
            "hasWakeHub": settings.has_wake_hub,
            "travelOrigin": settings.travel_origin,
        }).replace("</", "<\\/")
        html = (
            plan_file.read_text(encoding="utf-8")
            .replace("<!-- TOOLBOX_UI_HEAD -->", head_tags)
            .replace("__PLAN_BOOT_JSON__", boot)
            .replace('href="/static/plan.css"', f'href="{static_url("plan.css")}"')
            .replace('src="/static/plan.js"', f'src="{static_url("plan.js")}"')
            .replace('href="/static/icon.svg"', f'href="{static_url("icon.svg")}"')
        )
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    @app.get("/favicon.ico")
    def favicon() -> FileResponse:
        return FileResponse(
            static_dir / "icon.svg",
            media_type="image/svg+xml",
            headers={"Cache-Control": "no-cache"},
        )

    return static_url
