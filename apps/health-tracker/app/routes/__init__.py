"""Domain-grouped FastAPI routers for Health Tracker."""

from __future__ import annotations

from app.routes.advisor import register_health_advisor_routes
from app.routes.advisor import router as advisor_router
from app.routes.entries import router as entries_router
from app.routes.interventions import router as interventions_router
from app.routes.labs import router as labs_router
from app.routes.meds import router as meds_router
from app.routes.omni import router as omni_router
from app.routes.profile import router as profile_router
from app.routes.push import register_health_push_routes
from app.routes.trackers import router as trackers_router
from app.routes.vitals import router as vitals_router

ALL_ROUTERS = (
    profile_router,
    omni_router,
    entries_router,
    vitals_router,
    meds_router,
    labs_router,
    interventions_router,
    trackers_router,
    advisor_router,
)

__all__ = [
    "ALL_ROUTERS",
    "advisor_router",
    "entries_router",
    "interventions_router",
    "labs_router",
    "meds_router",
    "omni_router",
    "profile_router",
    "register_health_advisor_routes",
    "register_health_push_routes",
    "trackers_router",
    "vitals_router",
]
