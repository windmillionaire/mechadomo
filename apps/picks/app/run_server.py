"""Loopback uvicorn launcher for Picks."""

from __future__ import annotations

from toolbox_core.runtime import run_uvicorn

from app.config import load_settings
from app.main import create_app


def main() -> None:
    cfg = load_settings()
    cfg.validate_runtime()
    run_uvicorn(create_app(settings=cfg), host="127.0.0.1", port=cfg.port)


if __name__ == "__main__":
    main()
