from __future__ import annotations

import asyncio

import uvicorn

from app.artifact_server import create_artifact_app
from app.config import load_settings
from app.main import create_learn_app
from toolbox_core.runtime import init_sentry


async def main() -> None:
    settings = load_settings()
    settings.validate_runtime()
    init_sentry(
        dsn=settings.sentry_backend_dsn,
        environment=settings.sentry_environment,
        release=settings.sentry_release,
    )

    main_server = uvicorn.Server(
        uvicorn.Config(
            create_learn_app(settings),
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
    await asyncio.gather(main_server.serve(), artifact_server.serve())


if __name__ == "__main__":
    asyncio.run(main())
