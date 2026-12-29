"""Domain-grouped FastAPI routers for Language Lab."""

from __future__ import annotations

from app.routes.cards_review import router as cards_review_router
from app.routes.deps import LANGUAGE_SW_EXTRA_JS
from app.routes.export_admin import router as export_admin_router
from app.routes.profiles import router as profiles_router
from app.routes.speaking import router as speaking_router
from app.routes.tutor import router as tutor_router
from app.routes.videos import router as videos_router

ALL_ROUTERS = (
    profiles_router,
    cards_review_router,
    speaking_router,
    videos_router,
    tutor_router,
    export_admin_router,
)

__all__ = ["ALL_ROUTERS", "LANGUAGE_SW_EXTRA_JS"]
