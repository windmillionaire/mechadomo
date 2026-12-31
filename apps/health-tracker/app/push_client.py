"""Health Tracker Web Push client and reminder slots backed by ``toolbox_core.push``."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.config import Settings
from toolbox_core.push import (
    PUSH_TIMEOUT_SECONDS,
    PushClientError,
    PushReminderSlot,
    build_reminder_rules,
    subscription_id_for_endpoint,
)
from toolbox_core.push import (
    WorkerPushClient as _CoreWorkerPushClient,
)
from toolbox_core.push import (
    opaque_user_key as _core_opaque_user_key,
)

HEALTH_PUSH_SLOTS: tuple[PushReminderSlot, ...] = (
    PushReminderSlot(
        id="evening",
        label="Evening Check-In",
        description="Today's rundown and energy rating (1–5)",
        default_enabled=True,
        default_time="@suite.evening",
        title="Evening Health Check-In",
        body="Tap for today's rundown, rate your energy (1–5), and catch anything you missed.",
        url="/#tab=today&checkin=1",
        tag="health-evening-checkin",
        icon="/_toolbox/ui/push-icons/health-evening.png",
        supports_skip_if_done=True,
    ),
    PushReminderSlot(
        id="morning",
        label="Morning Reminder",
        description="Morning BP, weight, or medications",
        default_enabled=False,
        default_time="@suite.morning",
        title="Morning Health Reminder",
        body="Quick check-in for morning BP, weigh-in, or morning medications.",
        url="/#tab=today",
        tag="health-morning-checkin",
        icon="/_toolbox/ui/push-icons/health-morning.png",
        supports_skip_if_done=True,
    ),
)


def opaque_user_key(user_id: str, secret_key: str) -> str:
    """Derive a stable, non-PII opaque key matching Health's existing Cloudflare KV HMAC format."""
    return _core_opaque_user_key(user_id, secret_key, app_key="health")


def build_health_reminder_rules(
    prefs: Mapping[str, Any],
    *,
    suite_prefs: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Build multi-app Worker reminder rule descriptors from a user's Health push preferences."""
    return build_reminder_rules(
        HEALTH_PUSH_SLOTS,
        prefs,
        app_key="health",
        suite_prefs=suite_prefs,
    )


class WorkerPushClient(_CoreWorkerPushClient):
    """Health-scoped Cloudflare Worker Web Push client preserving ``health:<user_id>`` KV keys."""

    def __init__(
        self,
        settings: Settings,
        *,
        app_key: str = "health",
        user_key_prefix: str | None = "health",
    ) -> None:
        super().__init__(
            settings,
            app_key=app_key,
            user_key_prefix=user_key_prefix or "health",
            slots=HEALTH_PUSH_SLOTS,
        )


__all__ = [
    "HEALTH_PUSH_SLOTS",
    "PUSH_TIMEOUT_SECONDS",
    "PushClientError",
    "WorkerPushClient",
    "build_health_reminder_rules",
    "opaque_user_key",
    "subscription_id_for_endpoint",
]
