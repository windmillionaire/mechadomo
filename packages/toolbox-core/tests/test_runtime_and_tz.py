from __future__ import annotations

import builtins
import sys
import types
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from toolbox_core import tz
from toolbox_core.runtime import detect_git_release, init_sentry, run_uvicorn


def test_init_sentry_disabled_and_sdk3_config(monkeypatch: pytest.MonkeyPatch) -> None:
    assert init_sentry("") is False
    assert init_sentry("   ") is False

    captured: dict[str, Any] = {}
    fake_sentry = types.SimpleNamespace(init=lambda **kw: captured.update(kw))
    monkeypatch.setitem(sys.modules, "sentry_sdk", fake_sentry)

    ok = init_sentry(
        "https://public@example.ingest.sentry.io/1",
        environment="staging",
        traces_sample_rate=0.1,
        user_info=False,
        release="demo@abc123",
    )
    assert ok is True
    assert captured["dsn"] == "https://public@example.ingest.sentry.io/1"
    assert captured["environment"] == "staging"
    assert captured["release"] == "demo@abc123"
    assert captured["data_collection"] == {"user_info": False}

    sampler = captured["traces_sampler"]
    assert sampler({"asgi_scope": {"path": "/healthz"}}) == 0.0
    assert sampler({"asgi_scope": {"path": "/api/me"}}) == 0.1


def test_init_sentry_missing_sdk_returns_false(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "sentry_sdk", raising=False)
    real_import = builtins.__import__

    def _fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "sentry_sdk":
            raise ImportError("no sentry_sdk")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _fake_import)
    assert init_sentry("https://public@example.ingest.sentry.io/1") is False


def test_detect_git_release_and_run_uvicorn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SENTRY_RELEASE", "spending-tracker@override")
    assert detect_git_release("spending-tracker", tmp_path) == "spending-tracker@override"

    monkeypatch.delenv("SENTRY_RELEASE", raising=False)
    assert detect_git_release("spending-tracker", tmp_path) == "spending-tracker@0.1.0"

    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "toolbox_core.runtime.uvicorn.run",
        lambda target, **kw: calls.append({"target": target, **kw}),
    )
    run_uvicorn("app.main:app", host="127.0.0.1", port=8110, graceful_shutdown=5)
    assert len(calls) == 1
    assert calls[0]["target"] == "app.main:app"
    assert calls[0]["port"] == 8110
    assert calls[0]["timeout_graceful_shutdown"] == 5
    assert calls[0]["proxy_headers"] is True
    assert calls[0]["forwarded_allow_ips"] == "127.0.0.1"


def test_tz_validation_normalization_and_request_resolution() -> None:
    assert tz.DEFAULT_TZ == "UTC"
    assert tz.validate_tz("America/Los_Angeles") == "America/Los_Angeles"
    assert tz.validate_tz("Invalid/Zone") is None
    assert tz.validate_tz("../etc/passwd") is None
    assert tz.validate_tz("/UTC") is None
    assert tz.validate_tz("A" * 65) is None

    assert tz.normalize_tz("Europe/Paris") == "Europe/Paris"
    assert tz.normalize_tz("bad", default="America/New_York") == "America/New_York"
    assert tz.normalize_tz("bad", default="also-bad") == "UTC"
    assert str(tz.zoneinfo_or_default("Asia/Tokyo")) == "Asia/Tokyo"

    req = types.SimpleNamespace(
        headers={tz.TZ_HEADER: "America/Chicago"},
        cookies={tz.TZ_COOKIE: "Europe/London"},
    )
    assert tz.resolve_request_tz(req, explicit_tz="Asia/Tokyo", pinned_tz="UTC") == "Asia/Tokyo"
    assert tz.resolve_request_tz(req, explicit_tz="bad", pinned_tz="America/Denver") == "America/Denver"
    assert tz.resolve_request_tz(req) == "America/Chicago"

    req_cookie_only = types.SimpleNamespace(headers={}, cookies={tz.TZ_COOKIE: "Europe/London"})
    assert tz.resolve_request_tz(req_cookie_only) == "Europe/London"
    assert tz.resolve_request_tz(None, fallback_tz="America/New_York") == "America/New_York"
    assert tz.resolve_request_tz(None) == "UTC"


def test_tz_day_bounds_dst_and_local_formatting() -> None:
    # 2026-03-08 is US DST spring-forward (23-hour day in America/Los_Angeles).
    start_sf, end_sf = tz.local_day_bounds_utc(date(2026, 3, 8), "America/Los_Angeles")
    assert (end_sf - start_sf).total_seconds() == 23 * 3600

    # 2026-11-01 is US DST fall-back (25-hour day in America/Los_Angeles).
    start_fb, end_fb = tz.local_day_bounds_utc("2026-11-01", "America/Los_Angeles")
    assert (end_fb - start_fb).total_seconds() == 25 * 3600

    # UTC timestamp at 02:30Z on July 10 is still July 9 in Los Angeles (UTC-7).
    local_dt = tz.parse_iso_to_local("2026-07-10T02:30:00Z", "America/Los_Angeles")
    assert local_dt is not None
    assert local_dt.date().isoformat() == "2026-07-09"
    assert local_dt.hour == 19

    assert tz.utc_iso_to_local_date("2026-07-10T02:30:00Z", "America/Los_Angeles") == "2026-07-09"
    assert tz.format_local_date(datetime(2026, 7, 10, 2, 30, tzinfo=UTC), "America/Los_Angeles") == "2026-07-09"
    assert tz.format_local_date(date(2026, 7, 9), "America/Los_Angeles") == "2026-07-09"
    assert tz.parse_iso_to_local("not-a-timestamp") is None

    now = tz.now_in_tz("America/New_York")
    assert now.tzinfo is not None
    assert tz.today_iso_in_tz("America/New_York") == tz.today_in_tz("America/New_York").isoformat()
