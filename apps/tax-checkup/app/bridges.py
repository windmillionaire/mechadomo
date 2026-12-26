from __future__ import annotations

from typing import Any

from app.config import Settings
from toolbox_core.bridges import fetch_internal_bridge


def _fetch_bridge(
    *,
    name: str,
    url: str,
    token: str,
    email: str,
    tax_year: int | None = None,
) -> dict[str, Any]:
    clean_url = (url or "").strip()
    clean_tok = (token or "").strip()
    if not clean_url or not clean_tok:
        return {
            "name": name,
            "configured": False,
            "connected": False,
            "found": False,
            "reason": f"{name} bridge is not configured.",
        }

    params: dict[str, Any] = {"email": email.strip().lower()}
    if tax_year is not None:
        params["tax_year"] = int(tax_year)

    data = fetch_internal_bridge(
        clean_url,
        clean_tok,
        params=params,
        timeout=2.5,
    )
    if data is None:
        return {
            "name": name,
            "configured": True,
            "connected": False,
            "found": False,
            "reason": f"{name} is currently unreachable.",
        }
    if not data.get("found"):
        return {
            "name": name,
            "configured": True,
            "connected": True,
            "found": False,
            "reason": f"No matching user data found in {name} yet.",
        }
    return {"name": name, "configured": True, "connected": True, "found": True, **data}


def fetch_all_bridges(settings: Settings, email: str, tax_year: int) -> dict[str, dict[str, Any]]:
    """Read-only localhost fetch of sibling Portfolio, Giving, and Spending summaries."""
    return {
        "portfolio": _fetch_bridge(
            name="Portfolio Planner",
            url=settings.portfolio_bridge_url,
            token=settings.portfolio_bridge_token,
            email=email,
            tax_year=None,
        ),
        "giving": _fetch_bridge(
            name="Giving Planner",
            url=settings.giving_bridge_url,
            token=settings.giving_bridge_token,
            email=email,
            tax_year=tax_year,
        ),
        "spending": _fetch_bridge(
            name="Spending Tracker",
            url=settings.spending_bridge_url,
            token=settings.spending_bridge_token,
            email=email,
            tax_year=tax_year,
        ),
    }
