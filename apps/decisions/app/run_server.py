from __future__ import annotations

import logging
import os

from app.config import load_settings
from app.main import create_decisions_app
from app.sentry_setup import init_sentry
from toolbox_core.runtime import run_uvicorn


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    settings = load_settings()
    settings.validate_runtime()
    init_sentry(settings)
    port = int(os.environ.get("DECISIONS_PORT", "8170"))
    run_uvicorn(create_decisions_app(settings), port=port)


if __name__ == "__main__":
    main()
