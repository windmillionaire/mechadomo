"""Unit tests for toolbox_core.ratelimit (SlidingWindowRateLimiter and extract_client_ip)."""

from __future__ import annotations

import threading
from typing import Any

import pytest
from starlette.requests import Request

from toolbox_core.ratelimit import SlidingWindowRateLimiter, extract_client_ip


def _make_request(
    *,
    client_host: str | None = "127.0.0.1",
    headers: dict[str, str] | None = None,
) -> Request:
    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1"))
        for k, v in (headers or {}).items()
    ]
    scope: dict[str, Any] = {
        "type": "http",
        "method": "POST",
        "path": "/api/auth/google",
        "headers": raw_headers,
        "client": (client_host, 54321) if client_host is not None else None,
    }
    return Request(scope)


def test_sliding_window_rate_limiter_window_retry_and_reset() -> None:
    now = [1000.0]
    limiter = SlidingWindowRateLimiter(clock=lambda: now[0])

    assert limiter.check_and_record("ip:1", limit=2, window_sec=60.0) == (True, 0)
    now[0] += 10.0
    assert limiter.check_and_record("ip:1", limit=2, window_sec=60.0) == (True, 0)

    allowed, retry_after = limiter.check_and_record("ip:1", limit=2, window_sec=60.0)
    assert allowed is False
    assert retry_after == 50

    # Other keys remain unaffected
    assert limiter.check_and_record("ip:2", limit=2, window_sec=60.0) == (True, 0)

    # Window slides past the first timestamp (at t=1000.0)
    now[0] = 1060.1
    assert limiter.check_and_record("ip:1", limit=2, window_sec=60.0) == (True, 0)
    assert limiter.check_and_record("ip:1", limit=2, window_sec=60.0)[0] is False

    # Reset clears all buckets
    limiter.reset()
    assert limiter.check_and_record("ip:1", limit=2, window_sec=60.0) == (True, 0)

    # Non-positive limit or window disables enforcement
    assert limiter.check_and_record("ip:1", limit=0, window_sec=60.0) == (True, 0)
    assert limiter.check_and_record("ip:1", limit=1, window_sec=0.0) == (True, 0)


def test_sliding_window_rate_limiter_evicts_stale_and_oldest_keys() -> None:
    now = [100.0]
    limiter = SlidingWindowRateLimiter(clock=lambda: now[0], max_keys=64)

    for i in range(64):
        now[0] += 0.1
        assert limiter.check_and_record(f"k-{i}", limit=1, window_sec=60.0) == (True, 0)

    # All 64 active -> inserting a 65th evicts oldest ("k-0")
    now[0] += 0.1
    assert limiter.check_and_record("k-64", limit=1, window_sec=60.0) == (True, 0)
    assert limiter.check_and_record("k-0", limit=1, window_sec=60.0) == (True, 0)

    # Advance past window so stale buckets are pruned cleanly
    now[0] += 120.0
    assert limiter.check_and_record("fresh", limit=1, window_sec=60.0) == (True, 0)


def test_sliding_window_rate_limiter_thread_safety() -> None:
    limiter = SlidingWindowRateLimiter(clock=lambda: 500.0)
    limit = 5
    threads_count = 16
    barrier = threading.Barrier(threads_count)
    results: list[bool] = []
    res_lock = threading.Lock()

    def _worker() -> None:
        barrier.wait()
        ok, _ = limiter.check_and_record("shared-key", limit=limit, window_sec=60.0)
        with res_lock:
            results.append(ok)

    threads = [threading.Thread(target=_worker) for _ in range(threads_count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sum(1 for ok in results if ok) == limit
    assert sum(1 for ok in results if not ok) == threads_count - limit


def test_extract_client_ip_loopback_cf_mode() -> None:
    # Loopback IPv4/IPv6/IPv4-mapped peers trust CF-Connecting-IP
    for host in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
        req = _make_request(
            client_host=host,
            headers={"CF-Connecting-IP": "203.0.113.5", "X-Forwarded-For": "198.51.100.9"},
        )
        assert extract_client_ip(req) == "203.0.113.5"
        assert extract_client_ip(req, trust_loopback_cf=False) == host

    # Non-loopback peers (including testclient) never trust CF-Connecting-IP or X-Forwarded-For
    for host in ("198.51.100.42", "testclient"):
        req = _make_request(
            client_host=host,
            headers={"CF-Connecting-IP": "203.0.113.5", "X-Forwarded-For": "198.51.100.9"},
        )
        assert extract_client_ip(req) == host

    # Loopback without CF-Connecting-IP ignores X-Forwarded-For and returns loopback peer
    req_no_cf = _make_request(
        client_host="127.0.0.1",
        headers={"X-Forwarded-For": "203.0.113.5"},
    )
    assert extract_client_ip(req_no_cf) == "127.0.0.1"

    # Missing request.client falls back to "unknown"
    req_none = _make_request(client_host=None, headers={"CF-Connecting-IP": "203.0.113.5"})
    assert extract_client_ip(req_none) == "unknown"


def test_extract_client_ip_cloud_run_cloudflare_and_direct_modes() -> None:
    # cloud_run: ignores CF-Connecting-IP & leftmost XFF; trusts rightmost XFF
    req_cr = _make_request(
        client_host="169.254.1.1",
        headers={
            "CF-Connecting-IP": "198.51.100.99",
            "X-Forwarded-For": "198.51.100.1, 203.0.113.7",
        },
    )
    assert extract_client_ip(req_cr, proxy_mode="cloud_run") == "203.0.113.7"

    req_cr_no_xff = _make_request(client_host="169.254.1.1", headers={"CF-Connecting-IP": "1.2.3.4"})
    assert extract_client_ip(req_cr_no_xff, proxy_mode="cloud_run") == "169.254.1.1"

    # cloudflare without shared_secret: trusts CF-Connecting-IP
    assert extract_client_ip(req_cr, proxy_mode="cloudflare") == "198.51.100.99"

    # cloudflare with shared_secret: requires constant-time match on configured header
    req_cf_ok = _make_request(
        client_host="169.254.1.1",
        headers={
            "CF-Connecting-IP": "198.51.100.55",
            "X-Forwarded-For": "198.51.100.1, 203.0.113.7",
            "X-Portal-Edge-Secret": "top-secret-edge-token",
        },
    )
    assert (
        extract_client_ip(
            req_cf_ok,
            proxy_mode="cloudflare",
            shared_secret="top-secret-edge-token",
            shared_secret_header="X-Portal-Edge-Secret",
        )
        == "198.51.100.55"
    )
    # Wrong secret refuses CF-Connecting-IP and falls back to rightmost XFF
    assert (
        extract_client_ip(
            req_cf_ok,
            proxy_mode="cloudflare",
            shared_secret="wrong-secret",
            shared_secret_header="X-Portal-Edge-Secret",
        )
        == "203.0.113.7"
    )
    # Missing secret + no XFF falls back to peer
    req_cf_bad_no_xff = _make_request(
        client_host="10.0.0.5",
        headers={"CF-Connecting-IP": "198.51.100.55"},
    )
    assert (
        extract_client_ip(
            req_cf_bad_no_xff,
            proxy_mode="cloudflare",
            shared_secret="top-secret-edge-token",
        )
        == "10.0.0.5"
    )

    # direct: ignores all forwarding headers
    assert extract_client_ip(req_cf_ok, proxy_mode="direct") == "169.254.1.1"

    # Invalid mode fails explicitly
    with pytest.raises(ValueError, match="Unsupported proxy_mode"):
        extract_client_ip(req_cf_ok, proxy_mode="bogus")
