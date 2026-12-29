"""Portfolio Planner SQLite persistence package."""

from __future__ import annotations

from app.db.accounts_holdings import AccountsHoldingsMixin
from app.db.base import BasePortfolioDB
from app.db.imports_rebalance import ImportsRebalanceMixin
from app.db.market_chat import MarketChatMixin
from app.db.schema import (
    DEFAULT_TARGET_BUCKETS,
    SCHEMA_SQL,
    new_id,
    normalize_symbol_key,
    utc_now,
)
from app.db.users_policy import UsersPolicyMixin


class Database(
    UsersPolicyMixin,
    AccountsHoldingsMixin,
    ImportsRebalanceMixin,
    MarketChatMixin,
    BasePortfolioDB,
):
    """Unified SQLite persistence facade for Portfolio Planner."""


__all__ = [
    "DEFAULT_TARGET_BUCKETS",
    "SCHEMA_SQL",
    "Database",
    "new_id",
    "normalize_symbol_key",
    "utc_now",
]
