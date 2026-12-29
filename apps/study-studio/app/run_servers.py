from __future__ import annotations

import asyncio
import os

import uvicorn

from app.artifact_server import create_artifact_app
from app.config import load_settings
from app.main import create_studio_app
from toolbox_core.runtime import init_sentry


async def main() -> None:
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

    studio_server = uvicorn.Server(
        uvicorn.Config(
            create_studio_app(settings),
            host="127.0.0.1",
            port=settings.port,
            log_level="info",
            proxy_headers=True,
            forwarded_allow_ips="127.0.0.1",
            timeout_graceful_shutdown=3,
        )
    )
    artifact_server = uvicorn.Server(
        uvicorn.Config(
            create_artifact_app(settings),
            host="127.0.0.1",
            port=settings.artifact_port,
            log_level="info",
            proxy_headers=True,
            forwarded_allow_ips="127.0.0.1",
            timeout_graceful_shutdown=3,
        )
    )
    await asyncio.gather(studio_server.serve(), artifact_server.serve())


if __name__ == "__main__":
    asyncio.run(main())
