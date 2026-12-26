from __future__ import annotations

import os
from typing import Any

import sentry_sdk

from app.config import Settings


def _traces_sampler(sampling_context: dict[str, Any], default_rate: float) -> float:
    asgi_scope = sampling_context.get("asgi_scope") or {}
    path = asgi_scope.get("path", "")
    if path == "/healthz":
        return 0.0
    return default_rate


def init_sentry(settings: Settings) -> bool:
    if not settings.sentry_backend_dsn:
        return False

    env_rate = os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "").strip()
    if env_rate:
        try:
            default_rate = float(env_rate)
        except ValueError:
            default_rate = 0.05
    else:
        default_rate = 0.05

    sentry_sdk.init(
        dsn=settings.sentry_backend_dsn,
        environment=settings.sentry_environment,
        release=settings.sentry_release,
        traces_sampler=lambda ctx: _traces_sampler(ctx, default_rate),
        data_collection={"user_info": False},
    )
    return True
