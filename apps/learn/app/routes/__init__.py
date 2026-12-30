"""FastAPI APIRouter collection for Learn."""

from __future__ import annotations

from fastapi import APIRouter

from app.routes.advisor import register_learn_advisor_routes
from app.routes.atlas import router as atlas_router
from app.routes.auth import router as auth_router
from app.routes.cards import router as cards_router
from app.routes.domains import router as domains_router
from app.routes.lessons import router as lessons_router
from app.routes.shares import router as shares_router

ALL_ROUTERS: tuple[APIRouter, ...] = (
    auth_router,
    domains_router,
    lessons_router,
    shares_router,
    cards_router,
    atlas_router,
)

__all__ = ["ALL_ROUTERS", "register_learn_advisor_routes"]
