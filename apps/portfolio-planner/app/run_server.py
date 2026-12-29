from __future__ import annotations

import os

from app.config import load_settings
from app.main import create_portfolio_app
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
    port = int(os.environ.get("PORTFOLIO_PORT", str(settings.port)))
    run_uvicorn(create_portfolio_app(settings), port=port)


if __name__ == "__main__":
    main()
