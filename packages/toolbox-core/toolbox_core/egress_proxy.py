"""Lightweight stdlib host HTTP/CONNECT allowlist proxy for restricted Docker sandboxes.

When ``TOOLBOX_SANDBOX_EGRESS=restricted``, agent containers run on an ``--internal``
Docker bridge with zero direct internet or DNS egress and route exclusively through this
host proxy. Only allowlisted Google AI / Antigravity endpoints resolving to public IPs
are permitted.
"""

from __future__ import annotations

import asyncio
import base64
import hmac
import ipaddress
import logging
import os
import secrets
import socket
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger("toolbox_core.egress_proxy")

DEFAULT_RESTRICTED_NETWORK = "study_sandbox_restricted_net"
DEFAULT_PROXY_BIND_HOST = "172.31.0.1"
DEFAULT_PROXY_PORT_START = 38100
DEFAULT_PROXY_PORT_END = 38199

DEFAULT_EGRESS_ALLOW_HOSTS: frozenset[str] = frozenset(
    {
        "generativelanguage.googleapis.com",
        "cloudcode-pa.googleapis.com",
        "daily-cloudcode-pa.googleapis.com",
        "aicode.googleapis.com",
        "aicode-webchannel.googleapis.com",
        "businessaicode.googleapis.com",
        "www.googleapis.com",
        "oauth2.googleapis.com",
        "accounts.google.com",
        "antigravity.google",
    }
)

_ALLOWED_CONNECT_PORTS = frozenset({443})
_MAX_HEADER_BYTES = 16 * 1024


def proxy_environment(proxy_url: str) -> dict[str, str]:
    """Environment used by both streaming and one-shot sandboxed clients."""
    return {
        "HTTP_PROXY": proxy_url,
        "HTTPS_PROXY": proxy_url,
        "http_proxy": proxy_url,
        "https_proxy": proxy_url,
        "NO_PROXY": "localhost,127.0.0.1",
        "no_proxy": "localhost,127.0.0.1",
    }


def resolve_egress_allow_hosts(extra_hosts: Iterable[str] | None = None) -> frozenset[str]:
    """Return normalized allowlisted hostnames from defaults + ``TOOLBOX_EGRESS_ALLOW_HOSTS``."""
    hosts = set(DEFAULT_EGRESS_ALLOW_HOSTS)
    raw_env = os.environ.get("TOOLBOX_EGRESS_ALLOW_HOSTS", "")
    for item in raw_env.split(","):
        clean = item.strip().lower().rstrip(".")
        if clean:
            hosts.add(clean)
    if extra_hosts:
        for item in extra_hosts:
            clean = str(item).strip().lower().rstrip(".")
            if clean:
                hosts.add(clean)
    return frozenset(hosts)


def is_host_allowed(hostname: str, allowed_hosts: Iterable[str]) -> bool:
    """Match ``hostname`` against exact names or ``*.suffix`` entries."""
    clean = (hostname or "").strip().lower().rstrip(".")
    if not clean:
        return False
    for entry in allowed_hosts:
        rule = str(entry).strip().lower().rstrip(".")
        if not rule:
            continue
        if rule.startswith("*."):
            suffix = rule[1:]  # ".example.com"
            if clean.endswith(suffix) and len(clean) > len(suffix):
                return True
        elif clean == rule:
            return True
    return False


def is_public_ip(raw_ip: str) -> bool:
    """Return True strictly when ``raw_ip`` is a globally routable public IP address."""
    try:
        addr = ipaddress.ip_address(raw_ip.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return bool(addr.is_global) and not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


async def resolve_public_target(hostname: str, port: int) -> tuple[str, int]:
    """Resolve ``hostname`` and verify every returned IP is globally public (blocks DNS-rebinding SSRF)."""
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    if not infos:
        raise OSError(f"DNS lookup returned no addresses for {hostname}")
    ips: list[str] = []
    for _fam, _type, _proto, _canon, sockaddr in infos:
        ip_str = str(sockaddr[0])
        if not is_public_ip(ip_str):
            raise PermissionError(f"Blocked non-public resolved IP {ip_str} for {hostname}")
        if ip_str not in ips:
            ips.append(ip_str)
    return ips[0], port


def _parse_basic_proxy_token(header_val: str) -> str:
    raw = (header_val or "").strip()
    if not raw.lower().startswith("basic "):
        return ""
    b64 = raw[6:].strip()
    try:
        decoded = base64.b64decode(b64).decode("utf-8", errors="strict")
    except Exception:
        return ""
    if ":" not in decoded:
        return ""
    _user, password = decoded.split(":", 1)
    return password


async def _pipe_stream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            chunk = await reader.read(65536)
            if not chunk:
                break
            writer.write(chunk)
            await writer.drain()
    except (OSError, asyncio.CancelledError, RuntimeError):
        pass
    finally:
        try:
            if not writer.is_closing() and writer.can_write_eof():
                writer.write_eof()
        except (OSError, RuntimeError):
            pass


class SandboxEgressProxy:
    """Per-turn or shared stdlib asyncio HTTP CONNECT allowlist proxy."""

    @classmethod
    def for_sandbox(
        cls,
        *,
        allowed_hosts: Iterable[str] | None = None,
    ) -> SandboxEgressProxy:
        """Allocate from the ports permitted by the restricted network's host firewall."""
        return cls(
            port_range=(DEFAULT_PROXY_PORT_START, DEFAULT_PROXY_PORT_END),
            allowed_hosts=allowed_hosts,
        )

    def __init__(
        self,
        *,
        bind_host: str | None = None,
        port: int = 0,
        port_range: tuple[int, int] | None = None,
        allowed_hosts: Iterable[str] | None = None,
        allowed_ports: Iterable[int] = _ALLOWED_CONNECT_PORTS,
        auth_token: str | None = None,
        connect_timeout: float = 10.0,
    ) -> None:
        self.bind_host = (
            bind_host
            if bind_host is not None
            else (os.environ.get("TOOLBOX_EGRESS_PROXY_BIND", "").strip() or DEFAULT_PROXY_BIND_HOST)
        )
        self.requested_port = int(port)
        self.port_range = port_range
        self.allowed_hosts = resolve_egress_allow_hosts(allowed_hosts)
        self.allowed_ports = frozenset(int(p) for p in allowed_ports)
        self.auth_token = auth_token or secrets.token_hex(24)
        self.connect_timeout = float(connect_timeout)
        self._server: asyncio.AbstractServer | None = None
        self._client_tasks: set[asyncio.Task[Any]] = set()
        self._open_writers: set[asyncio.StreamWriter] = set()
        self.bound_port: int = 0

    @property
    def proxy_url(self) -> str:
        host = f"[{self.bind_host}]" if ":" in self.bind_host else self.bind_host
        return f"http://toolbox:{self.auth_token}@{host}:{self.bound_port}"

    async def start(self) -> str:
        if self._server is not None:
            return self.proxy_url

        if self.port_range is not None and self.requested_port == 0:
            lo, hi = self.port_range
            last_exc: OSError | None = None
            for candidate in range(lo, hi + 1):
                try:
                    self._server = await asyncio.start_server(
                        self._handle_client,
                        host=self.bind_host,
                        port=candidate,
                    )
                    self.bound_port = candidate
                    return self.proxy_url
                except OSError as exc:
                    last_exc = exc
            raise OSError(f"No free egress proxy port in {lo}-{hi}: {last_exc}")

        self._server = await asyncio.start_server(
            self._handle_client,
            host=self.bind_host,
            port=self.requested_port,
        )
        sockets = self._server.sockets or []
        if sockets:
            self.bound_port = int(sockets[0].getsockname()[1])
        return self.proxy_url

    async def close(self, timeout: float = 2.0) -> None:
        server = self._server
        self._server = None
        if server is not None:
            server.close()

        # Abort/close all open client and upstream writers so lingering CONNECT
        # tunnels terminate immediately instead of stalling wait_closed().
        writers = list(self._open_writers)
        self._open_writers.clear()
        for writer in writers:
            try:
                writer.close()
            except Exception:
                pass
            transport = getattr(writer, "transport", None)
            if transport is not None:
                try:
                    transport.abort()
                except Exception:
                    pass

        tasks = [task for task in self._client_tasks if not task.done()]
        self._client_tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*tasks, return_exceptions=True),
                    timeout=timeout,
                )
            except TimeoutError:
                pass

        if server is not None:
            close_clients = getattr(server, "close_clients", None)
            if callable(close_clients):
                try:
                    close_clients()
                except Exception:
                    pass
            try:
                await asyncio.wait_for(server.wait_closed(), timeout=timeout)
            except TimeoutError:
                abort_clients = getattr(server, "abort_clients", None)
                if callable(abort_clients):
                    try:
                        abort_clients()
                    except Exception:
                        pass
            except Exception:
                pass

    async def __aenter__(self) -> SandboxEgressProxy:
        await self.start()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.close()

    async def _send_error(self, writer: asyncio.StreamWriter, status: str, body: str) -> None:
        payload = body.encode("utf-8")
        headers = (
            f"HTTP/1.1 {status}\r\n"
            f"Content-Type: text/plain; charset=utf-8\r\n"
            f"Content-Length: {len(payload)}\r\n"
            f"Connection: close\r\n"
        )
        if status.startswith("407"):
            headers += 'Proxy-Authenticate: Basic realm="toolbox-sandbox"\r\n'
        headers += "\r\n"
        writer.write(headers.encode("ascii") + payload)
        await writer.drain()

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        current_task = asyncio.current_task()
        if current_task is not None:
            self._client_tasks.add(current_task)
        self._open_writers.add(writer)
        upstream_writer: asyncio.StreamWriter | None = None
        try:
            try:
                raw_head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10.0)
            except asyncio.CancelledError:
                raise
            except Exception:
                return

            if len(raw_head) > _MAX_HEADER_BYTES:
                await self._send_error(writer, "431 Request Header Fields Too Large", "Headers too large.")
                return

            head_text = raw_head.decode("latin-1")
            lines = head_text.split("\r\n")
            req_line = lines[0].strip()
            parts = req_line.split()
            if len(parts) < 3:
                await self._send_error(writer, "400 Bad Request", "Malformed proxy request.")
                return
            method, target = parts[0].upper(), parts[1]

            headers: dict[str, str] = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            provided_token = _parse_basic_proxy_token(headers.get("proxy-authorization", ""))
            if not provided_token or not hmac.compare_digest(provided_token, self.auth_token):
                await self._send_error(writer, "407 Proxy Authentication Required", "Proxy auth required.")
                return

            if method != "CONNECT":
                # Only permit HTTPS CONNECT tunnels to allowlisted endpoints; reject cleartext HTTP.
                parsed = urlsplit(target)
                host = (parsed.hostname or "").lower()
                await self._send_error(
                    writer,
                    "403 Forbidden",
                    f"Only HTTPS CONNECT tunnels to allowlisted hosts are permitted (blocked {method} {host}).",
                )
                return

            if ":" in target:
                host_part, port_str = target.rsplit(":", 1)
                host = host_part.strip("[]").strip().lower()
                try:
                    port = int(port_str)
                except ValueError:
                    await self._send_error(writer, "400 Bad Request", "Invalid CONNECT port.")
                    return
            else:
                host = target.strip("[]").strip().lower()
                port = 443

            if port not in self.allowed_ports or not is_host_allowed(host, self.allowed_hosts):
                logger.warning("Blocked sandbox egress CONNECT to %s:%s", host, port)
                await self._send_error(
                    writer,
                    "403 Forbidden",
                    f"Destination {host}:{port} is not on the sandbox egress allowlist.",
                )
                return

            try:
                resolved_ip, resolved_port = await resolve_public_target(host, port)
            except PermissionError as exc:
                logger.warning("Blocked private-IP sandbox egress to %s:%s (%s)", host, port, exc)
                await self._send_error(writer, "403 Forbidden", "Private or non-public destination blocked.")
                return
            except OSError as exc:
                await self._send_error(writer, "502 Bad Gateway", f"Upstream resolution failed: {exc}")
                return

            try:
                upstream_reader, upstream_writer = await asyncio.wait_for(
                    asyncio.open_connection(resolved_ip, resolved_port),
                    timeout=self.connect_timeout,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self._send_error(writer, "502 Bad Gateway", f"Upstream connect failed: {exc}")
                return

            self._open_writers.add(upstream_writer)
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()

            t1 = asyncio.create_task(_pipe_stream(reader, upstream_writer))
            t2 = asyncio.create_task(_pipe_stream(upstream_reader, writer))
            try:
                _done, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
                if pending:
                    _, still_pending = await asyncio.wait(pending, timeout=0.5)
                    for task in still_pending:
                        task.cancel()
                    await asyncio.gather(*pending, return_exceptions=True)
            except asyncio.CancelledError:
                t1.cancel()
                t2.cancel()
                await asyncio.gather(t1, t2, return_exceptions=True)
                raise
        finally:
            if upstream_writer is not None:
                self._open_writers.discard(upstream_writer)
                try:
                    upstream_writer.close()
                except Exception:
                    pass
            self._open_writers.discard(writer)
            try:
                writer.close()
            except Exception:
                pass
            if current_task is not None:
                self._client_tasks.discard(current_task)


__all__ = [
    "DEFAULT_EGRESS_ALLOW_HOSTS",
    "DEFAULT_PROXY_BIND_HOST",
    "DEFAULT_PROXY_PORT_END",
    "DEFAULT_PROXY_PORT_START",
    "DEFAULT_RESTRICTED_NETWORK",
    "SandboxEgressProxy",
    "is_host_allowed",
    "is_public_ip",
    "proxy_environment",
    "resolve_egress_allow_hosts",
    "resolve_public_target",
]
