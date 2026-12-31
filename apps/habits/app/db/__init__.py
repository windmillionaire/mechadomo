"""SQLite persistence layer for Habits (re-exports FocusDB and all schema helpers)."""

from __future__ import annotations

from app.db.advisor import AdvisorUsageMixin
from app.db.base import FocusDBBase
from app.db.experiments import ExperimentsMixin
from app.db.logs import LogsPulsesMixin
from app.db.metrics import MetricsMixin
from app.db.reminders import RemindersMixin
from app.db.schema import (
    DEFAULT_FACETS,
    DEFAULT_USER_TAGS,
    FACET_SLOTS,
    MED_TYPE_LABELS,
    SCHEMA_SQL,
    VALID_CADENCES,
    VALID_CHECKIN_STATUS,
    VALID_EFFORT,
    VALID_EXP_KINDS,
    VALID_EXP_STATUS,
    VALID_GOALS,
    VALID_HELPED,
    VALID_HELPFUL_RATINGS,
    VALID_LIFTS,
    VALID_MED_CHANGE_TYPES,
    VALID_MED_EVENTS,
    VALID_MED_SLOTS,
    VALID_MED_STATUS,
    VALID_MED_TYPES,
    VALID_REMINDER_TARGET_TYPES,
    VALID_SCALES,
    VALID_SESSION_EXPOSURES,
    VALID_TAG_CATEGORIES,
    default_facet_config,
    new_id,
    slugify_tag,
    utc_now_iso,
)
from app.db.tags_meds import TagsMedsMixin
from app.db.users import UsersProfileMixin
from toolbox_core.push import PushStoreMixin


class FocusDB(
    UsersProfileMixin,
    MetricsMixin,
    LogsPulsesMixin,
    TagsMedsMixin,
    ExperimentsMixin,
    RemindersMixin,
    AdvisorUsageMixin,
    PushStoreMixin,
    FocusDBBase,
):
    """Cohesive SQLite datastore for Habits."""

    push_owner_col = "user_email"


__all__ = [
    "DEFAULT_FACETS",
    "DEFAULT_USER_TAGS",
    "FACET_SLOTS",
    "MED_TYPE_LABELS",
    "SCHEMA_SQL",
    "VALID_CADENCES",
    "VALID_CHECKIN_STATUS",
    "VALID_EFFORT",
    "VALID_EXP_KINDS",
    "VALID_EXP_STATUS",
    "VALID_GOALS",
    "VALID_HELPED",
    "VALID_HELPFUL_RATINGS",
    "VALID_LIFTS",
    "VALID_MED_CHANGE_TYPES",
    "VALID_MED_EVENTS",
    "VALID_MED_SLOTS",
    "VALID_MED_STATUS",
    "VALID_MED_TYPES",
    "VALID_REMINDER_TARGET_TYPES",
    "VALID_SCALES",
    "VALID_SESSION_EXPOSURES",
    "VALID_TAG_CATEGORIES",
    "FocusDB",
    "default_facet_config",
    "new_id",
    "slugify_tag",
    "utc_now_iso",
]
