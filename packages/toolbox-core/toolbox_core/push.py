"""Shared multi-app Web Push client, SQLite persistence mixin, background dispatcher, and FastAPI routes."""

from __future__ import annotations

import atexit
import hashlib
import hmac
import inspect
import json
import logging
import re
import threading
import time
import weakref
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as wait_futures
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import requests
from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict

from toolbox_core.preferences import (
    SuitePrefsDB,
    default_suite_prefs,
    resolve_settings_suite_prefs_db,
)

logger = logging.getLogger("toolbox_core.push")

PUSH_TIMEOUT_SECONDS = 6.0

_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]*$")
_TIME_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_OPTIONAL_BODY = Body(default=None)


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _validate_hhmm(raw: Any, *, field_name: str = "time", allow_empty: bool = False) -> str:
    val = str(raw if raw is not None else "").strip()
    if not val:
        if allow_empty:
            return ""
        raise ValueError(f"{field_name} must be in HH:MM 24-hour format.")
    if not _TIME_HHMM_RE.match(val):
        raise ValueError(f"{field_name} must be in HH:MM 24-hour format (00:00-23:59).")
    return val


def _invoke_cb(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    sig = inspect.signature(fn)
    params = list(sig.parameters.values())
    has_var_pos = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
    positional = [
        p
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    pos_args = args if has_var_pos else args[: len(positional)]
    bound_pos_names = {p.name for p in positional[: len(pos_args)]}
    kw_names = {
        p.name
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    call_kwargs: dict[str, Any] = {}
    for key, value in kwargs.items():
        if key in bound_pos_names:
            continue
        if key in kw_names:
            call_kwargs[key] = value
        elif has_var_kw and not any(arg is value for arg in pos_args):
            call_kwargs[key] = value
    return fn(*pos_args, **call_kwargs)


class PushClientError(Exception):
    """Raised when syncing or triggering Web Push via the Cloudflare Worker fails."""

    def __init__(self, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


def subscription_id_for_endpoint(endpoint: str) -> str:
    """Derive a deterministic, URL-safe Worker KV subscription ID from a Web Push endpoint."""
    digest = hashlib.sha256((endpoint or "").strip().encode("utf-8")).hexdigest()[:28]
    return f"sub_{digest}"


def opaque_user_key(user_key_seed: str, secret_key: str, *, app_key: str = "health") -> str:
    """Derive a stable, non-PII opaque user key for Cloudflare KV.

    Health passes ``user_key_seed=user["id"]`` with ``app_key="health"`` so existing
    KV keys (``hmac(secret, f"health:{user_id}")``) stay 100% compatible.
    New apps pass ``user_key_seed=user["email"].lower()`` with ``app_key=<app_key>``.
    """
    prefix = (app_key or "health").strip().lower()
    mac = hmac.new(
        (secret_key or "toolbox-push").encode("utf-8"),
        f"{prefix}:{user_key_seed}".encode(),
        hashlib.sha256,
    ).hexdigest()[:24]
    return f"u_{mac}"


@dataclass(frozen=True)
class PushReminderSlot:
    """Declarative push reminder schedule slot definition for a Personal Toolbox app."""

    id: str
    label: str
    description: str = ""
    default_enabled: bool = False
    default_time: str = "09:00"
    title: str = "Reminder"
    body: str = ""
    url: str = "/"
    tag: str = ""
    icon: str = ""
    supports_skip_if_done: bool = True
    days_of_week: tuple[int, ...] | None = None


def resolve_slot_default_time(
    slot: PushReminderSlot,
    suite_prefs: Mapping[str, Any] | None = None,
) -> str:
    """Resolve ``@suite.morning`` / ``@suite.evening`` placeholders or explicit ``HH:MM`` time."""
    raw = (slot.default_time or "").strip()
    if raw == "@suite.morning":
        cand = str((suite_prefs or {}).get("reminder_morning_time") or "08:30").strip()
        return cand if _TIME_HHMM_RE.match(cand) else "08:30"
    if raw == "@suite.evening":
        cand = str((suite_prefs or {}).get("reminder_evening_time") or "20:30").strip()
        return cand if _TIME_HHMM_RE.match(cand) else "20:30"
    return raw if _TIME_HHMM_RE.match(raw) else "09:00"


def _extract_slot_override(prefs: Mapping[str, Any], slot_id: str) -> Mapping[str, Any]:
    raw_slots = prefs.get("slots")
    if isinstance(raw_slots, Mapping):
        entry = raw_slots.get(slot_id)
        if isinstance(entry, Mapping):
            return entry
    elif isinstance(raw_slots, Sequence) and not isinstance(raw_slots, (str, bytes)):
        for item in raw_slots:
            if isinstance(item, Mapping) and str(item.get("id") or "").strip().lower() == slot_id:
                return item
    return {}


def format_push_preferences(
    raw_prefs: Mapping[str, Any],
    slots: Sequence[PushReminderSlot],
    *,
    suite_prefs: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Build both the compatibility ``preferences`` dict and declarative ``slots`` list."""
    enabled = bool(raw_prefs.get("enabled", True))
    skip_if_done = bool(raw_prefs.get("skip_if_done", True))
    prefs_out: dict[str, Any] = {
        **dict(raw_prefs),
        "enabled": enabled,
        "skip_if_done": skip_if_done,
    }
    slots_out: list[dict[str, Any]] = []

    for slot in slots:
        sid = slot.id.strip().lower()
        ov = _extract_slot_override(raw_prefs, sid)
        default_time = resolve_slot_default_time(slot, suite_prefs)

        flat_en_key = f"{sid}_enabled"
        flat_tm_key = f"{sid}_time"

        if "enabled" in ov and ov["enabled"] is not None:
            slot_enabled = bool(ov["enabled"])
        elif flat_en_key in raw_prefs and raw_prefs[flat_en_key] is not None:
            slot_enabled = bool(raw_prefs[flat_en_key])
        else:
            slot_enabled = bool(slot.default_enabled)

        raw_time = ov.get("time") or raw_prefs.get(flat_tm_key) or ""
        slot_time = str(raw_time).strip()
        if not _TIME_HHMM_RE.match(slot_time):
            slot_time = default_time

        # Keep health-compatible flat keys alongside generic slots array
        prefs_out[flat_en_key] = slot_enabled
        prefs_out[flat_tm_key] = slot_time

        slot_obj: dict[str, Any] = {
            "id": sid,
            "label": slot.label,
            "description": slot.description,
            "enabled": slot_enabled,
            "time": slot_time,
            "default_time": default_time,
            "supports_skip_if_done": bool(slot.supports_skip_if_done),
            "title": slot.title,
            "url": slot.url,
        }
        if slot.days_of_week:
            slot_obj["days_of_week"] = list(slot.days_of_week)
        slots_out.append(slot_obj)

    prefs_out["slots"] = slots_out
    return prefs_out, slots_out


def build_reminder_rules(
    slots: Sequence[PushReminderSlot],
    prefs: Mapping[str, Any],
    *,
    app_key: str = "",
    suite_prefs: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Build Cloudflare Worker ``reminders`` rule dicts from declarative slots + user prefs."""
    formatted_prefs, formatted_slots = format_push_preferences(
        prefs, slots, suite_prefs=suite_prefs
    )
    skip_if_done = bool(formatted_prefs.get("skip_if_done", True))
    slot_by_id = {s.id.strip().lower(): s for s in slots}
    rules: list[dict[str, Any]] = []

    for entry in formatted_slots:
        if not entry["enabled"]:
            continue
        sid = entry["id"]
        spec = slot_by_id[sid]
        rule: dict[str, Any] = {
            "id": sid,
            "enabled": True,
            "time": entry["time"],
            "title": spec.title,
            "body": spec.body,
            "url": spec.url or "/",
            "tag": spec.tag or (f"{app_key}-{sid}" if app_key else sid),
            "skip_if_done": bool(skip_if_done and spec.supports_skip_if_done),
            "done_slot": sid,
        }
        if spec.icon.strip():
            rule["icon"] = spec.icon.strip()[:260]
        if spec.days_of_week:
            rule["days_of_week"] = list(spec.days_of_week)
        rules.append(rule)
    return rules


def _extract_error(resp: requests.Response) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict) and data.get("error"):
            return str(data["error"])
    except ValueError:
        pass
    return resp.text.strip()[:200]


class WorkerPushClient:
    """Shared client for the Cloudflare Worker Web Push hub (``/_toolbox/push/*``)."""

    def __init__(
        self,
        settings: Any,
        *,
        app_key: str = "",
        user_key_prefix: str | None = None,
        slots: Sequence[PushReminderSlot] = (),
    ) -> None:
        self.settings = settings
        self.app_key = (app_key or str(getattr(settings, "app_key", "") or "")).strip().lower()
        self.user_key_prefix = (user_key_prefix or self.app_key or "health").strip().lower()
        self.slots: tuple[PushReminderSlot, ...] = tuple(slots)

    @property
    def configured(self) -> bool:
        return bool(getattr(self.settings, "push_configured", False))

    @property
    def base_url(self) -> str:
        return str(getattr(self.settings, "effective_push_worker_url", "") or "").strip().rstrip("/")

    @property
    def origin(self) -> str:
        return str(
            getattr(self.settings, "origin", "")
            or getattr(self.settings, "health_origin", "")
            or ""
        ).strip().rstrip("/")

    def _headers(self) -> dict[str, str]:
        token = str(getattr(self.settings, "push_api_token", "") or "").strip()
        return {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "toolbox-push-client/1.0",
        }

    def _require_configured(self) -> None:
        if not self.configured:
            raise PushClientError(
                "Web Push is not configured on this server "
                "(set PUSH_API_TOKEN and VAPID_PUBLIC_KEY in .env).",
                status_code=503,
            )

    def _resolve_seed(self, *, user_id: str | None, user_key_seed: str | None) -> str:
        seed = user_key_seed if user_key_seed is not None else user_id
        if seed is None or not str(seed).strip():
            raise ValueError("user_key_seed (or user_id) is required.")
        return str(seed).strip()

    def derive_user_key(self, seed: str) -> str:
        secret = str(getattr(self.settings, "app_secret_key", "") or "")
        return opaque_user_key(seed, secret, app_key=self.user_key_prefix)

    def sync_subscription(
        self,
        *,
        user_id: str | None = None,
        user_key_seed: str | None = None,
        sub: Mapping[str, Any],
        prefs: Mapping[str, Any],
        timezone: str,
        reminders: Sequence[Mapping[str, Any]] | None = None,
        quiet_hours_start: str = "",
        quiet_hours_end: str = "",
    ) -> dict[str, Any]:
        self._require_configured()
        seed = self._resolve_seed(user_id=user_id, user_key_seed=user_key_seed)
        sub_id = str(sub.get("sub_id") or subscription_id_for_endpoint(str(sub["endpoint"])))
        url = f"{self.base_url}/_toolbox/push/subscriptions/{sub_id}"

        resolved_reminders = (
            [dict(r) for r in reminders]
            if reminders is not None
            else build_reminder_rules(self.slots, prefs, app_key=self.app_key)
        )
        qh_start = str(quiet_hours_start or "").strip()
        qh_end = str(quiet_hours_end or "").strip()
        payload: dict[str, Any] = {
            "app_key": self.app_key,
            "user_key": self.derive_user_key(seed),
            "origin": self.origin,
            "endpoint": str(sub["endpoint"]),
            "p256dh": str(sub["p256dh"]),
            "auth": str(sub["auth"]),
            "device_label": str(sub.get("device_label") or ""),
            "timezone": timezone or "UTC",
            "enabled": bool(prefs.get("enabled", True)),
            "reminders": resolved_reminders,
            "quiet_hours_start": qh_start if _TIME_HHMM_RE.match(qh_start) else "",
            "quiet_hours_end": qh_end if _TIME_HHMM_RE.match(qh_end) else "",
        }
        try:
            resp = requests.put(
                url,
                headers=self._headers(),
                json=payload,
                timeout=PUSH_TIMEOUT_SECONDS,
            )
        except requests.RequestException as exc:
            logger.warning("Push subscription sync failed: %s", exc)
            raise PushClientError(
                "Could not reach Cloudflare Worker push service.", status_code=502
            ) from exc
        if not resp.ok:
            detail = _extract_error(resp)
            raise PushClientError(
                detail or f"Worker push sync failed (HTTP {resp.status_code}).",
                status_code=502,
            )
        return resp.json()

    def delete_subscription(
        self,
        *,
        sub_id: str,
        user_id: str | None = None,
        user_key_seed: str | None = None,
    ) -> None:
        if not self.configured or not sub_id:
            return
        url = f"{self.base_url}/_toolbox/push/subscriptions/{sub_id}"
        params: dict[str, str] = {"app_key": self.app_key}
        raw_seed = user_key_seed if user_key_seed is not None else user_id
        if raw_seed:
            params["user_key"] = self.derive_user_key(str(raw_seed).strip())
        try:
            requests.delete(
                url,
                headers=self._headers(),
                params=params,
                timeout=PUSH_TIMEOUT_SECONDS,
            )
        except requests.RequestException as exc:
            logger.warning("Push subscription delete failed: %s", exc)

    def list_active_sub_ids(
        self,
        *,
        user_id: str | None = None,
        user_key_seed: str | None = None,
    ) -> set[str] | None:
        """Return live subscription IDs stored in Worker KV for this user, or ``None`` if unreachable."""
        if not self.configured:
            return None
        seed = self._resolve_seed(user_id=user_id, user_key_seed=user_key_seed)
        url = f"{self.base_url}/_toolbox/push/subscriptions"
        params = {
            "app_key": self.app_key,
            "user_key": self.derive_user_key(seed),
        }
        try:
            resp = requests.get(url, headers=self._headers(), params=params, timeout=4.0)
            if not resp.ok:
                return None
            data = resp.json()
            raw_ids = data.get("sub_ids") if isinstance(data, dict) else None
            if not isinstance(raw_ids, list):
                return None
            return {str(sid) for sid in raw_ids if sid}
        except (requests.RequestException, ValueError) as exc:
            logger.debug("Push subscription reconciliation skipped: %s", exc)
            return None

    def mark_done_safe(
        self,
        *,
        user_id: str | None = None,
        user_key_seed: str | None = None,
        slot: str,
        local_date: str,
    ) -> bool:
        """Fire-and-forget safe ping so the Worker skips today's reminder if already done."""
        if not self.configured:
            return False
        seed = self._resolve_seed(user_id=user_id, user_key_seed=user_key_seed)
        url = f"{self.base_url}/_toolbox/push/mark-done"
        payload = {
            "app_key": self.app_key,
            "user_key": self.derive_user_key(seed),
            "slot": slot,
            "local_date": local_date[:10],
        }
        try:
            resp = requests.post(url, headers=self._headers(), json=payload, timeout=4.0)
            return bool(resp.ok)
        except requests.RequestException as exc:
            logger.debug("Push mark-done ping skipped (%s): %s", slot, exc)
            return False

    def update_daily_summary_safe(
        self,
        *,
        user_id: str | None = None,
        user_key_seed: str | None = None,
        slot: str,
        local_date: str,
        body: str,
        title: str = "",
    ) -> bool:
        """Fire-and-forget safe sync of today's summary text so scheduled pushes include it while asleep."""
        if not self.configured or not body.strip():
            return False
        seed = self._resolve_seed(user_id=user_id, user_key_seed=user_key_seed)
        url = f"{self.base_url}/_toolbox/push/daily-summary"
        payload: dict[str, Any] = {
            "app_key": self.app_key,
            "user_key": self.derive_user_key(seed),
            "slot": slot,
            "local_date": local_date[:10],
            "body": body.strip()[:260],
        }
        if title.strip():
            payload["title"] = title.strip()[:120]
        try:
            resp = requests.post(url, headers=self._headers(), json=payload, timeout=4.0)
            return bool(resp.ok)
        except requests.RequestException as exc:
            logger.debug("Push daily-summary sync skipped (%s): %s", slot, exc)
            return False

    def send_test(
        self,
        *,
        user_id: str | None = None,
        user_key_seed: str | None = None,
        sub_id: str = "",
        title: str | None = None,
        body: str | None = None,
        url: str = "/",
        tag: str = "",
        icon: str = "",
    ) -> dict[str, Any]:
        self._require_configured()
        seed = self._resolve_seed(user_id=user_id, user_key_seed=user_key_seed)
        endpoint = f"{self.base_url}/_toolbox/push/test"
        default_title = (
            self.slots[0].title
            if self.slots
            else f"{getattr(self.settings, 'app_name', 'Toolbox')} Reminder"
        )
        default_body = (
            self.slots[0].body
            if self.slots and self.slots[0].body
            else "Push notifications are active on this device."
        )
        default_url = self.slots[0].url if self.slots and self.slots[0].url else "/"
        payload: dict[str, Any] = {
            "app_key": self.app_key,
            "user_key": self.derive_user_key(seed),
            "title": (title or default_title).strip()[:120],
            "body": (body or default_body).strip()[:260],
            "url": (url or default_url).strip()[:260],
        }
        if sub_id:
            payload["sub_id"] = sub_id
        if tag.strip():
            payload["tag"] = tag.strip()[:64]
        if icon.strip():
            payload["icon"] = icon.strip()[:260]
        try:
            resp = requests.post(endpoint, headers=self._headers(), json=payload, timeout=10.0)
        except requests.RequestException as exc:
            logger.warning("Push test send failed: %s", exc)
            raise PushClientError(
                "Could not reach Cloudflare Worker push service.", status_code=502
            ) from exc
        if not resp.ok:
            detail = _extract_error(resp)
            raise PushClientError(
                detail or f"Test notification failed (HTTP {resp.status_code}).",
                status_code=resp.status_code if resp.status_code in {400, 404, 503} else 502,
            )
        return resp.json()


class PushBackgroundDispatcher:
    """Bounded, coalescing background executor for fire-and-forget Web Push syncs."""

    def __init__(self, *, max_workers: int = 2, thread_name_prefix: str = "toolbox-push") -> None:
        self._max_workers = max(1, int(max_workers))
        self._thread_name_prefix = thread_name_prefix or "toolbox-push"
        self._lock = threading.Lock()
        self._executor: ThreadPoolExecutor | None = None
        self._closed = False
        self._coalesced_jobs: dict[tuple[str, ...], dict[str, Any]] = {}
        self._pending_futures: set[Future[Any]] = set()

    @property
    def max_workers(self) -> int:
        return self._max_workers

    @property
    def is_shutdown(self) -> bool:
        with self._lock:
            return self._closed

    def _ensure_executor_locked(self) -> ThreadPoolExecutor | None:
        if self._closed:
            return None
        if self._executor is None:
            self._executor = ThreadPoolExecutor(
                max_workers=self._max_workers,
                thread_name_prefix=self._thread_name_prefix,
            )
        return self._executor

    def _on_future_done(self, fut: Future[Any]) -> None:
        with self._lock:
            self._pending_futures.discard(fut)

    def reopen(self) -> None:
        """Allow reuse if an app lifespan starts again after shutdown."""
        with self._lock:
            if self._closed:
                self._closed = False
                self._executor = None

    def submit_task(self, fn: Callable[[], Any]) -> bool:
        """Submit a bounded fire-and-forget background task."""

        def _wrapped() -> None:
            try:
                fn()
            except Exception as exc:  # noqa: BLE001
                logger.debug("Background push task skipped: %s", exc)

        with self._lock:
            executor = self._ensure_executor_locked()
            if executor is None:
                return False
            try:
                fut = executor.submit(_wrapped)
            except RuntimeError:
                return False
            self._pending_futures.add(fut)
        fut.add_done_callback(self._on_future_done)
        return True

    def submit_mark_done(
        self,
        push: Any,
        user_key_seed: str,
        slot: str,
        local_date: str,
    ) -> bool:
        if not getattr(push, "configured", False):
            return False
        day = str(local_date)[:10]

        def _task() -> None:
            push.mark_done_safe(user_id=user_key_seed, slot=slot, local_date=day)

        return self.submit_task(_task)

    def submit_coalesced(self, key: tuple[str, ...], fn: Callable[[], Any]) -> bool:
        """Coalesce bursts of identical background jobs (e.g. daily-summary updates) by ``key``."""
        with self._lock:
            if self._closed:
                return False
            existing = self._coalesced_jobs.get(key)
            if existing is not None:
                existing["fn"] = fn
                if existing["state"] == "running":
                    existing["rerun"] = True
                return True
            executor = self._ensure_executor_locked()
            if executor is None:
                return False
            self._coalesced_jobs[key] = {"state": "queued", "rerun": False, "fn": fn}
            try:
                fut = executor.submit(self._run_coalesced, key)
            except RuntimeError:
                self._coalesced_jobs.pop(key, None)
                return False
            self._pending_futures.add(fut)
        fut.add_done_callback(self._on_future_done)
        return True

    def _run_coalesced(self, key: tuple[str, ...]) -> None:
        while True:
            with self._lock:
                job = self._coalesced_jobs.get(key)
                if job is None:
                    return
                job["state"] = "running"
                job["rerun"] = False
                cur_fn = job["fn"]
            try:
                cur_fn()
            except Exception as exc:  # noqa: BLE001
                logger.debug("Coalesced push task skipped (%s): %s", key, exc)
            with self._lock:
                job = self._coalesced_jobs.get(key)
                if job is None or not job["rerun"] or self._closed:
                    self._coalesced_jobs.pop(key, None)
                    return

    def flush(self, *, timeout: float | None = 5.0) -> None:
        """Wait for currently pending background push jobs to finish."""
        deadline = None if timeout is None else (time.monotonic() + timeout)
        while True:
            with self._lock:
                pending = list(self._pending_futures)
            if not pending:
                return
            remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
            wait_futures(pending, timeout=remaining)
            if deadline is not None and time.monotonic() >= deadline:
                return

    def shutdown(self, *, wait: bool = True, timeout: float = 5.0) -> None:
        """Stop accepting new jobs and shut down the bounded thread pool cleanly."""
        with self._lock:
            self._closed = True
            for job in self._coalesced_jobs.values():
                job["rerun"] = False
            executor = self._executor
            self._executor = None
            pending = list(self._pending_futures)
        if executor is None:
            return
        if wait and pending:
            wait_futures(pending, timeout=max(0.0, timeout))
        still_running = any(not f.done() for f in pending)
        executor.shutdown(wait=wait and not still_running, cancel_futures=still_running or not wait)


_DISPATCHER_LOCK = threading.Lock()
_CLIENT_DISPATCHERS: weakref.WeakKeyDictionary[Any, PushBackgroundDispatcher] = (
    weakref.WeakKeyDictionary()
)
_DEFAULT_DISPATCHER = PushBackgroundDispatcher(max_workers=2)
atexit.register(_DEFAULT_DISPATCHER.shutdown, wait=False)


def bind_push_dispatcher(push: Any, dispatcher: PushBackgroundDispatcher) -> None:
    """Associate a push client instance with an app-scoped ``PushBackgroundDispatcher``."""
    try:
        with _DISPATCHER_LOCK:
            _CLIENT_DISPATCHERS[push] = dispatcher
    except TypeError:
        pass


def resolve_push_dispatcher(
    push: Any,
    dispatcher: PushBackgroundDispatcher | None = None,
) -> PushBackgroundDispatcher:
    if dispatcher is not None:
        return dispatcher
    try:
        with _DISPATCHER_LOCK:
            bound = _CLIENT_DISPATCHERS.get(push)
            if bound is not None:
                return bound
    except TypeError:
        pass
    return _DEFAULT_DISPATCHER


def build_push_schema_sql(owner_col: str = "user_email") -> str:
    """Return DDL for generic ``push_preferences`` and ``push_subscriptions`` SQLite tables."""
    col = (owner_col or "user_email").strip()
    if not _IDENT_RE.match(col):
        raise ValueError(f"Invalid SQL owner column name: {owner_col!r}")
    return f"""
CREATE TABLE IF NOT EXISTS push_preferences (
    {col} TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 1,
    slots_json TEXT NOT NULL DEFAULT '{{}}',
    skip_if_done INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS push_subscriptions (
    sub_id TEXT NOT NULL,
    {col} TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    p256dh TEXT NOT NULL,
    auth TEXT NOT NULL,
    device_label TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY ({col}, sub_id),
    UNIQUE({col}, endpoint)
);
CREATE INDEX IF NOT EXISTS idx_push_subs_owner
    ON push_subscriptions({col}, updated_at DESC);
""".strip()


class PushStoreMixin:
    """Reusable SQLite mixin for ``push_preferences`` and ``push_subscriptions`` tables."""

    push_owner_col: str = "user_email"

    if TYPE_CHECKING:

        def _connect(self) -> AbstractContextManager[Any]: ...

        def connect(self) -> AbstractContextManager[Any]: ...

        def transaction(self) -> AbstractContextManager[Any]: ...

    def _push_col(self) -> str:
        col = (getattr(self, "push_owner_col", "user_email") or "user_email").strip()
        if not _IDENT_RE.match(col):
            raise ValueError(f"Invalid push_owner_col: {col!r}")
        return col

    def _norm_push_owner(self, owner: str) -> str:
        clean = str(owner or "").strip()
        if self._push_col() == "user_email":
            clean = clean.lower()
        if not clean:
            raise ValueError("Push store owner key is required.")
        return clean

    def _push_conn(self) -> AbstractContextManager[Any]:
        connect_fn = getattr(self, "_connect", None)
        if callable(connect_fn):
            return connect_fn()
        return self.connect()

    def _push_tx(self) -> AbstractContextManager[Any]:
        tx_fn = getattr(self, "transaction", None)
        if callable(tx_fn):
            return tx_fn()
        return self._push_conn()

    def get_push_preferences(self, owner: str) -> dict[str, Any]:
        col = self._push_col()
        norm = self._norm_push_owner(owner)
        with self._push_conn() as conn:
            row = conn.execute(
                f"SELECT * FROM push_preferences WHERE {col} = ?",
                (norm,),
            ).fetchone()
        if row is None:
            return {
                col: norm,
                "enabled": True,
                "slots": {},
                "skip_if_done": True,
                "updated_at": "",
            }
        try:
            parsed_slots = json.loads(str(row["slots_json"] or "{}"))
            slots_map = dict(parsed_slots) if isinstance(parsed_slots, dict) else {}
        except ValueError:
            slots_map = {}
        return {
            col: norm,
            "enabled": bool(row["enabled"]),
            "slots": slots_map,
            "skip_if_done": bool(row["skip_if_done"]),
            "updated_at": str(row["updated_at"] or ""),
        }

    def update_push_preferences(self, owner: str, updates: Mapping[str, Any]) -> dict[str, Any]:
        col = self._push_col()
        norm = self._norm_push_owner(owner)
        with self._push_tx() as conn:
            row = conn.execute(
                f"SELECT * FROM push_preferences WHERE {col} = ?",
                (norm,),
            ).fetchone()
            cur_enabled = bool(row["enabled"]) if row is not None else True
            cur_skip = bool(row["skip_if_done"]) if row is not None else True
            cur_slots: dict[str, dict[str, Any]] = {}
            if row is not None:
                try:
                    parsed = json.loads(str(row["slots_json"] or "{}"))
                    if isinstance(parsed, dict):
                        cur_slots = {
                            str(k).strip().lower(): dict(v)
                            for k, v in parsed.items()
                            if isinstance(v, Mapping)
                        }
                except ValueError:
                    cur_slots = {}

            if "enabled" in updates and updates["enabled"] is not None:
                cur_enabled = bool(updates["enabled"])
            if "skip_if_done" in updates and updates["skip_if_done"] is not None:
                cur_skip = bool(updates["skip_if_done"])

            # Support generic slots list or dict
            raw_slots = updates.get("slots")
            if isinstance(raw_slots, Mapping):
                for raw_sid, val in raw_slots.items():
                    sid = str(raw_sid or "").strip().lower()
                    if not sid or not isinstance(val, Mapping):
                        continue
                    slot_entry = dict(cur_slots.get(sid) or {})
                    if "enabled" in val and val["enabled"] is not None:
                        slot_entry["enabled"] = bool(val["enabled"])
                    if "time" in val and val["time"] is not None:
                        slot_entry["time"] = _validate_hhmm(val["time"], field_name=f"{sid}_time")
                    cur_slots[sid] = slot_entry
            elif isinstance(raw_slots, Sequence) and not isinstance(raw_slots, (str, bytes)):
                for item in raw_slots:
                    if not isinstance(item, Mapping):
                        continue
                    sid = str(item.get("id") or "").strip().lower()
                    if not sid:
                        continue
                    slot_entry = dict(cur_slots.get(sid) or {})
                    if "enabled" in item and item["enabled"] is not None:
                        slot_entry["enabled"] = bool(item["enabled"])
                    if "time" in item and item["time"] is not None:
                        slot_entry["time"] = _validate_hhmm(item["time"], field_name=f"{sid}_time")
                    cur_slots[sid] = slot_entry

            # Support flat compatibility fields (e.g. evening_enabled, evening_time, morning_enabled, morning_time)
            for key, val in updates.items():
                if val is None or key in {"enabled", "skip_if_done", "slots"}:
                    continue
                if key.endswith("_enabled"):
                    sid = key[: -len("_enabled")].strip().lower()
                    if sid:
                        slot_entry = dict(cur_slots.get(sid) or {})
                        slot_entry["enabled"] = bool(val)
                        cur_slots[sid] = slot_entry
                elif key.endswith("_time"):
                    sid = key[: -len("_time")].strip().lower()
                    if sid:
                        slot_entry = dict(cur_slots.get(sid) or {})
                        slot_entry["time"] = _validate_hhmm(val, field_name=key)
                        cur_slots[sid] = slot_entry

            now = _utc_now_iso()
            slots_json = json.dumps(cur_slots, separators=(",", ":"), sort_keys=True)
            conn.execute(
                f"""
                INSERT INTO push_preferences ({col}, enabled, slots_json, skip_if_done, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT({col}) DO UPDATE SET
                    enabled = excluded.enabled,
                    slots_json = excluded.slots_json,
                    skip_if_done = excluded.skip_if_done,
                    updated_at = excluded.updated_at
                """,
                (norm, 1 if cur_enabled else 0, slots_json, 1 if cur_skip else 0, now),
            )
        return self.get_push_preferences(norm)

    def upsert_push_subscription(
        self,
        owner: str,
        *,
        sub_id: str,
        endpoint: str,
        p256dh: str,
        auth: str,
        device_label: str = "",
    ) -> dict[str, Any]:
        col = self._push_col()
        norm = self._norm_push_owner(owner)
        now = _utc_now_iso()
        clean_label = str(device_label or "").strip()[:80]
        with self._push_tx() as conn:
            conn.execute(
                f"""
                INSERT INTO push_subscriptions (
                    sub_id, {col}, endpoint, p256dh, auth, device_label, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT({col}, endpoint) DO UPDATE SET
                    sub_id = excluded.sub_id,
                    p256dh = excluded.p256dh,
                    auth = excluded.auth,
                    device_label = excluded.device_label,
                    updated_at = excluded.updated_at
                """,
                (sub_id, norm, endpoint, p256dh, auth, clean_label, now),
            )
            row = conn.execute(
                f"SELECT * FROM push_subscriptions WHERE {col} = ? AND endpoint = ?",
                (norm, endpoint),
            ).fetchone()
            return dict(row)

    def list_push_subscriptions(self, owner: str) -> list[dict[str, Any]]:
        col = self._push_col()
        norm = self._norm_push_owner(owner)
        with self._push_conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM push_subscriptions WHERE {col} = ? ORDER BY updated_at DESC",
                (norm,),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_push_subscription(
        self,
        owner: str,
        *,
        endpoint: str = "",
        sub_id: str = "",
    ) -> list[str]:
        col = self._push_col()
        norm = self._norm_push_owner(owner)
        with self._push_tx() as conn:
            if endpoint:
                rows = conn.execute(
                    f"SELECT sub_id FROM push_subscriptions WHERE {col} = ? AND endpoint = ?",
                    (norm, endpoint),
                ).fetchall()
                conn.execute(
                    f"DELETE FROM push_subscriptions WHERE {col} = ? AND endpoint = ?",
                    (norm, endpoint),
                )
            elif sub_id:
                rows = conn.execute(
                    f"SELECT sub_id FROM push_subscriptions WHERE {col} = ? AND sub_id = ?",
                    (norm, sub_id),
                ).fetchall()
                conn.execute(
                    f"DELETE FROM push_subscriptions WHERE {col} = ? AND sub_id = ?",
                    (norm, sub_id),
                )
            else:
                rows = conn.execute(
                    f"SELECT sub_id FROM push_subscriptions WHERE {col} = ?",
                    (norm,),
                ).fetchall()
                conn.execute(f"DELETE FROM push_subscriptions WHERE {col} = ?", (norm,))
        return [str(r["sub_id"]) for r in rows]


class _PushSubscribeRequest(BaseModel):
    endpoint: str
    p256dh: str
    auth: str
    device_label: str = ""


class _PushPreferencesRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    enabled: bool | None = None
    skip_if_done: bool | None = None
    evening_enabled: bool | None = None
    evening_time: str | None = None
    morning_enabled: bool | None = None
    morning_time: str | None = None
    slots: list[dict[str, Any]] | dict[str, Any] | None = None


class _PushTestRequest(BaseModel):
    sub_id: str = ""


def _call_sync_subscription(
    push_client: Any,
    *,
    owner_key: str,
    sub: Mapping[str, Any],
    prefs: Mapping[str, Any],
    timezone: str,
    reminders: list[dict[str, Any]],
    quiet_hours_start: str,
    quiet_hours_end: str,
) -> Any:
    fn = push_client.sync_subscription
    sig = inspect.signature(fn)
    params = sig.parameters
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    kwargs: dict[str, Any] = {
        "sub": dict(sub),
        "prefs": dict(prefs),
        "timezone": timezone,
    }
    if "user_id" in params or has_var_kw:
        kwargs["user_id"] = owner_key
    elif "user_key_seed" in params:
        kwargs["user_key_seed"] = owner_key
    if "reminders" in params or has_var_kw:
        kwargs["reminders"] = reminders
    if "quiet_hours_start" in params or has_var_kw:
        kwargs["quiet_hours_start"] = quiet_hours_start
    if "quiet_hours_end" in params or has_var_kw:
        kwargs["quiet_hours_end"] = quiet_hours_end
    return fn(**kwargs)


def _call_send_test(
    push_client: Any,
    *,
    owner_key: str,
    sub_id: str,
    title: str,
    body: str,
    url: str,
    icon: str = "",
) -> dict[str, Any]:
    fn = push_client.send_test
    sig = inspect.signature(fn)
    params = sig.parameters
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    kwargs: dict[str, Any] = {
        "sub_id": sub_id,
        "title": title,
        "body": body,
    }
    if "user_id" in params or has_var_kw:
        kwargs["user_id"] = owner_key
    elif "user_key_seed" in params:
        kwargs["user_key_seed"] = owner_key
    if "url" in params or has_var_kw:
        kwargs["url"] = url
    if icon and ("icon" in params or has_var_kw):
        kwargs["icon"] = icon
    return fn(**kwargs)


def register_push_routes(
    app: FastAPI,
    *,
    settings: Any,
    get_current_user: Callable[..., Any],
    push_client: Any,
    store: Any,
    slots: Sequence[PushReminderSlot],
    resolve_tz: Callable[..., str],
    build_rules: Callable[..., list[dict[str, Any]]] | None = None,
    on_after_sync: Callable[..., Any] | None = None,
    build_test_payload: Callable[..., Mapping[str, Any]] | None = None,
    user_key_fn: Callable[[Mapping[str, Any]], str] | None = None,
    suite_prefs_db: SuitePrefsDB | None = None,
) -> Callable[..., dict[str, Any]]:
    """Mount ``/api/push/{settings,subscribe,preferences,test}`` with quiet-hours & slot support.

    Returns a ``build_push_status(user, request)`` callable suitable for passing to
    ``register_settings_routes(..., push_status_builder=...)`` (also stored on
    ``app.state._push_status_builder``).
    """
    slot_tuple = tuple(slots)
    app_key = str(getattr(settings, "app_key", "") or "").strip().lower()
    router = APIRouter(prefix="/api/push")
    user_dep = Depends(get_current_user)

    def _owner_key(user: Mapping[str, Any]) -> str:
        if user_key_fn is not None:
            return str(user_key_fn(user))
        return str(user["email"]).strip().lower()

    def _read_suite_prefs(user: Mapping[str, Any]) -> dict[str, Any]:
        email = str(user.get("email") or "").strip().lower()
        if not email:
            return default_suite_prefs()
        db = suite_prefs_db or getattr(app.state, "suite_prefs_db", None)
        if isinstance(db, SuitePrefsDB):
            return db.get_prefs(email)
        path = resolve_settings_suite_prefs_db(settings)
        if path.is_file():
            return SuitePrefsDB(path).get_prefs(email)
        return default_suite_prefs()

    def _effective_tz(request: Request, user: Mapping[str, Any]) -> str:
        return str(_invoke_cb(resolve_tz, request, user, request=request, user=user) or "UTC")

    def _rules_for(
        user: Mapping[str, Any],
        prefs: Mapping[str, Any],
        suite_prefs: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
        if build_rules is not None:
            return list(
                _invoke_cb(
                    build_rules,
                    prefs,
                    user,
                    suite_prefs,
                    prefs=prefs,
                    user=user,
                    suite_prefs=suite_prefs,
                )
            )
        return build_reminder_rules(
            slot_tuple,
            prefs,
            app_key=app_key,
            suite_prefs=suite_prefs,
        )

    def _sync_sub_list(
        user: Mapping[str, Any],
        request: Request,
        *,
        subs: Sequence[Mapping[str, Any]],
        raw_prefs: Mapping[str, Any],
        suite_prefs: Mapping[str, Any],
        tz: str,
    ) -> int:
        if not getattr(push_client, "configured", False) or not subs:
            return 0
        owner = _owner_key(user)
        formatted_prefs, _ = format_push_preferences(
            raw_prefs, slot_tuple, suite_prefs=suite_prefs
        )
        rules = _rules_for(user, formatted_prefs, suite_prefs)
        qh_start = str(suite_prefs.get("quiet_hours_start") or "")
        qh_end = str(suite_prefs.get("quiet_hours_end") or "")
        synced_count = 0
        for sub in subs:
            _call_sync_subscription(
                push_client,
                owner_key=owner,
                sub=sub,
                prefs=formatted_prefs,
                timezone=tz,
                reminders=rules,
                quiet_hours_start=qh_start,
                quiet_hours_end=qh_end,
            )
            synced_count += 1
        if synced_count and on_after_sync is not None:
            _invoke_cb(on_after_sync, user, tz, request, user=user, tz=tz, request=request)
        return synced_count

    def _reject_if_sample(user: Mapping[str, Any]) -> None:
        from toolbox_core.sample_workspace import is_sample_user

        if is_sample_user(user):
            raise HTTPException(
                status_code=403,
                detail="Push reminders are disabled in Sample Workspace.",
            )

    def build_push_status(user: Mapping[str, Any], request: Request) -> dict[str, Any]:
        from toolbox_core.sample_workspace import is_sample_user

        if is_sample_user(user):
            return {
                "supported": True,
                "configured": False,
                "sample_disabled": True,
                "vapid_public_key": "",
                "effective_timezone": _effective_tz(request, user),
                "quiet_hours_start": "",
                "quiet_hours_end": "",
                "preferences": {},
                "slots": [],
                "subscriptions_count": 0,
                "pruned_expired": 0,
                "devices": [],
            }
        owner = _owner_key(user)
        raw_prefs = store.get_push_preferences(owner)
        subs = store.list_push_subscriptions(owner)
        pruned_expired = 0
        lister = getattr(push_client, "list_active_sub_ids", None)
        if getattr(push_client, "configured", False) and subs and callable(lister):
            active_ids = lister(user_id=owner)
            if active_ids is not None:
                for sub in subs:
                    sid = str(sub.get("sub_id") or "")
                    if sid and sid not in active_ids:
                        store.delete_push_subscription(owner, sub_id=sid)
                        pruned_expired += 1
                if pruned_expired:
                    subs = store.list_push_subscriptions(owner)
        suite_prefs = _read_suite_prefs(user)
        tz = _effective_tz(request, user)
        formatted_prefs, formatted_slots = format_push_preferences(
            raw_prefs, slot_tuple, suite_prefs=suite_prefs
        )
        configured = bool(getattr(push_client, "configured", False))
        return {
            "supported": True,
            "configured": configured,
            "vapid_public_key": str(getattr(settings, "vapid_public_key", "") or "")
            if configured
            else "",
            "effective_timezone": tz,
            "quiet_hours_start": str(suite_prefs.get("quiet_hours_start") or ""),
            "quiet_hours_end": str(suite_prefs.get("quiet_hours_end") or ""),
            "preferences": formatted_prefs,
            "slots": formatted_slots,
            "subscriptions_count": len(subs),
            "pruned_expired": pruned_expired,
            "devices": [
                {
                    "sub_id": s["sub_id"],
                    "device_label": s.get("device_label") or "Browser device",
                    "updated_at": s["updated_at"],
                }
                for s in subs
            ],
        }

    def resync_user_subscriptions(user: Mapping[str, Any], request: Request) -> int:
        from toolbox_core.sample_workspace import is_sample_user

        if is_sample_user(user) or not getattr(push_client, "configured", False):
            return 0
        owner = _owner_key(user)
        subs = store.list_push_subscriptions(owner)
        if not subs:
            return 0
        raw_prefs = store.get_push_preferences(owner)
        suite_prefs = _read_suite_prefs(user)
        tz = _effective_tz(request, user)
        return _sync_sub_list(
            user,
            request,
            subs=subs,
            raw_prefs=raw_prefs,
            suite_prefs=suite_prefs,
            tz=tz,
        )

    @router.get("/settings")
    def get_push_settings(request: Request, user: dict[str, Any] = user_dep) -> dict[str, Any]:
        return build_push_status(user, request)

    @router.post("/subscribe")
    def subscribe_push(
        request: Request,
        req: _PushSubscribeRequest,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        _reject_if_sample(user)
        endpoint = req.endpoint.strip()
        if not endpoint.startswith("https://"):
            raise HTTPException(status_code=400, detail="Push endpoint must use HTTPS.")
        owner = _owner_key(user)
        tz = _effective_tz(request, user)
        sub_id = subscription_id_for_endpoint(endpoint)
        sub = store.upsert_push_subscription(
            owner,
            sub_id=sub_id,
            endpoint=endpoint,
            p256dh=req.p256dh.strip(),
            auth=req.auth.strip(),
            device_label=req.device_label.strip(),
        )
        raw_prefs = store.get_push_preferences(owner)
        suite_prefs = _read_suite_prefs(user)
        synced = False
        if getattr(push_client, "configured", False):
            try:
                _sync_sub_list(
                    user,
                    request,
                    subs=[sub],
                    raw_prefs=raw_prefs,
                    suite_prefs=suite_prefs,
                    tz=tz,
                )
                synced = True
            except PushClientError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        return {
            "ok": True,
            "sub_id": sub_id,
            "synced": synced,
            "subscriptions_count": len(store.list_push_subscriptions(owner)),
        }

    @router.put("/preferences")
    def update_push_preferences(
        request: Request,
        req: _PushPreferencesRequest,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        _reject_if_sample(user)
        owner = _owner_key(user)
        raw_dump = req.model_dump(exclude_none=True)
        # Validate times and mirror slots <-> flat compatibility keys so both PushStoreMixin
        # and legacy column-based stores (health) accept updates seamlessly.
        normalized_updates: dict[str, Any] = dict(raw_dump)
        try:
            for k, v in list(raw_dump.items()):
                if k.endswith("_time"):
                    normalized_updates[k] = _validate_hhmm(v, field_name=k)
            raw_slots = raw_dump.get("slots")
            if isinstance(raw_slots, Mapping):
                for sid_raw, entry in raw_slots.items():
                    sid = str(sid_raw or "").strip().lower()
                    if not sid or not isinstance(entry, Mapping):
                        continue
                    if "enabled" in entry and entry["enabled"] is not None:
                        normalized_updates[f"{sid}_enabled"] = bool(entry["enabled"])
                    if "time" in entry and entry["time"] is not None:
                        t_val = _validate_hhmm(entry["time"], field_name=f"{sid}_time")
                        normalized_updates[f"{sid}_time"] = t_val
            elif isinstance(raw_slots, list):
                for item in raw_slots:
                    if not isinstance(item, Mapping):
                        continue
                    sid = str(item.get("id") or "").strip().lower()
                    if not sid:
                        continue
                    if "enabled" in item and item["enabled"] is not None:
                        normalized_updates[f"{sid}_enabled"] = bool(item["enabled"])
                    if "time" in item and item["time"] is not None:
                        t_val = _validate_hhmm(item["time"], field_name=f"{sid}_time")
                        normalized_updates[f"{sid}_time"] = t_val
            raw_prefs = store.update_push_preferences(owner, normalized_updates)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        suite_prefs = _read_suite_prefs(user)
        tz = _effective_tz(request, user)
        subs = store.list_push_subscriptions(owner)
        try:
            synced_count = _sync_sub_list(
                user,
                request,
                subs=subs,
                raw_prefs=raw_prefs,
                suite_prefs=suite_prefs,
                tz=tz,
            )
        except PushClientError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        formatted_prefs, formatted_slots = format_push_preferences(
            raw_prefs, slot_tuple, suite_prefs=suite_prefs
        )
        return {
            "ok": True,
            "preferences": formatted_prefs,
            "slots": formatted_slots,
            "synced_count": synced_count,
            "subscriptions_count": len(subs),
        }

    @router.delete("/subscribe")
    def unsubscribe_push(
        endpoint: str = Query(default=""),
        sub_id: str = Query(default=""),
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        _reject_if_sample(user)
        owner = _owner_key(user)
        removed_ids = store.delete_push_subscription(
            owner,
            endpoint=endpoint.strip(),
            sub_id=sub_id.strip(),
        )
        for sid in removed_ids:
            push_client.delete_subscription(sub_id=sid)
        return {
            "ok": True,
            "removed": len(removed_ids),
            "subscriptions_count": len(store.list_push_subscriptions(owner)),
        }

    @router.post("/test")
    def send_test_push(
        request: Request,
        req: _PushTestRequest | None = _OPTIONAL_BODY,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        _reject_if_sample(user)
        owner = _owner_key(user)
        subs = store.list_push_subscriptions(owner)
        if not subs:
            raise HTTPException(
                status_code=400,
                detail="No subscribed device yet. Enable notifications on this device first.",
            )
        target_sub_id = (req.sub_id if req is not None else "").strip()
        tz = _effective_tz(request, user)

        default_title = (
            slot_tuple[0].title
            if slot_tuple
            else f"{getattr(settings, 'app_name', 'Toolbox')} Reminder"
        )
        default_body = (
            slot_tuple[0].body
            if slot_tuple and slot_tuple[0].body
            else "Push notifications are active on this device."
        )
        default_url = slot_tuple[0].url if slot_tuple and slot_tuple[0].url else "/"
        default_icon = slot_tuple[0].icon if slot_tuple and slot_tuple[0].icon else ""

        if build_test_payload is not None:
            custom = _invoke_cb(
                build_test_payload, user, tz, request, user=user, tz=tz, request=request
            )
            if isinstance(custom, Mapping):
                title = str(custom.get("title") or default_title)
                body = str(custom.get("body") or default_body)
                url = str(custom.get("url") or default_url)
                icon = str(custom.get("icon") or default_icon)
            else:
                title, body, url, icon = default_title, default_body, default_url, default_icon
        else:
            title, body, url, icon = default_title, default_body, default_url, default_icon

        try:
            res = _call_send_test(
                push_client,
                owner_key=owner,
                sub_id=target_sub_id,
                title=title,
                body=body,
                url=url,
                icon=icon,
            )
        except PushClientError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        for item in res.get("results") or []:
            if isinstance(item, dict) and item.get("expired") and item.get("sub_id"):
                store.delete_push_subscription(owner, sub_id=str(item["sub_id"]))
        return {"ok": bool(res.get("ok")), **res}

    app.include_router(router)
    app.state._push_status_builder = build_push_status
    app.state._push_resync_user = resync_user_subscriptions
    return build_push_status


__all__ = [
    "PUSH_TIMEOUT_SECONDS",
    "PushBackgroundDispatcher",
    "PushClientError",
    "PushReminderSlot",
    "PushStoreMixin",
    "WorkerPushClient",
    "bind_push_dispatcher",
    "build_push_schema_sql",
    "build_reminder_rules",
    "format_push_preferences",
    "opaque_user_key",
    "register_push_routes",
    "resolve_push_dispatcher",
    "resolve_slot_default_time",
    "subscription_id_for_endpoint",
]
