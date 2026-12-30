from __future__ import annotations

from app.artifact_server import create_artifact_app
from app.config import load_settings
from app.main import create_learn_app
from toolbox_core.runtime import init_sentry, run_dual_uvicorn


def main() -> None:
    settings = load_settings()
    settings.validate_runtime()
    init_sentry(
        dsn=settings.sentry_backend_dsn,
        environment=settings.sentry_environment,
        release=settings.sentry_release,
    )

    run_dual_uvicorn(
        create_learn_app(settings),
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
