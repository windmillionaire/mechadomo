"""Unit tests for toolbox_core.url_safe.sanitize_http_url."""

from __future__ import annotations

import pytest

import toolbox_core
from toolbox_core.url_safe import sanitize_http_url


def test_url_safe_top_level_export() -> None:
    assert hasattr(toolbox_core, "sanitize_http_url")
    assert toolbox_core.sanitize_http_url is sanitize_http_url


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://example.com/path?a=1&b=2#frag", "https://example.com/path?a=1&b=2#frag"),
        ("  http://example.org:8080/hello  ", "http://example.org:8080/hello"),
        ("HTTPS://Maps.Google.com/?q=coffee", "https://Maps.Google.com/?q=coffee"),
        ("http://[::1]:8000/status", "http://[::1]:8000/status"),
    ],
)
def test_sanitize_http_url_accepts_valid_urls(raw: str, expected: str) -> None:
    assert sanitize_http_url(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        None,
        123,
        ["https://example.com"],
        "",
        "   ",
        "javascript:alert(1)",
        "JAVASCRIPT:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "vbscript:msgbox(1)",
        "file:///etc/passwd",
        "ftp://example.com/file.txt",
        "//evil.example.com/path",
        "/relative/path",
        "example.com/no-scheme",
        "http://",
        "https:///only-path",
        "https://:8080/no-host",
        "https://example.com:99999/bad-port",
        "https://example.com:notaport/bad-port",
        "https://[::1/bad-ipv6",
        "https://example.com/space here",
        "https://example.com/\ttab",
        "https://example.com/\r\nX-Header: 1",
        "https://example.com/\x00nul",
        "https://example.com/\x7fdel",
        "https://good.com\\@evil.com/path",
    ],
)
def test_sanitize_http_url_rejects_unsafe_or_malformed_inputs(raw: object) -> None:
    assert sanitize_http_url(raw) == ""


def test_sanitize_http_url_max_len_and_blocked_hosts() -> None:
    url = "https://example.com/" + ("a" * 50)
    assert sanitize_http_url(url, max_len=len(url)) == url
    assert sanitize_http_url(url, max_len=len(url) - 1) == ""

    blocked = ("vertexaisearch.cloud.google.com", "*.blocked.example")
    assert sanitize_http_url("https://vertexaisearch.cloud.google.com/grounding", blocked_hosts=blocked) == ""
    assert sanitize_http_url("https://VertexAISearch.Cloud.Google.com./x", blocked_hosts=blocked) == ""
    assert sanitize_http_url("https://blocked.example/path", blocked_hosts=blocked) == ""
    assert sanitize_http_url("https://sub.blocked.example/path", blocked_hosts=blocked) == ""
    assert sanitize_http_url("https://notblocked.example/path", blocked_hosts=blocked) == "https://notblocked.example/path"
