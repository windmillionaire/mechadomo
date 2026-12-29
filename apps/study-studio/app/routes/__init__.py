"""Domain-grouped FastAPI routers and registration helpers for Study Studio."""

from __future__ import annotations

from app.routes.practice_tests import router as practice_tests_router
from app.routes.shell import register_study_shell_routes
from app.routes.topics import infer_topic_title, register_topic_extract_route
from app.routes.topics import router as topics_router
from app.routes.turns import router as turns_router
from app.routes.uploads import router as uploads_router
from app.routes.usage import router as usage_router

__all__ = [
    "infer_topic_title",
    "practice_tests_router",
    "register_study_shell_routes",
    "register_topic_extract_route",
    "topics_router",
    "turns_router",
    "uploads_router",
    "usage_router",
]
