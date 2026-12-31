"""Schema DDL, domain constants, normalization helpers, and SQLite base for Giving Planner."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from toolbox_core.sqlite import SQLiteDatabase

DEFAULT_CAUSE_BUCKETS: tuple[dict[str, Any], ...] = (
    {
        "slug": "global_health",
        "name": "Global Health & Poverty",
        "target_pct": 50.0,
        "color": "#4a6318",
        "description": "High-leverage, evidence-backed global health, direct cash, and poverty interventions.",
        "sort_order": 1,
    },
    {
        "slug": "local_community",
        "name": "Local Community & Aid",
        "target_pct": 20.0,
        "color": "#11645c",
        "description": "Regional food banks, housing, clinics, and direct neighborhood support.",
        "sort_order": 2,
    },
    {
        "slug": "climate_env",
        "name": "Climate & Environment",
        "target_pct": 10.0,
        "color": "#1e663b",
        "description": "Clean energy policy, conservation, and decarbonization research.",
        "sort_order": 3,
    },
    {
        "slug": "knowledge_civic",
        "name": "Knowledge, Science & Civic",
        "target_pct": 10.0,
        "color": "#1e4e79",
        "description": "Open digital archives, independent journalism, science, and civic infrastructure.",
        "sort_order": 4,
    },
    {
        "slug": "animal_welfare",
        "name": "Animal Welfare",
        "target_pct": 5.0,
        "color": "#a84624",
        "description": "Evidence-based farm animal welfare and habitat protection.",
        "sort_order": 5,
    },
    {
        "slug": "discretionary",
        "name": "Experimental & Other",
        "target_pct": 5.0,
        "color": "#7d2e5c",
        "description": "Exploratory grants, matching opportunities, and emerging causes.",
        "sort_order": 6,
    },
)

VALID_ORG_STATUSES = frozenset({"active", "candidate", "paused", "sunset"})
VALID_VERDICTS = frozenset({"core", "keep", "watch", "trim", "sunset", "unreviewed"})
VALID_CHANNELS = frozenset({"daf", "direct", "employer_match"})
VALID_GRANT_STATUSES = frozenset({"paid", "approved", "pending", "cancelled"})
VALID_ASSET_KINDS = frozenset({"stock", "etf_fund", "cash", "other"})

_SAMPLE_SETTINGS: dict[str, Any] = {
    "daf_provider": "Schwab Charitable / DAFgiving360",
    "annual_giving_target_usd": 36000.0,
    "target_pct_of_portfolio": 1.5,
    "review_cadence_months": 12,
    "marginal_fed_state_rate_pct": 37.0,
    "ltcg_rate_pct": 23.8,
    "thesis_notes": (
        "- Target 50% evidence-backed global health/poverty, 20% local direct aid, "
        "10% climate policy, 10% open knowledge/civic, 10% experimental/animal welfare.\n"
        "- Fund DAF monthly via low-basis appreciated shares (held >1 yr) to avoid LTCG.\n"
        "- Re-audit every active recipient at least once every 12 months; challenge orgs "
        "holding >36 months of unspent reserves or lacking outcome evidence."
    ),
    "is_sample_data": True,
}

_SAMPLE_TABLES: tuple[str, ...] = (
    "grants",
    "contributions",
    "daf_checkpoints",
    "grant_slates",
    "org_audits",
    "organizations",
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL DEFAULT '',
    picture TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'member',
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_settings (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    daf_provider TEXT NOT NULL DEFAULT 'Schwab Charitable / DAFgiving360',
    annual_giving_target_usd REAL NOT NULL DEFAULT 0,
    target_pct_of_portfolio REAL NOT NULL DEFAULT 0,
    review_cadence_months INTEGER NOT NULL DEFAULT 12,
    marginal_fed_state_rate_pct REAL NOT NULL DEFAULT 37.0,
    ltcg_rate_pct REAL NOT NULL DEFAULT 23.8,
    thesis_notes TEXT NOT NULL DEFAULT '',
    is_sample_data INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sample_settings (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    original_json TEXT NOT NULL,
    seeded_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cause_buckets (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    slug TEXT NOT NULL,
    name TEXT NOT NULL,
    target_pct REAL NOT NULL DEFAULT 0,
    color TEXT NOT NULL DEFAULT '#4a6318',
    description TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 100,
    created_at TEXT NOT NULL,
    UNIQUE(user_id, slug)
);

CREATE TABLE IF NOT EXISTS organizations (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    canonical_key TEXT NOT NULL,
    ein TEXT NOT NULL DEFAULT '',
    cause_bucket_id TEXT REFERENCES cause_buckets(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'active',
    verdict TEXT NOT NULL DEFAULT 'unreviewed',
    city TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT '',
    ntee_code TEXT NOT NULL DEFAULT '',
    website TEXT NOT NULL DEFAULT '',
    summary_notes TEXT NOT NULL DEFAULT '',
    last_reviewed_at TEXT NOT NULL DEFAULT '',
    propublica_synced_at TEXT NOT NULL DEFAULT '',
    propublica_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, canonical_key)
);
CREATE INDEX IF NOT EXISTS idx_orgs_user_ein ON organizations(user_id, ein);

CREATE TABLE IF NOT EXISTS org_990_filings (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    tax_year INTEGER NOT NULL,
    tax_prd TEXT NOT NULL DEFAULT '',
    form_type TEXT NOT NULL DEFAULT '990',
    total_revenue_usd REAL,
    total_expenses_usd REAL,
    program_expenses_usd REAL,
    admin_expenses_usd REAL,
    fundraising_expenses_usd REAL,
    officer_comp_usd REAL,
    total_assets_end_usd REAL,
    total_liabilities_end_usd REAL,
    net_assets_end_usd REAL,
    months_reserves REAL,
    pdf_url TEXT NOT NULL DEFAULT '',
    raw_json TEXT NOT NULL DEFAULT '{}',
    synced_at TEXT NOT NULL,
    UNIQUE(org_id, tax_year, tax_prd)
);
CREATE INDEX IF NOT EXISTS idx_990_org_year ON org_990_filings(org_id, tax_year DESC);

CREATE TABLE IF NOT EXISTS org_audits (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    reviewed_at TEXT NOT NULL,
    verdict TEXT NOT NULL DEFAULT 'keep',
    score_evidence INTEGER,
    score_cost_effectiveness INTEGER,
    score_room_for_funding INTEGER,
    score_transparency INTEGER,
    score_alignment INTEGER,
    external_ratings_json TEXT NOT NULL DEFAULT '{}',
    rationale_md TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT 'user',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audits_org ON org_audits(org_id, reviewed_at DESC);

CREATE TABLE IF NOT EXISTS org_documents (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    mime_type TEXT NOT NULL DEFAULT 'application/pdf',
    extracted_text TEXT NOT NULL DEFAULT '',
    doc_kind TEXT NOT NULL DEFAULT 'impact_report',
    uploaded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS import_batches (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    detected_format TEXT NOT NULL,
    rows_total INTEGER NOT NULL DEFAULT 0,
    rows_inserted INTEGER NOT NULL DEFAULT 0,
    rows_duplicate INTEGER NOT NULL DEFAULT 0,
    rows_skipped INTEGER NOT NULL DEFAULT 0,
    summary_json TEXT NOT NULL DEFAULT '{}',
    imported_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS grants (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    import_batch_id TEXT REFERENCES import_batches(id) ON DELETE SET NULL,
    grant_date TEXT NOT NULL,
    paid_date TEXT NOT NULL DEFAULT '',
    amount_usd REAL NOT NULL,
    channel TEXT NOT NULL DEFAULT 'daf',
    status TEXT NOT NULL DEFAULT 'approved',
    designation TEXT NOT NULL DEFAULT '',
    is_recurring INTEGER NOT NULL DEFAULT 0,
    cwa_received INTEGER NOT NULL DEFAULT 0,
    external_ref TEXT NOT NULL DEFAULT '',
    fingerprint TEXT NOT NULL DEFAULT '',
    memo TEXT NOT NULL DEFAULT '',
    raw_org_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_grants_user_date ON grants(user_id, grant_date DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_grants_user_fp
    ON grants(user_id, fingerprint) WHERE fingerprint != '';

CREATE TABLE IF NOT EXISTS contributions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    import_batch_id TEXT REFERENCES import_batches(id) ON DELETE SET NULL,
    contrib_date TEXT NOT NULL,
    raw_date TEXT NOT NULL DEFAULT '',
    date_estimated INTEGER NOT NULL DEFAULT 0,
    asset_kind TEXT NOT NULL DEFAULT 'stock',
    asset_source TEXT NOT NULL DEFAULT '',
    symbol TEXT NOT NULL DEFAULT '',
    asset_description TEXT NOT NULL DEFAULT '',
    shares REAL,
    fmv_usd REAL NOT NULL,
    cost_basis_usd REAL,
    status TEXT NOT NULL DEFAULT 'complete',
    external_ref TEXT NOT NULL DEFAULT '',
    fingerprint TEXT NOT NULL DEFAULT '',
    memo TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_contrib_user_date ON contributions(user_id, contrib_date DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_contrib_user_fp
    ON contributions(user_id, fingerprint) WHERE fingerprint != '';

CREATE TABLE IF NOT EXISTS daf_checkpoints (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    as_of_date TEXT NOT NULL,
    balance_usd REAL NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual',
    holdings_json TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ckpt_user_date ON daf_checkpoints(user_id, as_of_date DESC);

CREATE TABLE IF NOT EXISTS grant_slates (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    target_budget_usd REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'draft',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS grant_slate_items (
    id TEXT PRIMARY KEY,
    slate_id TEXT NOT NULL REFERENCES grant_slates(id) ON DELETE CASCADE,
    org_id TEXT NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    amount_usd REAL NOT NULL,
    designation TEXT NOT NULL DEFAULT '',
    rationale TEXT NOT NULL DEFAULT '',
    submitted_grant_id TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS advisor_threads (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    conversation_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS advisor_messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES advisor_threads(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    effort TEXT NOT NULL DEFAULT '',
    tool_steps_json TEXT NOT NULL DEFAULT '[]',
    proposals_json TEXT NOT NULL DEFAULT '[]',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS usage_ledger (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    month_key TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    auth_mode TEXT NOT NULL DEFAULT 'api_key',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_user_month ON usage_ledger(user_id, month_key);
"""


def utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def current_month_prefix() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def normalize_ein(raw: str | int | None) -> str:
    digits = re.sub(r"\D+", "", str(raw or ""))
    if len(digits) == 9:
        return digits
    if 7 <= len(digits) <= 8:
        return digits.zfill(9)
    return ""


def format_ein(ein: str | None) -> str:
    d = normalize_ein(ein)
    if len(d) == 9:
        return f"{d[:2]}-{d[2:]}"
    return ""


def normalize_org_key(name: str) -> str:
    s = re.sub(
        r"\b(inc|incorporated|corp|corporation|llc|ltd|co|company|the)\b",
        " ",
        str(name or ""),
        flags=re.IGNORECASE,
    )
    s = re.sub(r"[^A-Z0-9]+", " ", s.upper()).strip()
    return (s or "UNKNOWN")[:80]


def slugify_cause(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", str(name or "").strip().lower()).strip("_")
    return (s or "cause")[:40]


class GivingDatabaseBase(SQLiteDatabase):
    """Base SQLite wrapper exposing the ``_conn`` alias used across Giving mixins."""

    _conn = SQLiteDatabase._connect
