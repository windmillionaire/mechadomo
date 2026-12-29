"""Cohesive SQLite database package for Travel Planner."""

from __future__ import annotations

from app.db.boards import BoardsMixin
from app.db.schedule import ScheduleMixin
from app.db.schema import (
    DEFAULT_PRICING_PER_1M,
    MODEL_PRICING_PER_1M,
    SCHEMA,
    STAGES,
    current_month_prefix,
    estimate_turn_cost_usd,
    utc_now,
)
from app.db.trips import TripsMixin
from app.db.turns import TurnsMixin


class Database(TripsMixin, BoardsMixin, ScheduleMixin, TurnsMixin):
    """Travel Planner SQLite persistence composed from domain mixins."""


__all__ = [
    "DEFAULT_PRICING_PER_1M",
    "MODEL_PRICING_PER_1M",
    "SCHEMA",
    "STAGES",
    "Database",
    "current_month_prefix",
    "estimate_turn_cost_usd",
    "utc_now",
]
