"""Shell, PWA Service Worker, and boot JSON injection routes for Study Studio."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI

from app.config import Settings
from toolbox_core.app_routes import register_shell_routes
from toolbox_core.csp import (
    CSPPolicy,
    expand_loopback_origin_twin,
    parse_origin,
    strip_sentry_script_tag,
    with_sentry_csp,
)


def build_boot_payload(cfg: Settings) -> str:
    return json.dumps({
        "googleClientId": cfg.google_oauth_client_id,
        "studyOrigin": cfg.study_origin,
        "artifactOrigin": cfg.artifact_origin,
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


def register_study_shell_routes(
    app: FastAPI,
    *,
    settings: Settings,
    static_dir: Path,
) -> Callable[[str], str]:
    """Mount shared Toolbox UI chassis, content-hashed static files, ``/healthz``, ``/``, ``/manifest.json``, and ``/sw.js``."""
    study_csp = with_sentry_csp(
        CSPPolicy(
            script_src=("https://cdn.jsdelivr.net",),
            style_src=("https://cdn.jsdelivr.net",),
            font_src=("https://cdn.jsdelivr.net",),
            frame_src=expand_loopback_origin_twin(settings.artifact_origin),
        ),
        settings.sentry_frontend_dsn,
    )
    has_sentry = bool(parse_origin(settings.sentry_frontend_dsn))

    def _transform_index_html(html: str, _static_url: Callable[[str], str]) -> str:
        rendered = html.replace("__STUDIO_BOOT_JSON__", build_boot_payload(settings))
        if not has_sentry:
            rendered = strip_sentry_script_tag(rendered)
        return rendered

    return register_shell_routes(
        app,
        settings=settings,
        static_dir=static_dir,
        include_advisor=True,
        extra_precache=["/", "/manifest.json", "/static/icon.svg"],
        sw_cacheable_api_paths=["/api/topics"],
        auto_precache_static=True,
        html_transform=_transform_index_html,
        csp_policy=study_csp,
    )
