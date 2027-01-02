"""Web Push reminder slots for Memory backed by toolbox_core.push."""

from __future__ import annotations

import logging
from typing import Any

from toolbox_core.push import PushReminderSlot, WorkerPushClient
from toolbox_core.tz import today_in_tz
from toolbox_core.ui import push_icon_asset_path

from app.db import MemoryDB

logger = logging.getLogger("memory.push_reminders")

MEMORY_PUSH_SLOTS: tuple[PushReminderSlot, ...] = (
    PushReminderSlot(
        id="daily_review",
        label="Daily review",
        description="Remind you when flashcards are due across your decks",
        default_enabled=True,
        default_time="@suite.morning",
        title="Memory",
        body="You have flashcards due for review.",
        url="/#tab=review",
        tag="memory-daily-review",
        icon=push_icon_asset_path("memory", "daily_review"),
        supports_skip_if_done=True,
    ),
)


def sync_memory_push_done(
    db: MemoryDB,
    push_client: WorkerPushClient,
    *,
    user: dict[str, Any],
    tz_name: str,
) -> None:
    """Tell the Push Worker to skip today's reminder once all due reviews are cleared."""
    if not getattr(push_client, "configured", False):
        return
    try:
        queue = db.get_due_queue(user["id"], limit=1, tz_name=tz_name)
        if int(queue.get("due_total") or 0) == 0:
            date_iso = today_in_tz(tz_name).isoformat()
            push_client.mark_done_safe(
                user_key_seed=user["email"],
                slot="daily_review",
                local_date=date_iso,
            )
    except Exception as exc:
        logger.debug("Memory push mark_done skipped: %s", exc)
