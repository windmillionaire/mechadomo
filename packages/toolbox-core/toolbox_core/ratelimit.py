"""Thread-safe sliding-window rate limiter and proxy-aware client IP extraction."""

from __future__ import annotations

import hmac
import ipaddress
import math
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Literal

from fastapi import Request

ProxyMode = Literal["loopback_cf", "cloud_run", "cloudflare", "direct"]
_VALID_PROXY_MODES = frozenset({"loopback_cf", "cloud_run", "cloudflare", "direct"})


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter keyed by caller identity."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] | None = None,
        max_keys: int = 2048,
    ) -> None:
        self._clock = clock or time.monotonic
        self._max_keys = max(64, int(max_keys))
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def check_and_record(self, key: str, *, limit: int, window_sec: float) -> tuple[bool, int]:
        """Record a request if under ``limit`` in the last ``window_sec``.

        Returns ``(allowed, retry_after_sec)``.
        """
        if limit <= 0 or window_sec <= 0:
            return True, 0
        now = self._clock()
        cutoff = now - window_sec
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) >= self._max_keys:
                    stale = [k for k, dq in self._buckets.items() if not dq or dq[-1] <= cutoff]
                    for k in stale:
                        del self._buckets[k]
                    if len(self._buckets) >= self._max_keys:
                        oldest_key = min(
                            self._buckets,
                            key=lambda k: self._buckets[k][-1] if self._buckets[k] else 0.0,
                        )
                        del self._buckets[oldest_key]
                bucket = deque()
                self._buckets[key] = bucket
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, math.ceil(bucket[0] + window_sec - now))
                return False, retry_after
            bucket.append(now)
            return True, 0

    def reset(self) -> None:
        """Clear all recorded rate-limit buckets."""
        with self._lock:
            self._buckets.clear()


def _is_loopback_host(host: str) -> bool:
    clean = host.strip().lower()
    if not clean:
        return False
    if clean.startswith("[") and clean.endswith("]"):
        clean = clean[1:-1]
    if clean in {"127.0.0.1", "::1", "::ffff:127.0.0.1"}:
        return True
    try:
        addr = ipaddress.ip_address(clean)
    except ValueError:
        return False
    if addr.is_loopback:
        return True
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped.is_loopback
    return False


def _rightmost_xff(request: Request) -> str:
    raw = (request.headers.get("x-forwarded-for") or "").strip()
    if not raw:
        return ""
    parts = [part.strip() for part in raw.split(",") if part.strip()]
    return parts[-1] if parts else ""


def _cf_connecting_ip(request: Request) -> str:
    return (request.headers.get("cf-connecting-ip") or "").strip()


def extract_client_ip(
    request: Request,
    *,
    trust_loopback_cf: bool = True,
    proxy_mode: str = "loopback_cf",
    shared_secret: str = "",
    shared_secret_header: str = "X-Toolbox-Edge-Secret",
) -> str:
    """Extract a non-spoofable client IP according to the active reverse-proxy trust model.

    Supported ``proxy_mode`` values:
    - ``"loopback_cf"`` (default for tunneled localhost apps): trust ``CF-Connecting-IP`` ONLY
      when ``trust_loopback_cf`` is True and the TCP peer is loopback (``127.0.0.1`` / ``::1``).
      Never trusts arbitrary ``X-Forwarded-For`` or ``CF-Connecting-IP`` from non-loopback peers.
    - ``"cloud_run"``: trust the rightmost ``X-Forwarded-For`` entry appended by Google Frontend
      (ignoring client-spoofable ``CF-Connecting-IP`` and leftmost ``X-Forwarded-For`` entries).
    - ``"cloudflare"``: trust ``CF-Connecting-IP`` when ``shared_secret`` is empty OR matches
      ``shared_secret_header`` in constant time; otherwise fall back to rightmost ``X-Forwarded-For``
      and then ``request.client.host``.
    - ``"direct"``: ignore all forwarding headers and use ``request.client.host``.
    """
    mode = (proxy_mode or "loopback_cf").strip().lower()
    if mode not in _VALID_PROXY_MODES:
        raise ValueError(
            f"Unsupported proxy_mode {proxy_mode!r}; expected one of {', '.join(sorted(_VALID_PROXY_MODES))}."
        )

    peer = (request.client.host if request.client and request.client.host else "").strip()

    if mode == "direct":
        return peer or "unknown"

    if mode == "loopback_cf":
        if trust_loopback_cf and _is_loopback_host(peer):
            cf_ip = _cf_connecting_ip(request)
            if cf_ip:
                return cf_ip
        return peer or "unknown"

    if mode == "cloud_run":
        xff_right = _rightmost_xff(request)
        if xff_right:
            return xff_right
        return peer or "unknown"

    # mode == "cloudflare"
    secret = shared_secret or ""
    if secret:
        provided = (request.headers.get(shared_secret_header) or "").strip()
        secret_ok = bool(provided) and hmac.compare_digest(provided, secret)
    else:
        secret_ok = True

    if secret_ok:
        cf_ip = _cf_connecting_ip(request)
        if cf_ip:
            return cf_ip

    xff_right = _rightmost_xff(request)
    if xff_right:
        return xff_right
    return peer or "unknown"


__all__ = [
    "ProxyMode",
    "SlidingWindowRateLimiter",
    "extract_client_ip",
]
