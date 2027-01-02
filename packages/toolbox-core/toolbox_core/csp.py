"""Content-Security-Policy (CSP) policy builder and helpers for Personal Toolbox apps.

Enforces ``Content-Security-Policy`` by default (with ``TOOLBOX_CSP_REPORT_ONLY=1`` as an
instant report-only escape hatch), hashes inline ``<script type="importmap">`` blocks via
SHA-256, and never permits ``'unsafe-inline'`` or ``'unsafe-eval'`` in ``script-src``.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from urllib.parse import urlsplit

_IMPORTMAP_RE = re.compile(
    r"""<script\b[^>]*\btype\s*=\s*["']importmap["'][^>]*>([\s\S]*?)</script>""",
    re.IGNORECASE,
)

_INLINE_SCRIPT_RE = re.compile(
    r"""<script\b(?P<attrs>[^>]*)>(?P<body>[\s\S]*?)</script>""",
    re.IGNORECASE,
)

_SCRIPT_SRC_ATTR_RE = re.compile(r"""\bsrc\s*=""", re.IGNORECASE)
_SCRIPT_TYPE_MODULE_RE = re.compile(r"""\btype\s*=\s*["']module["']""", re.IGNORECASE)

_SENTRY_SCRIPT_TAG_RE = re.compile(
    r"""[ \t]*<script\b[^>]*\bsrc\s*=\s*["']https://browser\.sentry-cdn\.com/[^"']*["'][^>]*>\s*</script>[ \t]*\r?\n?""",
    re.IGNORECASE,
)

_INVALID_TOKEN_CHARS_RE = re.compile(r"[\s;\r\n]")

SENTRY_CDN_ORIGIN = "https://browser.sentry-cdn.com"


@dataclass(frozen=True)
class CSPPolicy:
    """Per-app additive CSP extras merged onto the Personal Toolbox baseline policy."""

    script_src: tuple[str, ...] = ()
    style_src: tuple[str, ...] = ()
    font_src: tuple[str, ...] = ()
    img_src: tuple[str, ...] = ()
    frame_src: tuple[str, ...] = ()
    connect_src: tuple[str, ...] = ()
    media_src: tuple[str, ...] = ()
    worker_src: tuple[str, ...] = ()
    frame_ancestors: tuple[str, ...] = ("'none'",)
    report_only: bool = False


def parse_origin(url: str) -> str:
    """Return normalized ``scheme://host[:port]`` for an http(s) URL (stripping userinfo), or ``''``."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlsplit(raw)
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").strip().lower()
        port = parsed.port
    except ValueError:
        return ""
    if scheme not in {"http", "https"} or not host:
        return ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    if port is not None:
        is_default = (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
        if not is_default:
            return f"{scheme}://{host}:{port}"
    return f"{scheme}://{host}"


def expand_loopback_origin_twin(origin: str) -> tuple[str, ...]:
    """Return parsed origin plus its HTTP ``127.0.0.1``/``localhost`` dev twin when non-HTTPS."""
    clean = parse_origin(origin)
    if not clean:
        return ()
    parsed = urlsplit(clean)
    if parsed.scheme != "http":
        return (clean,)
    host = (parsed.hostname or "").lower()
    port_suffix = f":{parsed.port}" if parsed.port is not None else ""
    if host == "127.0.0.1":
        return (clean, f"http://localhost{port_suffix}")
    if host == "localhost":
        return (clean, f"http://127.0.0.1{port_suffix}")
    return (clean,)


def sha256_csp_hash(content: str) -> str:
    """Return a CSP3 ``'sha256-<base64>'`` source expression for ``content``."""
    digest = base64.b64encode(hashlib.sha256(content.encode("utf-8")).digest()).decode("ascii")
    return f"'sha256-{digest}'"


def extract_importmap_sha256(html_doc: str) -> str | None:
    """Extract the first ``<script type="importmap">`` body and return ``'sha256-<b64>'``."""
    if not html_doc:
        return None
    match = _IMPORTMAP_RE.search(html_doc)
    if not match:
        return None
    return sha256_csp_hash(match.group(1))


def extract_inline_module_script_sha256s(html_doc: str) -> tuple[str, ...]:
    """Return ``'sha256-<b64>'`` hashes for inline ``<script type="module">`` blocks (no ``src``)."""
    if not html_doc:
        return ()
    hashes: list[str] = []
    for match in _INLINE_SCRIPT_RE.finditer(html_doc):
        attrs = match.group("attrs") or ""
        if _SCRIPT_SRC_ATTR_RE.search(attrs):
            continue
        if not _SCRIPT_TYPE_MODULE_RE.search(attrs):
            continue
        h = sha256_csp_hash(match.group("body"))
        if h not in hashes:
            hashes.append(h)
    return tuple(hashes)


def strip_sentry_script_tag(html_doc: str) -> str:
    """Remove any ``browser.sentry-cdn.com`` ``<script>`` tag from ``html_doc``."""
    if not html_doc or "browser.sentry-cdn.com" not in html_doc:
        return html_doc
    return _SENTRY_SCRIPT_TAG_RE.sub("", html_doc)


def with_sentry_csp(policy: CSPPolicy, sentry_frontend_dsn: str) -> CSPPolicy:
    """Return ``policy`` extended with Sentry CDN/ingest/replay-worker origins iff DSN is valid."""
    dsn_origin = parse_origin(sentry_frontend_dsn)
    if not dsn_origin:
        return policy
    return replace(
        policy,
        script_src=(*policy.script_src, SENTRY_CDN_ORIGIN),
        connect_src=(*policy.connect_src, dsn_origin, SENTRY_CDN_ORIGIN),
        worker_src=(*policy.worker_src, "blob:"),
    )


def _merge_sources(*groups: Iterable[str]) -> str:
    seen: list[str] = []
    for group in groups:
        for raw in group:
            token = str(raw or "").strip()
            if not token or _INVALID_TOKEN_CHARS_RE.search(token):
                continue
            if token not in seen:
                seen.append(token)
    return " ".join(seen)


def _is_env_report_only() -> bool:
    raw = os.environ.get("TOOLBOX_CSP_REPORT_ONLY", "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def build_csp_header(
    policy: CSPPolicy | None = None,
    *,
    html_doc: str = "",
    extra_script_hashes: Sequence[str] = (),
) -> tuple[str, str]:
    """Build ``(header_name, header_value)`` merging Toolbox baseline directives + policy extras.

    Enforces ``Content-Security-Policy`` by default, switching to
    ``Content-Security-Policy-Report-Only`` when ``policy.report_only`` is ``True`` or
    ``TOOLBOX_CSP_REPORT_ONLY=1`` is set in the environment.
    """
    effective = policy or CSPPolicy()
    importmap_hash = extract_importmap_sha256(html_doc) if html_doc else None

    script_hashes: list[str] = []
    if importmap_hash:
        script_hashes.append(importmap_hash)
    for h in extra_script_hashes:
        clean_h = str(h or "").strip()
        if clean_h and clean_h not in script_hashes:
            script_hashes.append(clean_h)

    img_baseline: tuple[str, ...] = (
        ("'self'", "data:", "blob:")
        if "https:" in effective.img_src
        else ("'self'", "data:", "blob:", "https://*.googleusercontent.com")
    )

    frame_ancestors = effective.frame_ancestors or ("'none'",)

    directives = [
        "default-src 'self'",
        "script-src "
        + _merge_sources(
            ("'self'",),
            script_hashes,
            ("https://accounts.google.com/gsi/client", "https://accounts.google.com/gsi/"),
            effective.script_src,
        ),
        "style-src "
        + _merge_sources(
            ("'self'", "'unsafe-inline'", "https://accounts.google.com/gsi/style"),
            effective.style_src,
        ),
        "font-src " + _merge_sources(("'self'", "data:"), effective.font_src),
        "img-src " + _merge_sources(img_baseline, effective.img_src),
        "frame-src " + _merge_sources(("https://accounts.google.com/gsi/",), effective.frame_src),
        "connect-src " + _merge_sources(("'self'", "https://accounts.google.com/gsi/"), effective.connect_src),
        "media-src " + _merge_sources(("'self'", "blob:"), effective.media_src),
        "worker-src " + _merge_sources(("'self'",), effective.worker_src),
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors " + _merge_sources(frame_ancestors),
    ]

    report_only = bool(effective.report_only) or _is_env_report_only()
    header_name = "Content-Security-Policy-Report-Only" if report_only else "Content-Security-Policy"
    return header_name, "; ".join(directives)


__all__ = [
    "CSPPolicy",
    "SENTRY_CDN_ORIGIN",
    "build_csp_header",
    "expand_loopback_origin_twin",
    "extract_importmap_sha256",
    "extract_inline_module_script_sha256s",
    "parse_origin",
    "sha256_csp_hash",
    "strip_sentry_script_tag",
    "with_sentry_csp",
]
