"""Domain-grouped FastAPI routers for Radar."""

from __future__ import annotations

from app.routes.advisor import register_radar_advisor_routes
from app.routes.dashboard import router as dashboard_router
from app.routes.discover import register_radar_extract_route
from app.routes.discover import router as discover_router
from app.routes.events import router as events_router
from app.routes.places import router as places_router
from app.routes.sw import RADAR_SW_EXTRA_JS
from app.routes.sw import router as sw_router

ALL_ROUTERS = [
    sw_router,
    dashboard_router,
    places_router,
    events_router,
    discover_router,
]

__all__ = [
    "ALL_ROUTERS",
    "RADAR_SW_EXTRA_JS",
    "register_radar_advisor_routes",
    "register_radar_extract_route",
]
