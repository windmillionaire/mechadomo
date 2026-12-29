"""Domain FastAPI routers for Travel Planner."""

from __future__ import annotations

from app.routes.admin import router as admin_router
from app.routes.artifacts import router as artifacts_router
from app.routes.decisions import router as decisions_router
from app.routes.pages import register_travel_shell_routes
from app.routes.schedule import router as schedule_router
from app.routes.trips import router as trips_router
from app.routes.turns import router as turns_router
from app.routes.uploads import router as uploads_router

__all__ = [
    "admin_router",
    "artifacts_router",
    "decisions_router",
    "register_travel_shell_routes",
    "schedule_router",
    "trips_router",
    "turns_router",
    "uploads_router",
]
