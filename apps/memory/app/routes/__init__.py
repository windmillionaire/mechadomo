"""Route package for Memory."""

from __future__ import annotations

from app.routes.advisor import register_memory_advisor_routes
from app.routes.decks_cards import router as decks_cards_router
from app.routes.internal import router as internal_router
from app.routes.review import router as review_router
from app.routes.system import router as system_router

ALL_ROUTERS = (
    decks_cards_router,
    review_router,
    internal_router,
    system_router,
)

__all__ = [
    "ALL_ROUTERS",
    "register_memory_advisor_routes",
]
