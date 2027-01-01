"""Cohesive SQLite database package for Decisions."""

from __future__ import annotations

from pathlib import Path

from app.db.advisor import AdvisorMixin
from app.db.board import BoardMixin
from app.db.decisions import DecisionsMixin
from app.db.guided import GuidedMixin
from app.db.schema import (
    DEFAULT_MODE,
    DEFAULT_STRESS_TEST,
    MODE_STEP_COUNTS,
    SCHEMA_SQL,
    VALID_GUT_REACTIONS,
    VALID_MODES,
    VALID_OPTION_STATUSES,
    VALID_OUTCOME_RATINGS,
    VALID_PARKED_KINDS,
    VALID_REVERSIBILITY,
    VALID_STATUSES,
    VALID_WORRY_HAPPENED,
    BaseDecisionsDB,
    _clamp_int,
    _clean_str_list,
    _loads_json,
    max_step_for_mode,
    new_id,
    normalize_mode,
    parse_mode,
    utc_now_iso,
)
from app.db.users import UsersMixin
from toolbox_core.push import PushStoreMixin
from toolbox_core.shares import ShareStoreMixin


class DecisionsDB(
    UsersMixin,
    DecisionsMixin,
    GuidedMixin,
    BoardMixin,
    AdvisorMixin,
    PushStoreMixin,
    ShareStoreMixin,
):
    push_owner_col = "user_email"
    share_owner_col = "user_email"

    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path)
        self._init_schema()


__all__ = [
    "BaseDecisionsDB",
    "DEFAULT_MODE",
    "DEFAULT_STRESS_TEST",
    "DecisionsDB",
    "MODE_STEP_COUNTS",
    "SCHEMA_SQL",
    "VALID_GUT_REACTIONS",
    "VALID_MODES",
    "VALID_OPTION_STATUSES",
    "VALID_OUTCOME_RATINGS",
    "VALID_PARKED_KINDS",
    "VALID_REVERSIBILITY",
    "VALID_STATUSES",
    "VALID_WORRY_HAPPENED",
    "_clamp_int",
    "_clean_str_list",
    "_loads_json",
    "max_step_for_mode",
    "new_id",
    "normalize_mode",
    "parse_mode",
    "utc_now_iso",
]
