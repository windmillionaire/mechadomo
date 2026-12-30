"""Domain-grouped FastAPI APIRouter builders for Spending Tracker."""

from __future__ import annotations

from fastapi import FastAPI

from app.routes.advisor import build_advisor_router, register_spending_advisor_routes
from app.routes.categorize import build_categorize_router
from app.routes.deps import AppDeps
from app.routes.imports import build_imports_router
from app.routes.ledger import build_ledger_router
from app.routes.overview import build_overview_router
from app.routes.transactions import build_transactions_router


def register_spending_routers(app: FastAPI, deps: AppDeps) -> None:
    """Register all Spending Tracker domain routers on ``app``."""
    app.include_router(build_overview_router(deps))
    app.include_router(build_ledger_router(deps))
    app.include_router(build_imports_router(deps))
    app.include_router(build_transactions_router(deps))
    app.include_router(build_categorize_router(deps))
    app.include_router(build_advisor_router(deps))
    register_spending_advisor_routes(app, deps)


__all__ = [
    "AppDeps",
    "build_advisor_router",
    "build_categorize_router",
    "build_imports_router",
    "build_ledger_router",
    "build_overview_router",
    "build_transactions_router",
    "register_spending_advisor_routes",
    "register_spending_routers",
]
