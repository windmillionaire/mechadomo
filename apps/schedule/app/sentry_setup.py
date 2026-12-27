from __future__ import annotations

from app.config import Settings
from toolbox_core.runtime import init_sentry as _core_init_sentry


def init_sentry(settings: Settings) -> bool:
    return _core_init_sentry(
        dsn=settings.sentry_backend_dsn,
        environment=settings.sentry_environment,
        release=settings.sentry_release,
    )
