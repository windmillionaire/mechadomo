"""Uvicorn entrypoint for Memory."""

from __future__ import annotations

from toolbox_core.runtime import run_uvicorn

from app.config import load_settings
from app.main import create_app


def main() -> None:
    cfg = load_settings()
    run_uvicorn(create_app(settings=cfg), port=cfg.port)


if __name__ == "__main__":
    main()
