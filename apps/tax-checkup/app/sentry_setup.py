from __future__ import annotations

from app.config import Settings
from toolbox_core.runtime import _traces_sampler
from toolbox_core.runtime import init_sentry as _core_init_sentry


def init_sentry(settings: Settings) -> bool:
    return _core_init_sentry(
        settings.sentry_backend_dsn,
        environment=settings.sentry_environment,
        traces_sample_rate=None,
        user_info=False,
        release=settings.sentry_release,
    )


__all__ = ["_traces_sampler", "init_sentry"]
