"""Domain FastAPI routers for Schedule."""

from __future__ import annotations

from app.routes.advisor import register_schedule_advisor_routes
from app.routes.advisor import router as advisor_router
from app.routes.board_tasks import router as board_tasks_router
from app.routes.planning import router as planning_router
from app.routes.profile import router as profile_router

ALL_ROUTERS = (
    profile_router,
    board_tasks_router,
    planning_router,
    advisor_router,
)

__all__ = [
    "ALL_ROUTERS",
    "advisor_router",
    "board_tasks_router",
    "planning_router",
    "profile_router",
    "register_schedule_advisor_routes",
]
