"""Cohesive SQLite WAL database package for Learn."""

from __future__ import annotations

from typing import Any

from app.db.advisor import AdvisorMixin
from app.db.atlas import AtlasShelfMixin
from app.db.schema import (
    MODEL_PRICING_PER_1M,
    SCHEMA_SQL,
    BaseDatabase,
    _loads_json,
    estimate_cost_usd,
    new_id,
    utc_now_iso,
)
from app.db.shares import SharesMixin
from app.db.users import UsersMixin


class Database(UsersMixin, SharesMixin, AdvisorMixin, AtlasShelfMixin):
    def export_user_data(self, user_id: str) -> dict[str, Any]:
        lessons = [
            self.get_lesson_bundle(user_id, item["id"])
            for item in self.list_lessons(user_id, limit=1000)
        ]
        return {
            "exported_at": utc_now_iso(),
            "app": "learn",
            "preferences": self.get_preferences(user_id),
            "lessons": [b for b in lessons if b is not None],
            "cards": self.list_cards(user_id, include_suspended=True),
            "shelf": self.list_shelf_items(user_id),
            "recommendations": self.list_recent_recommendation_batches(user_id, limit=100),
        }


__all__ = [
    "BaseDatabase",
    "Database",
    "MODEL_PRICING_PER_1M",
    "SCHEMA_SQL",
    "_loads_json",
    "estimate_cost_usd",
    "new_id",
    "utc_now_iso",
]
