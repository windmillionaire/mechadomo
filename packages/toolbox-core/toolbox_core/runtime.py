"""Shared Sentry 3.x initialization, SSE-safe GZip middleware, git release detection, and uvicorn runner."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import subprocess
import zlib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("toolbox_core.runtime")

_GZIP_BYPASS_STATUS_CODES: frozenset[int] = frozenset({204, 206, 304})
_GZIP_EXCLUDED_CONTENT_TYPES: frozenset[str] = frozenset(
    {
        "application/grpc",
        "application/gzip",
        "application/x-gzip",
        "application/zip",
        "audio/*",
        "font/woff",
        "font/woff2",
        "image/avif",
        "image/gif",
        "image/jpeg",
        "image/png",
        "image/webp",
        "text/event-stream",
        "video/*",
    }
)
_GZIP_THREAD_THRESHOLD_BYTES: int = 128 * 1024


def _accepts_gzip(accept_encoding: str) -> bool:
    for item in (accept_encoding or "").lower().split(","):
        parts = [p.strip() for p in item.split(";") if p.strip()]
        if not parts:
            continue
        coding = parts[0]
        if coding not in {"gzip", "x-gzip"}:
            continue
        q_val = 1.0
        for param in parts[1:]:
            if param.startswith("q="):
                try:
                    q_val = float(param[2:].strip())
                except ValueError:
                    q_val = 0.0
        if q_val > 0.0:
            return True
    return False


def _is_gzip_excluded_media_type(media_type: str, excluded: frozenset[str]) -> bool:
    if not media_type:
        return False
    if media_type in excluded:
        return True
    major = media_type.partition("/")[0]
    if f"{major}/*" in excluded:
        return True
    return media_type.startswith("application/grpc+") and "application/grpc" in excluded


class ToolboxGZipMiddleware:
    """Version-safe ASGI GZip middleware that never buffers SSE, 204/206/304, or pre-encoded responses."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        minimum_size: int = 500,
        compresslevel: int = 5,
        thread_minimum_size: int = _GZIP_THREAD_THRESHOLD_BYTES,
        exclude_content_types: Sequence[str] | None = None,
    ) -> None:
        self.app = app
        self.minimum_size = max(0, int(minimum_size))
        self.compresslevel = max(1, min(9, int(compresslevel)))
        self.thread_minimum_size = max(1, int(thread_minimum_size))
        if exclude_content_types is None:
            self.exclude_content_types = _GZIP_EXCLUDED_CONTENT_TYPES
        else:
            normalized = {
                str(ct).partition(";")[0].strip().lower()
                for ct in exclude_content_types
                if str(ct).strip()
            }
            normalized.add("text/event-stream")
            self.exclude_content_types = frozenset(normalized)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        req_headers = Headers(scope=scope)
        accepts_gzip = _accepts_gzip(req_headers.get("accept-encoding", ""))

        initial_message: Message = {}
        started = False
        bypass = False
        compressor: zlib._Compress | None = None

        def _compress_sync(chunk: bytes, *, more_body: bool) -> bytes:
            nonlocal compressor
            if compressor is None:
                compressor = zlib.compressobj(self.compresslevel, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
            if more_body:
                return compressor.compress(chunk) + compressor.flush(zlib.Z_SYNC_FLUSH)
            return compressor.compress(chunk) + compressor.flush()

        async def _compress(chunk: bytes, *, more_body: bool) -> bytes:
            if len(chunk) >= self.thread_minimum_size:
                return await asyncio.to_thread(_compress_sync, chunk, more_body=more_body)
            return _compress_sync(chunk, more_body=more_body)

        async def _send_wrapper(message: Message) -> None:
            nonlocal initial_message, started, bypass
            msg_type = message["type"]

            if msg_type == "http.response.start":
                initial_message = message
                message.setdefault("headers", [])
                resp_headers = Headers(raw=initial_message["headers"])
                status = int(message.get("status", 200))
                media_type = resp_headers.get("content-type", "").partition(";")[0].strip().lower()
                raw_cl = resp_headers.get("content-length")
                known_small = False
                if raw_cl is not None:
                    try:
                        known_small = int(raw_cl) < self.minimum_size
                    except ValueError:
                        known_small = False
                bypass = (
                    status in _GZIP_BYPASS_STATUS_CODES
                    or known_small
                    or "content-encoding" in resp_headers
                    or _is_gzip_excluded_media_type(media_type, self.exclude_content_types)
                )
                if bypass:
                    await send(initial_message)
                return

            if bypass:
                await send(message)
                return

            if msg_type == "http.response.pathsend":
                started = True
                await send(initial_message)
                await send(message)
                return

            if msg_type in ("http.response.early_hint", "http.response.trailers"):
                await send(message)
                return

            if msg_type != "http.response.body":
                await send(message)
                return

            body = bytes(message.get("body", b""))
            more_body = bool(message.get("more_body", False))

            if not started:
                started = True
                if len(body) < self.minimum_size and not more_body:
                    await send(initial_message)
                    await send(message)
                    return

                mut_headers = MutableHeaders(raw=initial_message["headers"])
                mut_headers.add_vary_header("Accept-Encoding")
                if accepts_gzip:
                    compressed = await _compress(body, more_body=more_body)
                    mut_headers["Content-Encoding"] = "gzip"
                    if more_body or initial_message.get("trailers", False):
                        if "content-length" in mut_headers:
                            del mut_headers["content-length"]
                    else:
                        mut_headers["Content-Length"] = str(len(compressed))
                    out_msg = dict(message)
                    out_msg["body"] = compressed
                    await send(initial_message)
                    await send(out_msg)
                else:
                    await send(initial_message)
                    await send(message)
                return

            if accepts_gzip:
                compressed = await _compress(body, more_body=more_body)
                out_msg = dict(message)
                out_msg["body"] = compressed
                await send(out_msg)
            else:
                await send(message)

        await self.app(scope, receive, _send_wrapper)


def install_gzip_middleware(
    app: FastAPI,
    *,
    minimum_size: int = 500,
    compresslevel: int = 5,
) -> None:
    """Idempotently install SSE-safe ``ToolboxGZipMiddleware`` on ``app``."""
    if getattr(app.state, "_toolbox_gzip_installed", False):
        return
    app.add_middleware(
        ToolboxGZipMiddleware,
        minimum_size=minimum_size,
        compresslevel=compresslevel,
    )
    app.state._toolbox_gzip_installed = True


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


class _CoordinatedUvicornServer(uvicorn.Server):
    """Uvicorn server whose signal handling is delegated to ``serve_uvicorn_servers``."""

    def install_signal_handlers(self) -> None:
        return None


async def serve_uvicorn_servers(configs: Sequence[uvicorn.Config]) -> None:
    """Run multiple Uvicorn servers on one event loop with one shared SIGINT/SIGTERM handler."""
    servers = [_CoordinatedUvicornServer(cfg) for cfg in configs]
    if not servers:
        return

    loop = asyncio.get_running_loop()
    signaled = False

    def _handle_exit_signal() -> None:
        nonlocal signaled
        for srv in servers:
            if signaled:
                srv.force_exit = True
            else:
                srv.should_exit = True
        signaled = True

    installed_signals: list[signal.Signals] = []
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _handle_exit_signal)
            installed_signals.append(sig)
        except (NotImplementedError, RuntimeError):
            pass

    try:
        await asyncio.gather(*(srv.serve() for srv in servers))
    finally:
        for srv in servers:
            srv.should_exit = True
        for sig in installed_signals:
            loop.remove_signal_handler(sig)


def run_dual_uvicorn(
    primary_app: Any,
    secondary_app: Any,
    *,
    primary_port: int,
    secondary_port: int,
    host: str = "127.0.0.1",
    graceful_shutdown: int = 3,
    log_level: str = "info",
    proxy_headers: bool = True,
    forwarded_allow_ips: str = "127.0.0.1",
) -> None:
    """Run two ASGI apps on one event loop with coordinated SIGINT/SIGTERM shutdown."""
    configs = [
        uvicorn.Config(
            primary_app,
            host=host,
            port=int(primary_port),
            log_level=log_level,
            proxy_headers=proxy_headers,
            forwarded_allow_ips=forwarded_allow_ips,
            timeout_graceful_shutdown=int(graceful_shutdown),
        ),
        uvicorn.Config(
            secondary_app,
            host=host,
            port=int(secondary_port),
            log_level=log_level,
            proxy_headers=proxy_headers,
            forwarded_allow_ips=forwarded_allow_ips,
            timeout_graceful_shutdown=int(graceful_shutdown),
        ),
    ]
    asyncio.run(serve_uvicorn_servers(configs))
