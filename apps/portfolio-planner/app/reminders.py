from __future__ import annotations

from datetime import date, timedelta
from typing import Any

CADENCE_META: dict[str, dict[str, Any]] = {
    "quarterly": {"label": "Quarterly", "days": 90},
    "semi_annual": {"label": "Semi-Annual", "days": 182},
    "annual": {"label": "Annual", "days": 365},
}


def compute_review_status(
    policy: dict[str, Any],
    accounts: list[dict[str, Any]],
    *,
    today: date | None = None,
) -> dict[str, Any]:
    cadence_key = str(policy.get("review_cadence") or "quarterly")
    meta = CADENCE_META.get(cadence_key, CADENCE_META["quarterly"])
    last_raw = str(policy.get("last_reviewed_at") or "").strip()

    ref_today = today or date.today()
    last_date: date | None = None
    if last_raw:
        try:
            last_date = date.fromisoformat(last_raw[:10])
        except ValueError:
            last_date = None

    if last_date is None:
        # Suggest next review on the upcoming quarter/period start or 7 days out
        next_due = ref_today
        status = "never_reviewed"
        days_until = 0
        message = f"No review logged yet. Mark reviewed to start your {meta['label'].lower()} cadence."
    else:
        next_due = last_date + timedelta(days=meta["days"])
        days_until = (next_due - ref_today).days
        if days_until < 0:
            status = "overdue"
            message = f"Portfolio review is {abs(days_until)} day(s) overdue (last reviewed {last_date.isoformat()})."
        elif days_until <= 14:
            status = "due_soon"
            message = f"Next {meta['label'].lower()} review is due in {days_until} day(s) ({next_due.isoformat()})."
        else:
            status = "on_track"
            message = f"On track — last reviewed {last_date.isoformat()}, next {meta['label'].lower()} review due {next_due.isoformat()}."

    stale_accounts = [
        {"id": a["id"], "name": a["name"], "as_of_date": a["as_of_date"], "days_old": a["days_old"]}
        for a in accounts
        if a.get("is_stale")
    ]

    return {
        "cadence": cadence_key,
        "cadence_label": meta["label"],
        "last_reviewed_at": last_date.isoformat() if last_date else "",
        "next_review_due": next_due.isoformat(),
        "days_until_due": days_until,
        "status": status,
        "message": message,
        "stale_accounts": stale_accounts,
    }
