"""Read-only localhost bridge integration for Tax Checkup via toolbox_core.BridgeHub."""

from __future__ import annotations

from typing import Any

from app.config import Settings
from toolbox_core.bridges import BridgeHub, BridgeSpec

TAX_BRIDGE_SPECS: tuple[BridgeSpec, ...] = (
    BridgeSpec(
        from_app="portfolio",
        url_env="PORTFOLIO_BRIDGE_URL",
        token_env="PORTFOLIO_BRIDGE_TOKEN",
        name="Portfolio Planner",
    ),
    BridgeSpec(
        from_app="giving",
        url_env="GIVING_BRIDGE_URL",
        token_env="GIVING_BRIDGE_TOKEN",
        name="Giving Planner",
    ),
    BridgeSpec(
        from_app="spending",
        url_env="SPENDING_BRIDGE_URL",
        token_env="SPENDING_BRIDGE_TOKEN",
        name="Spending Tracker",
    ),
)


def create_bridge_hub(settings: Settings) -> BridgeHub:
    """Create a BridgeHub wired to Tax Checkup's resolved Settings (no ambient env leaks)."""
    return BridgeHub(
        "tax",
        settings=settings,
        env={},
        bridge_specs=TAX_BRIDGE_SPECS,
        timeout=2.5,
    )


def fetch_all_bridges(settings: Settings, email: str, tax_year: int) -> dict[str, dict[str, Any]]:
    """Concurrently fetch read-only sibling Portfolio, Giving, and Spending summaries."""
    hub = create_bridge_hub(settings)
    return hub.fetch_all(
        email=email,
        params_by_app={
            "giving": {"tax_year": int(tax_year)},
            "spending": {"tax_year": int(tax_year)},
        },
    )
