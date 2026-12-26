"""Shared loopback verification and HTTP client helpers for cross-app internal bridges."""

from __future__ import annotations

import hmac
import logging
from collections.abc import Mapping
from typing import Any

import requests
from fastapi import HTTPException, Request

logger = logging.getLogger("toolbox_core.bridges")

INTERNAL_TOKEN_HEADER = "X-Internal-Context-Token"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1", "testclient"})
FORBIDDEN_PROXY_HEADERS = (
    "cf-connecting-ip",
    "cf-ray",
    "x-forwarded-for",
    "x-real-ip",
)


def _extract_bridge_token(request: Request) -> str:
    direct = (request.headers.get(INTERNAL_TOKEN_HEADER) or "").strip()
    if direct:
        return direct
    legacy = (request.headers.get("x-internal-token") or "").strip()
    if legacy:
        return legacy
    auth_hdr = (request.headers.get("authorization") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    return ""


def verify_internal_bridge_request(request: Request, expected_token: str | None) -> None:
    """Enforce loopback origin, reject proxy headers, and verify bridge token in constant time.

    Raises ``HTTPException(503)`` when the bridge token is not configured and
    ``HTTPException(403)`` when the caller is non-loopback, proxied, or unauthorized.
    """
    expected = (expected_token or "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="Internal context bridge is not configured.")

    client_host = (request.client.host if request.client else "").strip().lower()
    if client_host not in LOOPBACK_HOSTS:
        raise HTTPException(status_code=403, detail="Internal bridge requires loopback access.")

    for hdr in FORBIDDEN_PROXY_HEADERS:
        if (request.headers.get(hdr) or "").strip():
            raise HTTPException(
                status_code=403,
                detail="Proxied access to internal context bridge is forbidden.",
            )

    provided = _extract_bridge_token(request)
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=403, detail="Invalid internal bridge token.")


def fetch_internal_bridge(
    url: str | None,
    token: str | None,
    *,
    params: Mapping[str, Any] | None = None,
    timeout: float = 4.0,
) -> dict[str, Any] | None:
    """Fetch JSON dict from a sibling app's loopback internal bridge, degrading to ``None``."""
    clean_url = (url or "").strip()
    clean_token = (token or "").strip()
    if not clean_url or not clean_token:
        return None

    try:
        resp = requests.get(
            clean_url,
            params=dict(params) if params is not None else None,
            headers={INTERNAL_TOKEN_HEADER: clean_token},
            timeout=timeout,
        )
    except requests.RequestException as exc:
        logger.warning("Internal bridge request failed for %s: %s", clean_url, exc)
        return None

    if resp.status_code != 200:
        logger.warning("Internal bridge %s returned HTTP %s", clean_url, resp.status_code)
        return None

    try:
        payload = resp.json()
    except ValueError as exc:
        logger.warning("Internal bridge %s returned invalid JSON: %s", clean_url, exc)
        return None

    if not isinstance(payload, dict):
        logger.warning("Internal bridge %s returned non-object JSON payload", clean_url)
        return None

    return payload
