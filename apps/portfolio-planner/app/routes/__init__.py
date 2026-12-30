"""Domain FastAPI routers for Portfolio Planner."""

from __future__ import annotations

from app.routes.accounts import router as accounts_router
from app.routes.advisor import register_portfolio_advisor_routes
from app.routes.advisor import router as advisor_router
from app.routes.imports import router as imports_router
from app.routes.portfolio import router as portfolio_router
from app.routes.rebalance_whatif import router as rebalance_whatif_router
from app.routes.system import router as system_router

__all__ = [
    "accounts_router",
    "advisor_router",
    "imports_router",
    "portfolio_router",
    "rebalance_whatif_router",
    "register_portfolio_advisor_routes",
    "system_router",
]
