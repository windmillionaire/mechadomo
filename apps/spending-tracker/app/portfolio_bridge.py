from __future__ import annotations

from typing import Any

from app.config import Settings
from toolbox_core.bridges import fetch_internal_bridge


def fetch_portfolio_context(settings: Settings, email: str) -> dict[str, Any]:
    """Read-only localhost fetch of the user's Portfolio Planner summary. Degrades gracefully."""
    url = (settings.portfolio_bridge_url or "").strip()
    token = (settings.portfolio_bridge_token or "").strip()
    if not url or not token:
        return {
            "configured": False,
            "connected": False,
            "found": False,
            "reason": "Portfolio Planner bridge is not configured.",
        }

    data = fetch_internal_bridge(
        url,
        token,
        params={"email": email.strip().lower()},
        timeout=3.0,
    )
    if data is None:
        return {
            "configured": True,
            "connected": False,
            "found": False,
            "reason": "Portfolio Planner is currently unreachable.",
        }
    if not data.get("found"):
        return {
            "configured": True,
            "connected": True,
            "found": False,
            "reason": "No matching user data found in Portfolio Planner yet.",
        }
    return {
        "configured": True,
        "connected": True,
        "found": True,
        **data,
    }
