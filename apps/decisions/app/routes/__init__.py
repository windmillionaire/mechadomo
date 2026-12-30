"""Domain-grouped FastAPI routers for Decisions."""

from __future__ import annotations

from app.routes.advisor import register_decisions_advisor_routes
from app.routes.auth import router as auth_router
from app.routes.board import router as board_router
from app.routes.calibration import router as calibration_router
from app.routes.decisions import router as decisions_router
from app.routes.guided import router as guided_router

ALL_ROUTERS = (
    auth_router,
    decisions_router,
    board_router,
    guided_router,
    calibration_router,
)

__all__ = [
    "ALL_ROUTERS",
    "auth_router",
    "board_router",
    "calibration_router",
    "decisions_router",
    "guided_router",
    "register_decisions_advisor_routes",
]
