from __future__ import annotations

import hashlib
import hmac
import logging
from typing import Any

import requests

from app.config import Settings

logger = logging.getLogger("health_tracker.push")

PUSH_TIMEOUT_SECONDS = 6.0


class PushClientError(Exception):
    """Raised when syncing or triggering Web Push via the Cloudflare Worker fails."""

    def __init__(self, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


def subscription_id_for_endpoint(endpoint: str) -> str:
    digest = hashlib.sha256((endpoint or "").strip().encode("utf-8")).hexdigest()[:28]
    return f"sub_{digest}"


def opaque_user_key(user_id: str, secret_key: str) -> str:
    """Derive a stable, non-PII opaque key for Cloudflare KV without storing emails or raw DB IDs."""
    mac = hmac.new(
        (secret_key or "toolbox-push").encode("utf-8"),
        f"health:{user_id}".encode(),
        hashlib.sha256,
    ).hexdigest()[:24]
    return f"u_{mac}"


def build_health_reminder_rules(prefs: dict[str, Any]) -> list[dict[str, Any]]:
    """Build multi-app Worker reminder rule descriptors from a user's Health push preferences."""
    skip_if_done = bool(prefs.get("skip_if_done", True))
    rules: list[dict[str, Any]] = []
    if prefs.get("evening_enabled", True):
        rules.append(
            {
                "id": "evening",
                "enabled": True,
                "time": str(prefs.get("evening_time") or "20:30"),
                "title": "Evening Health Check-In",
                "body": "Tap for today's rundown, rate your energy (1–5), and catch anything you missed.",
                "url": "/#tab=today&checkin=1",
                "tag": "health-evening-checkin",
                "skip_if_done": skip_if_done,
                "done_slot": "evening",
            }
        )
    if prefs.get("morning_enabled", False):
        rules.append(
            {
                "id": "morning",
                "enabled": True,
                "time": str(prefs.get("morning_time") or "08:30"),
                "title": "Morning Health Reminder",
                "body": "Quick check-in for morning BP, weigh-in, or morning medications.",
                "url": "/#tab=today",
                "tag": "health-morning-checkin",
                "skip_if_done": skip_if_done,
                "done_slot": "morning",
            }
        )
    return rules


class WorkerPushClient:
    """Client for the shared Cloudflare Worker Web Push hub (/_toolbox/push/*)."""

    def __init__(self, settings: Settings, *, app_key: str = "health") -> None:
        self.settings = settings
        self.app_key = app_key

    @property
    def configured(self) -> bool:
        return self.settings.push_configured

    @property
    def base_url(self) -> str:
        return self.settings.effective_push_worker_url

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.settings.push_api_token}",
            "Content-Type": "application/json",
            "User-Agent": "toolbox-push-client/1.0",
        }

    def _require_configured(self) -> None:
        if not self.configured:
            raise PushClientError(
                "Web Push is not configured on this server (set PUSH_API_TOKEN and VAPID_PUBLIC_KEY in .env).",
                status_code=503,
            )

    def sync_subscription(
        self,
        *,
        user_id: str,
        sub: dict[str, Any],
        prefs: dict[str, Any],
        timezone: str,
    ) -> dict[str, Any]:
        self._require_configured()
        sub_id = str(sub.get("sub_id") or subscription_id_for_endpoint(sub["endpoint"]))
        url = f"{self.base_url}/_toolbox/push/subscriptions/{sub_id}"
        payload = {
            "app_key": self.app_key,
            "user_key": opaque_user_key(user_id, self.settings.app_secret_key),
            "origin": self.settings.health_origin,
            "endpoint": sub["endpoint"],
            "p256dh": sub["p256dh"],
            "auth": sub["auth"],
            "device_label": str(sub.get("device_label") or ""),
            "timezone": timezone or "UTC",
            "enabled": bool(prefs.get("enabled", True)),
            "reminders": build_health_reminder_rules(prefs),
        }
        try:
            resp = requests.put(url, headers=self._headers(), json=payload, timeout=PUSH_TIMEOUT_SECONDS)
        except requests.RequestException as exc:
            logger.warning("Push subscription sync failed: %s", exc)
            raise PushClientError("Could not reach Cloudflare Worker push service.", status_code=502) from exc
        if not resp.ok:
            detail = _extract_error(resp)
            raise PushClientError(detail or f"Worker push sync failed (HTTP {resp.status_code}).", status_code=502)
        return resp.json()

    def delete_subscription(self, *, sub_id: str) -> None:
        if not self.configured or not sub_id:
            return
        url = f"{self.base_url}/_toolbox/push/subscriptions/{sub_id}"
        try:
            requests.delete(
                url,
                headers=self._headers(),
                params={"app_key": self.app_key},
                timeout=PUSH_TIMEOUT_SECONDS,
            )
        except requests.RequestException as exc:
            logger.warning("Push subscription delete failed: %s", exc)

    def list_active_sub_ids(self, *, user_id: str) -> set[str] | None:
        """Return live subscription IDs stored in Worker KV for this user, or None if unreachable."""
        if not self.configured:
            return None
        url = f"{self.base_url}/_toolbox/push/subscriptions"
        params = {
            "app_key": self.app_key,
            "user_key": opaque_user_key(user_id, self.settings.app_secret_key),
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

    def mark_done_safe(self, *, user_id: str, slot: str, local_date: str) -> bool:
        """Fire-and-forget safe ping so the Worker skips today's reminder if already done."""
        if not self.configured:
            return False
        url = f"{self.base_url}/_toolbox/push/mark-done"
        payload = {
            "app_key": self.app_key,
            "user_key": opaque_user_key(user_id, self.settings.app_secret_key),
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
        user_id: str,
        slot: str,
        local_date: str,
        body: str,
        title: str = "",
    ) -> bool:
        """Fire-and-forget safe sync of today's rundown text so scheduled pushes include it even while asleep."""
        if not self.configured or not body.strip():
            return False
        url = f"{self.base_url}/_toolbox/push/daily-summary"
        payload: dict[str, Any] = {
            "app_key": self.app_key,
            "user_key": opaque_user_key(user_id, self.settings.app_secret_key),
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
        user_id: str,
        sub_id: str = "",
        title: str | None = None,
        body: str | None = None,
    ) -> dict[str, Any]:
        self._require_configured()
        url = f"{self.base_url}/_toolbox/push/test"
        payload: dict[str, Any] = {
            "app_key": self.app_key,
            "user_key": opaque_user_key(user_id, self.settings.app_secret_key),
            "title": (title or "Evening Health Check-In").strip()[:120],
            "body": (body or "Tap anytime for today's rundown & energy check-in.").strip()[:260],
            "url": "/#tab=today&checkin=1",
        }
        if sub_id:
            payload["sub_id"] = sub_id
        try:
            resp = requests.post(url, headers=self._headers(), json=payload, timeout=10.0)
        except requests.RequestException as exc:
            logger.warning("Push test send failed: %s", exc)
            raise PushClientError("Could not reach Cloudflare Worker push service.", status_code=502) from exc
        if not resp.ok:
            detail = _extract_error(resp)
            raise PushClientError(
                detail or f"Test notification failed (HTTP {resp.status_code}).",
                status_code=resp.status_code if resp.status_code in {400, 404, 503} else 502,
            )
        return resp.json()


def _extract_error(resp: requests.Response) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict) and data.get("error"):
            return str(data["error"])
    except ValueError:
        pass
    return resp.text.strip()[:200]
