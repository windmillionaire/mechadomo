from __future__ import annotations

import os

from app.config import Settings
from toolbox_core.runtime import init_sentry as _core_init_sentry


def init_sentry(settings: Settings) -> bool:
    """Initialize Sentry for the FastAPI backend + artifact server."""
    env_rate = os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "").strip()
    traces_sample_rate: float | None = None
    if not env_rate:
        traces_sample_rate = 0.2 if settings.sentry_environment == "production" else 1.0

    return _core_init_sentry(
        settings.sentry_backend_dsn,
        environment=settings.sentry_environment,
        traces_sample_rate=traces_sample_rate,
        user_info=False,
        release=settings.sentry_release,
    )
