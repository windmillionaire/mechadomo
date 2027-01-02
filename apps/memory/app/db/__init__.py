"""Combined SQLite database class for Memory."""

from __future__ import annotations

from toolbox_core.advisor_store import AdvisorStoreMixin
from toolbox_core.push import PushStoreMixin

from app.db.decks_cards import DecksCardsMixin
from app.db.schema import ADVISOR_STORE_CONFIG, MEMORY_LEECH_THRESHOLD, MemoryDatabaseBase


class MemoryDB(DecksCardsMixin, AdvisorStoreMixin, PushStoreMixin, MemoryDatabaseBase):
    """Unified SQLite database for Memory decks, cards, FSRS reviews, advisor, and push."""

    ADVISOR_STORE_CONFIG = ADVISOR_STORE_CONFIG
    advisor_store_config = ADVISOR_STORE_CONFIG


__all__ = [
    "ADVISOR_STORE_CONFIG",
    "MEMORY_LEECH_THRESHOLD",
    "MemoryDB",
]
