"""Loopback uvicorn launcher for Radar."""

from __future__ import annotations

from toolbox_core.runtime import run_uvicorn

from app.config import load_settings


def main() -> None:
    run_uvicorn("app.main:app", host="127.0.0.1", port=load_settings().port)


if __name__ == "__main__":
    main()
