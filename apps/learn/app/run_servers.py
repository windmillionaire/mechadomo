from __future__ import annotations

import asyncio
import os

import uvicorn

from app.artifact_server import create_artifact_app
from app.config import load_settings
from app.main import create_learn_app
from app.sentry_setup import init_sentry


async def main() -> None:
    settings = load_settings()
    settings.validate_runtime()
    init_sentry(settings)
    learn_port = int(os.environ.get("LEARN_PORT", "8190"))
    artifact_port = int(os.environ.get("LEARN_ARTIFACT_PORT", "8191"))

    main_server = uvicorn.Server(
        uvicorn.Config(
            create_learn_app(settings),
            host="127.0.0.1",
            port=learn_port,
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
            port=artifact_port,
            log_level="info",
            proxy_headers=True,
            forwarded_allow_ips="127.0.0.1",
            timeout_graceful_shutdown=3,
        )
    )
    await asyncio.gather(main_server.serve(), artifact_server.serve())


if __name__ == "__main__":
    asyncio.run(main())
