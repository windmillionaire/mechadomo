from __future__ import annotations

import os

from app.artifact_server import create_artifact_app
from app.config import load_settings
from app.main import create_studio_app
from toolbox_core.runtime import init_sentry, run_dual_uvicorn


def main() -> None:
    settings = load_settings()
    settings.validate_runtime()

    env_rate = os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "").strip()
    traces_sample_rate: float | None = None
    if not env_rate:
        traces_sample_rate = 0.2 if settings.sentry_environment == "production" else 1.0
    init_sentry(
        settings.sentry_backend_dsn,
        environment=settings.sentry_environment,
        traces_sample_rate=traces_sample_rate,
        user_info=False,
        release=settings.sentry_release,
    )

    run_dual_uvicorn(
        create_studio_app(settings),
        create_artifact_app(settings),
        primary_port=settings.port,
        secondary_port=settings.artifact_port,
        host="127.0.0.1",
        graceful_shutdown=3,
        log_level="info",
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1",
    )


if __name__ == "__main__":
    main()
