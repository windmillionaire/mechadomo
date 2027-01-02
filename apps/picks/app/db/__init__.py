"""Cohesive SQLite WAL persistence package for Picks."""

from __future__ import annotations

from toolbox_core.shares import ShareStoreMixin

from app.db.advisor import AdvisorMixin
from app.db.library import LibraryMixin
from app.db.schema import (
    DEFAULT_GENRES,
    MODEL_PRICING_PER_1M,
    SCHEMA_SQL,
    STACK_CAPS,
    VALID_LIBRARY_SORTS,
    VALID_MEDIA,
    VALID_RATINGS,
    VALID_STATUSES,
    BasePicksDB,
    StackCapError,
    _clean_genres,
    _clean_rating,
    _clean_year,
    _json_loads,
    _row_to_item,
    _row_to_step,
    estimate_cost_usd,
    new_id,
    normalize_key,
    parse_length_refiner_limit,
    parse_length_value,
    sanitize_http_url,
    utc_now,
)
from app.db.taste_trails import TasteTrailsMixin
from app.db.usage_sync import UsageSyncMixin


class PicksDB(UsageSyncMixin, AdvisorMixin, TasteTrailsMixin, ShareStoreMixin):
    """SQLite WAL database backing Picks."""


__all__ = [
    "AdvisorMixin",
    "BasePicksDB",
    "DEFAULT_GENRES",
    "LibraryMixin",
    "MODEL_PRICING_PER_1M",
    "PicksDB",
    "SCHEMA_SQL",
    "STACK_CAPS",
    "StackCapError",
    "TasteTrailsMixin",
    "UsageSyncMixin",
    "VALID_LIBRARY_SORTS",
    "VALID_MEDIA",
    "VALID_RATINGS",
    "VALID_STATUSES",
    "_clean_genres",
    "_clean_rating",
    "_clean_year",
    "_json_loads",
    "_row_to_item",
    "_row_to_step",
    "estimate_cost_usd",
    "new_id",
    "normalize_key",
    "parse_length_refiner_limit",
    "parse_length_value",
    "sanitize_http_url",
    "utc_now",
]
