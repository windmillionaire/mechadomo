"""Shared Sentry 3.x initialization, git release detection, and uvicorn runner."""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from typing import Any

import uvicorn

logger = logging.getLogger("toolbox_core.runtime")


def _traces_sampler(sampling_context: dict[str, Any], default_rate: float) -> float:
    asgi_scope = sampling_context.get("asgi_scope") or {}
    path = asgi_scope.get("path", "")
    if path == "/healthz":
        return 0.0
    return default_rate


def init_sentry(
    dsn: str | None,
    *,
    environment: str = "production",
    traces_sample_rate: float | None = 0.05,
    user_info: bool = False,
    release: str | None = None,
) -> bool:
    """Initialize Sentry SDK 3.x with ``data_collection`` and ``/healthz`` trace dropping."""
    clean_dsn = (dsn or "").strip()
    if not clean_dsn:
        return False

    try:
        sentry_sdk: Any = __import__("sentry_sdk")
    except ImportError:
        logger.warning("sentry-sdk is not installed; skipping Sentry initialization.")
        return False

    if traces_sample_rate is None:
        env_rate = os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "").strip()
        try:
            rate = float(env_rate) if env_rate else 0.05
        except ValueError:
            rate = 0.05
    else:
        rate = float(traces_sample_rate)
    rate = max(0.0, min(1.0, rate))

    init_kwargs: dict[str, Any] = {
        "dsn": clean_dsn,
        "environment": (environment or "production").strip() or "production",
        "traces_sampler": lambda ctx: _traces_sampler(ctx, rate),
        "data_collection": {"user_info": bool(user_info)},
    }
    if release and release.strip():
        init_kwargs["release"] = release.strip()

    sentry_sdk.init(**init_kwargs)
    return True


def detect_git_release(
    app_name: str,
    root_dir: Path | str,
    *,
    fallback_version: str = "0.1.0",
) -> str:
    """Return ``SENTRY_RELEASE`` env or ``<app_name>@<short-sha>``."""
    explicit = os.environ.get("SENTRY_RELEASE", "").strip()
    if explicit:
        return explicit
    try:
        sha = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=Path(root_dir),
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        ).strip()
        if sha:
            return f"{app_name}@{sha}"
    except (OSError, subprocess.SubprocessError):
        pass
    return f"{app_name}@{fallback_version}"


def run_uvicorn(
    app_target: Any,
    *,
    host: str = "127.0.0.1",
    port: int = 8080,
    graceful_shutdown: int = 3,
    log_level: str = "info",
    proxy_headers: bool = True,
    forwarded_allow_ips: str = "127.0.0.1",
) -> None:
    """Run a Personal Toolbox FastAPI/ASGI app with consistent loopback & shutdown settings."""
    uvicorn.run(
        app_target,
        host=host,
        port=int(port),
        log_level=log_level,
        proxy_headers=proxy_headers,
        forwarded_allow_ips=forwarded_allow_ips,
        timeout_graceful_shutdown=int(graceful_shutdown),
    )
