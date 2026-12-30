"""Shell, PWA Service Worker, and Pocket Itinerary HTML page routes for Travel Planner."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse

from app.config import Settings
from toolbox_core.app_routes import register_shell_routes
from toolbox_core.csp import (
    CSPPolicy,
    build_csp_header,
    parse_origin,
    strip_sentry_script_tag,
    with_sentry_csp,
)
from toolbox_core.ui import (
    collect_modulepreload_urls,
    rewrite_static_asset_attrs,
    toolbox_modulepreload_tags,
    toolbox_ui_head_tags,
)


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
    travel_csp = with_sentry_csp(
        CSPPolicy(
            script_src=("https://cdn.jsdelivr.net",),
            style_src=("https://cdn.jsdelivr.net",),
            img_src=("https://cdn.jsdelivr.net", "https://*.tile.openstreetmap.org"),
        ),
        settings.sentry_frontend_dsn,
    )
    has_sentry = bool(parse_origin(settings.sentry_frontend_dsn))

    def _transform_index_html(html: str, _static_url_fn: Callable[[str], str]) -> str:
        rendered = html.replace("__TRAVEL_BOOT_JSON__", build_boot_payload(settings))
        if not has_sentry:
            rendered = strip_sentry_script_tag(rendered)
        return rendered

    static_url = register_shell_routes(
        app,
        settings=settings,
        static_dir=static_dir,
        include_advisor=True,
        extra_precache=["/", "/plan", "/manifest.json", "/favicon.ico", "/static/icon.svg"],
        extra_sw_routes_file="sw-extra.js",
        auto_precache_static=True,
        html_transform=_transform_index_html,
        csp_policy=travel_csp,
    )

    @app.get("/plan", response_class=HTMLResponse)
    @app.get("/plan/{trip_id}", response_class=HTMLResponse)
    def offline_plan_page(trip_id: str = "") -> HTMLResponse:
        del trip_id
        plan_file = static_dir / "plan.html"
        if not plan_file.is_file():
            return HTMLResponse("<h1>Offline Travel Plan</h1><p>UI not built yet.</p>")
        head_tags = toolbox_ui_head_tags("travel", include_advisor=False, include_importmap=True)
        preload_urls = collect_modulepreload_urls(static_dir, "plan.js", static_url)
        preload_tags = toolbox_modulepreload_tags(preload_urls)
        head_block = (
            f"{head_tags}\n" + "\n".join(f"  {line}" for line in preload_tags.splitlines())
            if preload_tags
            else head_tags
        )
        boot = json.dumps({
            "wakeOrigin": settings.wake_origin,
            "baseDomain": settings.base_domain,
            "hasWakeHub": settings.has_wake_hub,
            "travelOrigin": settings.travel_origin,
        }).replace("</", "<\\/")
        html = (
            plan_file.read_text(encoding="utf-8")
            .replace("<!-- TOOLBOX_UI_HEAD -->", head_block)
            .replace("__PLAN_BOOT_JSON__", boot)
        )
        html = rewrite_static_asset_attrs(
            html,
            static_dir=static_dir,
            static_url=static_url,
        )
        csp_name, csp_val = build_csp_header(travel_csp, html_doc=html)
        return HTMLResponse(html, headers={"Cache-Control": "no-cache", csp_name: csp_val})

    @app.get("/favicon.ico")
    def favicon() -> FileResponse:
        return FileResponse(
            static_dir / "icon.svg",
            media_type="image/svg+xml",
            headers={"Cache-Control": "no-cache"},
        )

    return static_url
