from __future__ import annotations

import os

from app.config import load_settings
from app.main import create_language_app
from toolbox_core.runtime import init_sentry, run_uvicorn


def main() -> None:
    settings = load_settings()
    settings.validate_runtime()
    if settings.sentry_backend_dsn:
        init_sentry(
            settings.sentry_backend_dsn,
            environment=settings.sentry_environment,
            traces_sample_rate=None,
            user_info=False,
            release=settings.sentry_release,
        )
    port = int(os.environ.get("LANGUAGE_PORT", str(settings.port)))
    run_uvicorn(create_language_app(settings), port=port)


if __name__ == "__main__":
    main()
