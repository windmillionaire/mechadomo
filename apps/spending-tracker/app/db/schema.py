from __future__ import annotations

import sqlite3
import threading
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

SAMPLE_LIFE_NOTES = (
    "- Hobby LLC project runs ~$50k/yr via Chase Business Checking (mostly cloud/API + contractors).\n"
    "- Quarterly federal estimated taxes are tracked separately from baseline living spend.\n"
    "- Sample demo workspace: clear sample data whenever ready to upload real Chase/Schwab CSVs."
)

DEFAULT_CATEGORIES: list[dict[str, str]] = [
    # Personal (~12 broad buckets)
    {"slug": "housing", "name": "Housing & Utilities", "entity_scope": "personal", "color": "#2563eb"},
    {"slug": "groceries", "name": "Groceries", "entity_scope": "personal", "color": "#16a34a"},
    {"slug": "dining", "name": "Dining & Drinks", "entity_scope": "personal", "color": "#ea580c"},
    {"slug": "travel", "name": "Travel", "entity_scope": "personal", "color": "#0891b2"},
    {"slug": "shopping", "name": "Shopping", "entity_scope": "personal", "color": "#9333ea"},
    {"slug": "health", "name": "Health & Wellness", "entity_scope": "personal", "color": "#dc2626"},
    {"slug": "transport", "name": "Auto & Transport", "entity_scope": "personal", "color": "#4f46e5"},
    {"slug": "entertainment", "name": "Subscriptions & Entertainment", "entity_scope": "personal", "color": "#db2777"},
    {"slug": "home", "name": "Home & Maintenance", "entity_scope": "personal", "color": "#d97706"},
    {"slug": "insurance", "name": "Insurance", "entity_scope": "personal", "color": "#0d9488"},
    {"slug": "giving", "name": "Giving & Charity", "entity_scope": "personal", "color": "#65a30d"},
    {"slug": "misc", "name": "Misc & Cash", "entity_scope": "personal", "color": "#64748b"},
    # LLC (~6 simple buckets)
    {"slug": "llc_software", "name": "Software & Services", "entity_scope": "llc", "color": "#0284c7"},
    {"slug": "llc_equipment", "name": "Equipment & Supplies", "entity_scope": "llc", "color": "#7c3aed"},
    {"slug": "llc_contractors", "name": "Contractors & Freelancers", "entity_scope": "llc", "color": "#c2410c"},
    {"slug": "llc_fees", "name": "Fees & Admin", "entity_scope": "llc", "color": "#475569"},
    {"slug": "llc_travel", "name": "LLC Travel & Meals", "entity_scope": "llc", "color": "#0f766e"},
    {"slug": "llc_other", "name": "LLC Other", "entity_scope": "llc", "color": "#9a3412"},
]

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    picture TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'member',
    created_at TEXT NOT NULL,
    last_login_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_settings (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    opaque_threshold_usd REAL NOT NULL DEFAULT 250.0,
    llc_label TEXT NOT NULL DEFAULT 'LLC',
    life_notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    institution TEXT NOT NULL DEFAULT 'Chase',
    account_mask TEXT NOT NULL DEFAULT '',
    account_type TEXT NOT NULL DEFAULT 'checking',
    entity_scope TEXT NOT NULL DEFAULT 'personal',
    notes TEXT NOT NULL DEFAULT '',
    archived INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_accounts_user ON accounts(user_id, archived);

CREATE TABLE IF NOT EXISTS categories (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    slug TEXT NOT NULL,
    name TEXT NOT NULL,
    entity_scope TEXT NOT NULL DEFAULT 'personal',
    color TEXT NOT NULL DEFAULT '#64748b',
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, slug)
);
CREATE INDEX IF NOT EXISTS idx_categories_user ON categories(user_id, entity_scope, sort_order);

CREATE TABLE IF NOT EXISTS merchant_rules (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    pattern TEXT NOT NULL,
    match_type TEXT NOT NULL DEFAULT 'contains',
    account_scope TEXT NOT NULL DEFAULT 'any',
    clean_merchant TEXT NOT NULL DEFAULT '',
    category_id TEXT REFERENCES categories(id) ON DELETE SET NULL,
    flow_kind TEXT NOT NULL DEFAULT '',
    entity_scope TEXT NOT NULL DEFAULT '',
    is_one_off INTEGER,
    priority INTEGER NOT NULL DEFAULT 100,
    source TEXT NOT NULL DEFAULT 'user',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rules_user ON merchant_rules(user_id, priority DESC);

CREATE TABLE IF NOT EXISTS imports (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    detected_format TEXT NOT NULL DEFAULT '',
    rows_total INTEGER NOT NULL DEFAULT 0,
    rows_inserted INTEGER NOT NULL DEFAULT 0,
    rows_duplicate INTEGER NOT NULL DEFAULT 0,
    rows_skipped INTEGER NOT NULL DEFAULT 0,
    date_min TEXT NOT NULL DEFAULT '',
    date_max TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_imports_user ON imports(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS transactions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    import_id TEXT REFERENCES imports(id) ON DELETE SET NULL,
    tx_fingerprint TEXT NOT NULL,
    tx_date TEXT NOT NULL,
    posted_date TEXT NOT NULL DEFAULT '',
    raw_description TEXT NOT NULL,
    merchant_name TEXT NOT NULL DEFAULT '',
    merchant_key TEXT NOT NULL DEFAULT '',
    amount_usd REAL NOT NULL,
    flow_kind TEXT NOT NULL DEFAULT 'expense',
    transfer_subtype TEXT NOT NULL DEFAULT '',
    entity_scope TEXT NOT NULL DEFAULT 'personal',
    category_id TEXT REFERENCES categories(id) ON DELETE SET NULL,
    source_category TEXT NOT NULL DEFAULT '',
    source_type TEXT NOT NULL DEFAULT '',
    check_number TEXT NOT NULL DEFAULT '',
    is_one_off INTEGER NOT NULL DEFAULT 0,
    is_opaque INTEGER NOT NULL DEFAULT 0,
    triage_reviewed INTEGER NOT NULL DEFAULT 0,
    manual_lock INTEGER NOT NULL DEFAULT 0,
    categorized_by TEXT NOT NULL DEFAULT 'uncategorized',
    memo TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, tx_fingerprint)
);
CREATE INDEX IF NOT EXISTS idx_tx_user_date ON transactions(user_id, tx_date DESC);
CREATE INDEX IF NOT EXISTS idx_tx_user_account ON transactions(user_id, account_id, tx_date DESC);
CREATE INDEX IF NOT EXISTS idx_tx_user_merchant ON transactions(user_id, merchant_key);

CREATE TABLE IF NOT EXISTS chat_threads (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT 'Finance Advisor',
    agy_conversation_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_threads_user ON chat_threads(user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS chat_messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES chat_threads(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    steps_json TEXT NOT NULL DEFAULT '[]',
    context_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_messages_thread ON chat_messages(thread_id, created_at ASC);

CREATE TABLE IF NOT EXISTS chat_proposals (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES chat_threads(id) ON DELETE CASCADE,
    message_id TEXT NOT NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    proposal_type TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    applied_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_chat_proposals_user ON chat_proposals(user_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS usage_logs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    email TEXT NOT NULL,
    user_role TEXT NOT NULL,
    auth_mode TEXT NOT NULL DEFAULT 'subscription',
    workflow TEXT NOT NULL DEFAULT 'chat',
    model TEXT NOT NULL DEFAULT '',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    duration_seconds REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_logs_month ON usage_logs(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS ai_suggestions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    merchant_key TEXT NOT NULL,
    entity_scope TEXT NOT NULL DEFAULT 'personal',
    sample_description TEXT NOT NULL DEFAULT '',
    tx_count INTEGER NOT NULL DEFAULT 0,
    total_usd REAL NOT NULL DEFAULT 0.0,
    clean_name TEXT NOT NULL DEFAULT '',
    flow_kind TEXT NOT NULL DEFAULT 'expense',
    category_slug TEXT NOT NULL DEFAULT '',
    category_name TEXT NOT NULL DEFAULT '',
    rule_pattern TEXT NOT NULL DEFAULT '',
    save_rule INTEGER NOT NULL DEFAULT 1,
    confidence TEXT NOT NULL DEFAULT 'medium',
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, merchant_key, entity_scope)
);
CREATE INDEX IF NOT EXISTS idx_ai_suggestions_user ON ai_suggestions(user_id, total_usd DESC);

CREATE TABLE IF NOT EXISTS duplicate_reviews (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    pair_key TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'double_charge',
    tx_a_id TEXT NOT NULL,
    tx_b_id TEXT NOT NULL,
    content_hash TEXT NOT NULL DEFAULT '',
    verdict TEXT NOT NULL DEFAULT 'not_duplicate',
    confidence TEXT NOT NULL DEFAULT 'low',
    reason TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    reviewed_at TEXT NOT NULL,
    PRIMARY KEY (user_id, pair_key)
);
CREATE INDEX IF NOT EXISTS idx_duplicate_reviews_tx ON duplicate_reviews(user_id, tx_a_id, tx_b_id);
"""


def utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def new_id(prefix: str = "") -> str:
    raw = uuid.uuid4().hex[:14]
    return f"{prefix}_{raw}" if prefix else raw


def slugify(text: str) -> str:
    clean = "".join(ch if ch.isalnum() else "_" for ch in (text or "").strip().lower())
    while "__" in clean:
        clean = clean.replace("__", "_")
    return clean.strip("_")[:48] or "category"


class BaseDatabase:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_db()

    @contextmanager
    def _conn(self) -> Generator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(self.db_path, timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(SCHEMA_SQL)
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(user_settings)").fetchall()}
            if "llc_label" not in cols:
                conn.execute("ALTER TABLE user_settings ADD COLUMN llc_label TEXT NOT NULL DEFAULT 'LLC'")
            for table in ("accounts", "imports"):
                if not any(r["name"] == "is_sample" for r in conn.execute(f"PRAGMA table_info({table})")):
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN is_sample INTEGER NOT NULL DEFAULT 0")
                    if table == "imports":
                        conn.executemany(
                            """UPDATE imports SET is_sample = 1 WHERE filename = ? AND account_id IN (
                                SELECT id FROM accounts WHERE notes = '[sample]' AND name = ? AND account_mask = ?
                            )""",
                            [
                                ("sample_chase_personal_checking.csv", "Chase Personal Checking", "****4120"),
                                ("sample_chase_credit_card.csv", "Chase Sapphire Reserve", "****8891"),
                                ("sample_chase_llc_checking.csv", "Hobby LLC Business Checking", "****7734"),
                                ("sample_schwab_checking.csv", "Schwab Investor Checking", "****3055"),
                            ],
                        )
                        conn.execute(
                            "UPDATE accounts SET is_sample = 1 WHERE id IN "
                            "(SELECT account_id FROM imports WHERE is_sample = 1)"
                        )
            pcols = {r["name"] for r in conn.execute("PRAGMA table_info(chat_proposals)").fetchall()}
            if "undo_payload_json" not in pcols:
                conn.execute("ALTER TABLE chat_proposals ADD COLUMN undo_payload_json TEXT NOT NULL DEFAULT ''")
            if "meta_json" not in pcols:
                conn.execute("ALTER TABLE chat_proposals ADD COLUMN meta_json TEXT NOT NULL DEFAULT '{}'")
            ucols = {r["name"] for r in conn.execute("PRAGMA table_info(usage_logs)").fetchall()}
            if "cost_usd" not in ucols:
                conn.execute("ALTER TABLE usage_logs ADD COLUMN cost_usd REAL NOT NULL DEFAULT 0.0")

    @staticmethod
    def _prune_duplicate_reviews_in_tx(
        conn: sqlite3.Connection,
        user_id: str,
        tx_ids: list[str],
    ) -> int:
        clean = [str(x).strip() for x in tx_ids if str(x).strip()]
        if not clean:
            return 0
        removed = 0
        # Chunk to stay comfortably below SQLite's bind parameter limit
        for idx in range(0, len(clean), 400):
            chunk = clean[idx : idx + 400]
            placeholders = ",".join("?" for _ in chunk)
            cur = conn.execute(
                f"DELETE FROM duplicate_reviews WHERE user_id = ? AND (tx_a_id IN ({placeholders}) OR tx_b_id IN ({placeholders}))",
                [user_id, *chunk, *chunk],
            )
            removed += cur.rowcount
        return removed
