from __future__ import annotations

from app.config import load_settings
from app.main import create_travel_app
from toolbox_core.runtime import init_sentry, run_uvicorn


def main() -> None:
    settings = load_settings()
    settings.validate_runtime()
    init_sentry(
        settings.sentry_backend_dsn,
        environment=settings.sentry_environment,
        traces_sample_rate=None,
        user_info=False,
        release=settings.sentry_release,
    )
    run_uvicorn(create_travel_app(settings), port=settings.port)


if __name__ == "__main__":
    main()
