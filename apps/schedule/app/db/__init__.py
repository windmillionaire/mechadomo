"""Cohesive SQLite database package for Schedule."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.db.advisor import AdvisorMixin
from app.db.planning import PlanningMixin
from app.db.schema import (
    DATE_RE,
    DEFAULT_TAGS,
    SCHEMA_SQL,
    STARTER_PRESETS,
    VALID_EFFORTS,
    VALID_ENERGIES,
    VALID_PLAN_STATUSES,
    VALID_PRESET_KINDS,
    VALID_SLOTS,
    VALID_TASK_STATUSES,
    VALID_TIERS,
    BaseScheduleDB,
    _clamp_int,
    _clean_anchors,
    _clean_choice,
    _clean_date,
    _clean_day_anchors,
    _clean_tags,
    _clean_weekday_mins,
    _loads_json,
    new_id,
    utc_now_iso,
)
from app.db.tasks import TasksMixin
from app.db.users import UsersPresetsMixin


class ScheduleDB(UsersPresetsMixin, TasksMixin, PlanningMixin, AdvisorMixin):
    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path)
        self._init_schema()

    def export_user_data(self, user_id: str) -> dict[str, Any]:
        return {
            "exported_at": utc_now_iso(),
            "app": "schedule",
            "profile": self.get_profile(user_id),
            "presets": self.list_presets(user_id),
            "day_settings": list(self.list_day_settings(user_id).values()),
            "tasks": self.list_tasks(user_id),
        }


__all__ = [
    "BaseScheduleDB",
    "DATE_RE",
    "DEFAULT_TAGS",
    "SCHEMA_SQL",
    "STARTER_PRESETS",
    "ScheduleDB",
    "VALID_EFFORTS",
    "VALID_ENERGIES",
    "VALID_PLAN_STATUSES",
    "VALID_PRESET_KINDS",
    "VALID_SLOTS",
    "VALID_TASK_STATUSES",
    "VALID_TIERS",
    "_clamp_int",
    "_clean_anchors",
    "_clean_choice",
    "_clean_date",
    "_clean_day_anchors",
    "_clean_tags",
    "_clean_weekday_mins",
    "_loads_json",
    "new_id",
    "utc_now_iso",
]
