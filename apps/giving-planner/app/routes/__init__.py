"""Domain-grouped FastAPI routers for Giving Planner."""

from __future__ import annotations

from app.routes.advisor import register_giving_advisor_routes
from app.routes.auth import router as auth_router
from app.routes.imports import router as imports_router
from app.routes.ledger import router as ledger_router
from app.routes.orgs import router as orgs_router
from app.routes.overview import router as overview_router

ALL_ROUTERS = (
    auth_router,
    overview_router,
    orgs_router,
    imports_router,
    ledger_router,
)

__all__ = [
    "ALL_ROUTERS",
    "auth_router",
    "imports_router",
    "ledger_router",
    "orgs_router",
    "overview_router",
    "register_giving_advisor_routes",
]
