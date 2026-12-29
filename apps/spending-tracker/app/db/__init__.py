"""Spending Tracker SQLite database package (cohesive domain mixins)."""

from __future__ import annotations

from app.db.accounts_rules import AccountsRulesMixin
from app.db.advisor import AdvisorMixin
from app.db.schema import (
    DEFAULT_CATEGORIES,
    SAMPLE_LIFE_NOTES,
    SCHEMA_SQL,
    BaseDatabase,
    new_id,
    slugify,
    utc_now,
)
from app.db.transactions import TransactionsMixin
from app.db.triage_ai import TriageAiMixin
from app.db.users import UsersMixin


class Database(
    AdvisorMixin,
    TriageAiMixin,
    TransactionsMixin,
    AccountsRulesMixin,
    UsersMixin,
    BaseDatabase,
):
    """Unified Spending Tracker SQLite database facade."""


__all__ = [
    "DEFAULT_CATEGORIES",
    "SAMPLE_LIFE_NOTES",
    "SCHEMA_SQL",
    "Database",
    "new_id",
    "slugify",
    "utc_now",
]
