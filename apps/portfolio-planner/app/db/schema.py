"""Database schema, default target buckets, and ID/symbol helpers for Portfolio Planner."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

DEFAULT_TARGET_BUCKETS: list[dict[str, Any]] = [
    {
        "slug": "us_equity",
        "name": "US Equities",
        "target_pct": 55.0,
        "is_flyer_sleeve": 0,
        "preferred_tax_bucket": "taxable",
        "proxy_tickers": ["VTI", "FSKAX", "SWTSX", "ITOT", "VOO", "FXAIX"],
        "color": "#1c6b5e",
    },
    {
        "slug": "intl_equity",
        "name": "International Equities",
        "target_pct": 20.0,
        "is_flyer_sleeve": 0,
        "preferred_tax_bucket": "taxable",
        "proxy_tickers": ["VXUS", "FTIHX", "IXUS", "SWISX", "VEA"],
        "color": "#2f7da3",
    },
    {
        "slug": "bonds",
        "name": "Bonds & Fixed Income",
        "target_pct": 15.0,
        "is_flyer_sleeve": 0,
        "preferred_tax_bucket": "tax_deferred",
        "proxy_tickers": ["BND", "FXNAX", "AGG", "VBTLX", "SWAGX"],
        "color": "#7c65a9",
    },
    {
        "slug": "cash",
        "name": "Cash & Short-Term",
        "target_pct": 5.0,
        "is_flyer_sleeve": 0,
        "preferred_tax_bucket": "any",
        "proxy_tickers": ["SGOV", "SPAXX", "VMFXX", "SWVXX", "CASH"],
        "color": "#6d7d82",
    },
    {
        "slug": "flyers",
        "name": "Flyers / Individual Stocks",
        "target_pct": 5.0,
        "is_flyer_sleeve": 1,
        "preferred_tax_bucket": "tax_free",
        "proxy_tickers": [],
        "color": "#c96a2b",
    },
]

SCHEMA_SQL = """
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

CREATE TABLE IF NOT EXISTS policy_settings (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    review_cadence TEXT NOT NULL DEFAULT 'quarterly',
    last_reviewed_at TEXT NOT NULL DEFAULT '',
    drift_abs_threshold_pct REAL NOT NULL DEFAULT 3.0,
    drift_rel_threshold_pct REAL NOT NULL DEFAULT 25.0,
    max_flyer_sleeve_pct REAL NOT NULL DEFAULT 5.0,
    max_single_stock_pct REAL NOT NULL DEFAULT 2.5,
    max_sector_pct REAL NOT NULL DEFAULT 30.0,
    default_ltcg_rate_pct REAL NOT NULL DEFAULT 15.0,
    default_stcg_rate_pct REAL NOT NULL DEFAULT 32.0,
    min_trade_usd REAL NOT NULL DEFAULT 250.0,
    legacy_handling_mode TEXT NOT NULL DEFAULT 'carve_out',
    whatif_basis TEXT NOT NULL DEFAULT 'core',
    current_age INTEGER,
    annual_spending_usd REAL,
    other_annual_income_usd REAL NOT NULL DEFAULT 0.0,
    outside_assets_json TEXT NOT NULL DEFAULT '[]',
    ips_notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS target_buckets (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    parent_id TEXT REFERENCES target_buckets(id) ON DELETE CASCADE,
    slug TEXT NOT NULL,
    name TEXT NOT NULL,
    target_pct REAL NOT NULL DEFAULT 0.0,
    is_flyer_sleeve INTEGER NOT NULL DEFAULT 0,
    preferred_tax_bucket TEXT NOT NULL DEFAULT 'any',
    proxy_tickers_json TEXT NOT NULL DEFAULT '[]',
    color TEXT NOT NULL DEFAULT '#1c6b5e',
    sort_order INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_target_buckets_user ON target_buckets(user_id, sort_order);

CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    institution TEXT NOT NULL DEFAULT '',
    account_mask TEXT NOT NULL DEFAULT '',
    account_type TEXT NOT NULL DEFAULT 'taxable_brokerage',
    tax_bucket TEXT NOT NULL DEFAULT 'taxable',
    is_auto_rebalancing INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    archived INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_accounts_user ON accounts(user_id, archived);

CREATE TABLE IF NOT EXISTS account_snapshots (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    as_of_date TEXT NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'manual',
    source_filename TEXT NOT NULL DEFAULT '',
    raw_file_path TEXT NOT NULL DEFAULT '',
    reported_total_usd REAL,
    computed_total_usd REAL NOT NULL DEFAULT 0.0,
    reconciled INTEGER NOT NULL DEFAULT 1,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_snapshots_account ON account_snapshots(user_id, account_id, as_of_date DESC, created_at DESC);

CREATE TABLE IF NOT EXISTS holdings (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    snapshot_id TEXT NOT NULL REFERENCES account_snapshots(id) ON DELETE CASCADE,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    ticker TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    shares REAL,
    price_usd REAL,
    market_value_usd REAL NOT NULL,
    cost_basis_usd REAL,
    has_short_term_lots INTEGER NOT NULL DEFAULT 0,
    is_cash INTEGER NOT NULL DEFAULT 0,
    rebalance_policy TEXT NOT NULL DEFAULT 'normal',
    daf_priority INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_holdings_snapshot ON holdings(user_id, snapshot_id);

CREATE TABLE IF NOT EXISTS security_classifications (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    symbol_key TEXT NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    asset_kind TEXT NOT NULL DEFAULT 'etf',
    splits_json TEXT NOT NULL DEFAULT '[]',
    expense_ratio_pct REAL,
    sector TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'auto',
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, symbol_key)
);

CREATE TABLE IF NOT EXISTS staged_imports (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    source_type TEXT NOT NULL,
    raw_file_path TEXT NOT NULL DEFAULT '',
    scrubbed_preview TEXT NOT NULL DEFAULT '',
    pii_redactions_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'ready',
    error_message TEXT NOT NULL DEFAULT '',
    parsed_payload_json TEXT NOT NULL DEFAULT '{}',
    delete_raw_on_commit INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_staged_imports_user ON staged_imports(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS rebalance_plans (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'full_tax_aware',
    new_cash_usd REAL NOT NULL DEFAULT 0.0,
    daf_gift_usd REAL NOT NULL DEFAULT 0.0,
    cash_withdraw_usd REAL NOT NULL DEFAULT 0.0,
    min_trade_usd REAL NOT NULL DEFAULT 250.0,
    pricing_mode TEXT NOT NULL DEFAULT 'statement',
    status TEXT NOT NULL DEFAULT 'active',
    interim_applied_at TEXT NOT NULL DEFAULT '',
    summary_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rebalance_plans_user ON rebalance_plans(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS rebalance_actions (
    id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL REFERENCES rebalance_plans(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    account_id TEXT REFERENCES accounts(id) ON DELETE SET NULL,
    account_name TEXT NOT NULL DEFAULT '',
    institution TEXT NOT NULL DEFAULT '',
    tax_bucket TEXT NOT NULL DEFAULT 'taxable',
    action TEXT NOT NULL,
    ticker TEXT NOT NULL DEFAULT '',
    target_ticker TEXT NOT NULL DEFAULT '',
    bucket_id TEXT NOT NULL DEFAULT '',
    bucket_name TEXT NOT NULL DEFAULT '',
    amount_usd REAL NOT NULL DEFAULT 0.0,
    est_shares REAL,
    est_price_usd REAL,
    rationale TEXT NOT NULL DEFAULT '',
    tax_note TEXT NOT NULL DEFAULT '',
    est_tax_usd REAL NOT NULL DEFAULT 0.0,
    wash_sale_warning INTEGER NOT NULL DEFAULT 0,
    is_completed INTEGER NOT NULL DEFAULT 0,
    executed_amount_usd REAL,
    notes TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    completed_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_rebalance_actions_plan ON rebalance_actions(plan_id, sort_order);

CREATE TABLE IF NOT EXISTS whatif_scenarios (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    ticker TEXT NOT NULL,
    funding_source TEXT NOT NULL DEFAULT 'new_cash',
    target_account_id TEXT NOT NULL DEFAULT '',
    trim_holding_id TEXT NOT NULL DEFAULT '',
    sizing_mode TEXT NOT NULL DEFAULT 'pct_portfolio',
    sizing_value REAL NOT NULL DEFAULT 1.5,
    notes TEXT NOT NULL DEFAULT '',
    last_result_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_whatif_user ON whatif_scenarios(user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS market_cache (
    symbol TEXT PRIMARY KEY,
    quote_price REAL,
    currency TEXT NOT NULL DEFAULT 'USD',
    quote_as_of TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    sector TEXT NOT NULL DEFAULT '',
    industry TEXT NOT NULL DEFAULT '',
    quote_type TEXT NOT NULL DEFAULT '',
    beta REAL,
    expense_ratio_pct REAL,
    annual_vol_pct REAL,
    max_drawdown_pct REAL,
    returns_json TEXT NOT NULL DEFAULT '[]',
    top_holdings_json TEXT NOT NULL DEFAULT '[]',
    sector_weights_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_threads (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT 'Portfolio Advisor',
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
    undo_payload_json TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}',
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

CREATE TABLE IF NOT EXISTS review_logs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    reviewed_at TEXT NOT NULL,
    decision TEXT NOT NULL DEFAULT 'Stayed the Course',
    total_value_usd REAL NOT NULL DEFAULT 0.0,
    core_value_usd REAL NOT NULL DEFAULT 0.0,
    drift_count INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_review_logs_user ON review_logs(user_id, reviewed_at DESC, created_at DESC);
"""


def utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def new_id(prefix: str = "") -> str:
    raw = uuid.uuid4().hex[:14]
    return f"{prefix}_{raw}" if prefix else raw


def normalize_symbol_key(ticker: str | None, name: str = "") -> str:
    clean_ticker = (ticker or "").strip().upper()
    if clean_ticker:
        return clean_ticker
    norm_name = " ".join((name or "UNKNOWN").strip().upper().split())[:64]
    return f"NAME:{norm_name}"
