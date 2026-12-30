"""Cohesive SQLite WAL persistence package for Radar."""

from __future__ import annotations

from toolbox_core.push import PushStoreMixin
from toolbox_core.shares import ShareStoreMixin

from app.db.advisor import AdvisorMixin
from app.db.analytics import AnalyticsMixin
from app.db.schema import (
    EVENT_CATEGORIES,
    EVENT_STATUSES,
    MODEL_PRICING_PER_1M,
    PLACE_CATEGORIES,
    PLACE_STATUSES,
    SCHEMA_SQL,
    VALID_BUSINESS_STATUSES,
    VALID_PRICE_LEVELS,
    VALID_RATINGS,
    _json_loads,
    _parse_date_safe,
    clean_business_status,
    clean_category,
    clean_coord,
    clean_hhmm_time,
    clean_iso_date,
    clean_price_level,
    clean_rating,
    clean_tags,
    estimate_cost_usd,
    haversine_miles,
    new_id,
    normalize_key,
    sanitize_http_url,
    today_iso_utc,
    utc_now,
)


class RadarDB(AnalyticsMixin, AdvisorMixin, PushStoreMixin, ShareStoreMixin):
    """SQLite WAL database backing Radar."""

    push_owner_col = "user_email"


__all__ = [
    "EVENT_CATEGORIES",
    "EVENT_STATUSES",
    "MODEL_PRICING_PER_1M",
    "PLACE_CATEGORIES",
    "PLACE_STATUSES",
    "RadarDB",
    "SCHEMA_SQL",
    "VALID_BUSINESS_STATUSES",
    "VALID_PRICE_LEVELS",
    "VALID_RATINGS",
    "_json_loads",
    "_parse_date_safe",
    "clean_business_status",
    "clean_category",
    "clean_coord",
    "clean_hhmm_time",
    "clean_iso_date",
    "clean_price_level",
    "clean_rating",
    "clean_tags",
    "estimate_cost_usd",
    "haversine_miles",
    "new_id",
    "normalize_key",
    "sanitize_http_url",
    "today_iso_utc",
    "utc_now",
]
