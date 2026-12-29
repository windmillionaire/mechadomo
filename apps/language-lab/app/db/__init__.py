"""Cohesive SQLite persistence package for Language Lab."""

from __future__ import annotations

from typing import Any

from app.db.base import DatabaseBase
from app.db.cards import CardsMixin
from app.db.schema import (
    MODEL_PRICING_USD_PER_M,
    SCHEMA_SQL,
    _json_loads,
    _new_id,
    current_month_prefix,
    estimate_cost_usd,
    utc_now,
)
from app.db.speaking import SpeakingMixin
from app.db.tutor_usage import TutorUsageMixin
from app.db.users_profiles import UsersProfilesMixin
from app.db.videos import VideosMixin
from app.fsrs import utc_now_dt


class Database(
    UsersProfilesMixin,
    CardsMixin,
    VideosMixin,
    SpeakingMixin,
    TutorUsageMixin,
    DatabaseBase,
):
    """Cohesive SQLite WAL datastore for Language Lab."""

    def export_user_data(self, user_id: str, profile_id: str) -> dict[str, Any]:
        profile = self.get_profile(user_id, profile_id)
        return {
            "exported_at": utc_now(),
            "app": "language-lab",
            "profile": profile,
            "cards": self.list_cards(user_id, profile_id, include_suspended=True),
            "videos": self.list_videos(user_id, profile_id, status="all"),
            "speak_drills": self.list_speak_drills(user_id, profile_id),
            "speaking_attempts": self.list_speaking_attempts(user_id, profile_id, limit=100),
            "trouble_spots": self.list_trouble_spots(user_id, profile_id),
        }


__all__ = [
    "MODEL_PRICING_USD_PER_M",
    "SCHEMA_SQL",
    "Database",
    "_json_loads",
    "_new_id",
    "current_month_prefix",
    "estimate_cost_usd",
    "utc_now",
    "utc_now_dt",
]
