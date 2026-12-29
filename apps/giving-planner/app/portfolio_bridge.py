from __future__ import annotations

from typing import Any

from app.config import Settings
from toolbox_core.bridges import BridgeHub, BridgeSpec


def build_bridge_hub(settings: Settings) -> BridgeHub:
    """Create the catalog/settings-backed BridgeHub for Giving Planner."""
    return BridgeHub(
        "giving",
        settings=settings,
        bridge_specs=(
            BridgeSpec(
                from_app="portfolio",
                url_env="PORTFOLIO_BRIDGE_URL",
                token_env="PORTFOLIO_BRIDGE_TOKEN",
                name="Portfolio Planner",
            ),
        ),
        timeout=3.0,
    )


def fetch_portfolio_context(settings: Settings, email: str) -> dict[str, Any]:
    """Read-only localhost fetch of the user's Portfolio Planner summary. Degrades gracefully."""
    hub = build_bridge_hub(settings)
    return hub.fetch_one("portfolio", email=email, timeout=3.0)
