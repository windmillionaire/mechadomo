"""Domain-grouped FastAPI APIRouter exports for Picks."""

from __future__ import annotations

from app.routes.advisor import register_picks_advisor_routes, threads_router
from app.routes.explore import router as explore_router
from app.routes.library import router as library_router
from app.routes.sync_usage import router as sync_usage_router

ALL_ROUTERS = (
    library_router,
    explore_router,
    sync_usage_router,
)

__all__ = [
    "ALL_ROUTERS",
    "explore_router",
    "library_router",
    "register_picks_advisor_routes",
    "sync_usage_router",
    "threads_router",
]
