"""Shared demo portfolio seeder and Sample Workspace provider for Portfolio Planner."""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING, Any

from app.db.schema import utc_now
from toolbox_core.sample_workspace import SampleScenario, SampleWorkspaceProvider

if TYPE_CHECKING:
    from fastapi import Request

    from app.config import Settings
    from app.db import Database


PORTFOLIO_SAMPLE_SCENARIOS: tuple[SampleScenario, ...] = (
    SampleScenario(
        key="rich",
        label="Multi-account portfolio",
        description="Taxable brokerage, Roth IRA, and 401(k) with two snapshots, allocation drift, and a pending AI Advisor proposal",
        default_role="member",
    ),
    SampleScenario(
        key="near_cap",
        label="Near budget cap",
        description="Multi-account portfolio plus synthetic monthly AI usage near the member budget cap",
        default_role="member",
    ),
    SampleScenario(
        key="empty",
        label="Empty state",
        description="Blank workspace for reviewing brokerage CSV import and target allocation setup",
        default_role="member",
    ),
)


def seed_demo_portfolio(db: Database, user_id: str) -> dict[str, Any]:
    """Populate 3 sample accounts (taxable, Roth IRA, 401k) with 2 historical snapshots."""
    acc_tax = db.create_account(
        user_id,
        name="Fidelity Individual Brokerage",
        institution="Fidelity",
        account_mask="****4821",
        account_type="taxable_brokerage",
        tax_bucket="taxable",
        is_sample=True,
    )
    acc_roth = db.create_account(
        user_id,
        name="Fidelity Roth IRA",
        institution="Fidelity",
        account_mask="****9034",
        account_type="roth_ira",
        tax_bucket="tax_free",
        is_sample=True,
    )
    acc_401k = db.create_account(
        user_id,
        name="Employer 401(k)",
        institution="Vanguard",
        account_mask="****1172",
        account_type="401k",
        tax_bucket="tax_deferred",
        is_sample=True,
    )

    # Older snapshot so timeline chart immediately comes alive!
    db.create_snapshot(
        user_id,
        account_id=acc_tax["id"],
        as_of_date="2025-12-31",
        source_type="manual",
        is_sample=True,
        holdings=[
            {
                "ticker": "VTI",
                "name": "Vanguard Total Stock Market ETF",
                "shares": 420,
                "price_usd": 280.0,
                "market_value_usd": 117600.0,
                "cost_basis_usd": 84000.0,
            },
            {
                "ticker": "VXUS",
                "name": "Vanguard Total International Stock ETF",
                "shares": 420,
                "price_usd": 60.0,
                "market_value_usd": 25200.0,
                "cost_basis_usd": 24000.0,
            },
            {
                "ticker": "SPAXX",
                "name": "Fidelity Government Money Market",
                "shares": 16000,
                "price_usd": 1.0,
                "market_value_usd": 16000.0,
                "cost_basis_usd": 16000.0,
                "is_cash": True,
            },
        ],
    )
    db.create_snapshot(
        user_id,
        account_id=acc_roth["id"],
        as_of_date="2025-12-31",
        source_type="manual",
        is_sample=True,
        holdings=[
            {
                "ticker": "QQQ",
                "name": "Invesco QQQ Trust",
                "shares": 95,
                "price_usd": 500.0,
                "market_value_usd": 47500.0,
                "cost_basis_usd": 31000.0,
            },
            {
                "ticker": "NVDA",
                "name": "NVIDIA Corp",
                "shares": 50,
                "price_usd": 130.0,
                "market_value_usd": 6500.0,
                "cost_basis_usd": 3800.0,
            },
        ],
    )
    db.create_snapshot(
        user_id,
        account_id=acc_401k["id"],
        as_of_date="2025-12-31",
        source_type="manual",
        is_sample=True,
        holdings=[
            {
                "ticker": "VFIFX",
                "name": "Vanguard Target Retirement 2050",
                "shares": 1300,
                "price_usd": 52.0,
                "market_value_usd": 67600.0,
            },
            {
                "ticker": "BND",
                "name": "Vanguard Total Bond Market ETF",
                "shares": 320,
                "price_usd": 72.0,
                "market_value_usd": 23040.0,
            },
        ],
    )

    # Latest drifted snapshot (US Equities drifted overweight, Intl underweight!)
    db.create_snapshot(
        user_id,
        account_id=acc_tax["id"],
        as_of_date="2026-11-30",
        source_type="manual",
        is_sample=True,
        holdings=[
            {
                "ticker": "VTI",
                "name": "Vanguard Total Stock Market ETF",
                "shares": 420,
                "price_usd": 325.0,
                "market_value_usd": 136500.0,
                "cost_basis_usd": 84000.0,
            },
            {
                "ticker": "VXUS",
                "name": "Vanguard Total International Stock ETF",
                "shares": 420,
                "price_usd": 62.0,
                "market_value_usd": 26040.0,
                "cost_basis_usd": 24000.0,
            },
            {
                "ticker": "SPAXX",
                "name": "Fidelity Government Money Market",
                "shares": 24000,
                "price_usd": 1.0,
                "market_value_usd": 24000.0,
                "cost_basis_usd": 24000.0,
                "is_cash": True,
            },
        ],
    )
    db.create_snapshot(
        user_id,
        account_id=acc_roth["id"],
        as_of_date="2026-11-30",
        source_type="manual",
        is_sample=True,
        holdings=[
            {
                "ticker": "QQQ",
                "name": "Invesco QQQ Trust",
                "shares": 95,
                "price_usd": 565.0,
                "market_value_usd": 53675.0,
                "cost_basis_usd": 31000.0,
            },
            {
                "ticker": "NVDA",
                "name": "NVIDIA Corp",
                "shares": 50,
                "price_usd": 148.0,
                "market_value_usd": 7400.0,
                "cost_basis_usd": 3800.0,
            },
        ],
    )
    db.create_snapshot(
        user_id,
        account_id=acc_401k["id"],
        as_of_date="2026-11-30",
        source_type="manual",
        is_sample=True,
        holdings=[
            {
                "ticker": "VFIFX",
                "name": "Vanguard Target Retirement 2050",
                "shares": 1300,
                "price_usd": 56.5,
                "market_value_usd": 73450.0,
            },
            {
                "ticker": "BND",
                "name": "Vanguard Total Bond Market ETF",
                "shares": 320,
                "price_usd": 73.5,
                "market_value_usd": 23520.0,
            },
        ],
    )
    return {
        "accounts": 3,
        "snapshots": 6,
        "taxable_account_id": acc_tax["id"],
    }


def _remove_user_dirs(cfg: Settings, uid: str) -> None:
    safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in str(uid))[:80] or "user"
    for name in {uid, safe}:
        target = cfg.users_dir / name
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)


def reset_portfolio_sample(db: Database, cfg: Settings, user: dict[str, Any]) -> dict[str, int]:
    """Delete all accounts, snapshots, plans, policy, advisor threads, usage logs, and files for the sample user."""
    uid = str(user["id"])
    removed: dict[str, int] = {}
    with db._conn() as conn:
        for table in (
            "accounts",
            "rebalance_plans",
            "whatif_scenarios",
            "staged_imports",
            "security_classifications",
            "review_logs",
            "chat_threads",
            "usage_logs",
            "target_buckets",
            "policy_settings",
        ):
            cur = conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (uid,))
            removed[table] = cur.rowcount
        db._ensure_user_defaults_in_tx(conn, uid, utc_now())
    _remove_user_dirs(cfg, uid)
    return removed


def has_portfolio_sample_data(db: Database, user: dict[str, Any]) -> bool:
    return bool(db.list_accounts(str(user["id"])))


def _seed_sample_advisor_thread(db: Database, uid: str, taxable_account_id: str) -> None:
    with db._conn() as conn:
        conn.execute("DELETE FROM chat_threads WHERE user_id = ?", (uid,))
    thread = db.create_thread(uid, title="International drift & cash deployment")
    db.append_message(
        uid,
        thread["id"],
        role="user",
        content=(
            "US Equities drifted overweight while we have $24,000 sitting in SPAXX. "
            "What's the cleanest tax-aware buy to narrow the international gap?"
        ),
        auto_title=False,
    )
    asst_msg = db.append_message(
        uid,
        thread["id"],
        role="assistant",
        content=(
            "Your taxable Fidelity Individual Brokerage holds $24,000 in SPAXX cash while International Equities "
            "sits underweight relative to your target band. Buying $14,000 of VXUS directly with cash narrows the "
            "drift without realizing any capital gains on VTI. I drafted the checklist item below."
        ),
        model="gemini-4-neon-medium",
        auto_title=False,
    )
    db.create_chat_proposal(
        uid,
        thread_id=thread["id"],
        message_id=asst_msg["id"],
        action="add_rebalance_action",
        title="Add Buy $14,000 VXUS to Rebalance Checklist",
        summary="Deploy idle SPAXX cash in Fidelity Individual Brokerage to narrow International Equities underweight.",
        payload={
            "account_id": taxable_account_id,
            "account_name": "Fidelity Individual Brokerage",
            "institution": "Fidelity",
            "tax_bucket": "taxable",
            "action": "buy",
            "ticker": "VXUS",
            "bucket_name": "International Equities",
            "amount_usd": 14000.0,
            "rationale": "Closes international allocation drift using idle SPAXX cash.",
            "tax_note": "Zero realized capital gains (cash buy).",
        },
    )


def _seed_near_cap_usage(db: Database, cfg: Settings, uid: str, email: str) -> None:
    limits = cfg.effective_limits()
    usd_lim = float(limits.get("member_monthly_usd_limit") or 0.0)
    tok_lim = int(limits.get("member_monthly_token_limit") or 0)
    target_usd = round(usd_lim * 0.85, 2) if usd_lim > 0 else 4.25
    target_tokens = int(tok_lim * 0.85) if tok_lim > 0 else 1_700_000
    in_tok = int(target_tokens * 0.75)
    out_tok = max(1, target_tokens - in_tok)
    db.log_usage(
        user_id=uid,
        email=email,
        user_role="member",
        auth_mode="api_key",
        workflow="sample_advisor_turn",
        model="gemini-4-neon-medium",
        usage={"input_tokens": in_tok, "output_tokens": out_tok, "total_tokens": target_tokens},
        duration_seconds=1.2,
        cost_usd=target_usd,
    )


def seed_portfolio_sample(
    db: Database,
    cfg: Settings,
    user: dict[str, Any],
    scenario: str,
    request: Request | None = None,
) -> dict[str, int]:
    """Seed one curated Portfolio Planner scenario into the sample user's isolated workspace."""
    _ = request
    uid = str(user["id"])
    if scenario == "empty":
        return {"accounts": 0, "snapshots": 0}
    seeded = seed_demo_portfolio(db, uid)
    _seed_sample_advisor_thread(db, uid, str(seeded["taxable_account_id"]))
    counts: dict[str, int] = {
        "accounts": int(seeded["accounts"]),
        "snapshots": int(seeded["snapshots"]),
        "proposals": 1,
    }
    if scenario == "near_cap":
        _seed_near_cap_usage(db, cfg, uid, str(user.get("email") or ""))
        counts["usage_logs"] = 1
    return counts


def build_portfolio_sample_provider(db: Database, cfg: Settings) -> SampleWorkspaceProvider:
    return SampleWorkspaceProvider(
        scenarios=PORTFOLIO_SAMPLE_SCENARIOS,
        default_scenario="rich",
        seed=lambda user, scenario, request=None: seed_portfolio_sample(db, cfg, user, scenario, request),
        reset=lambda user, _request=None: reset_portfolio_sample(db, cfg, user),
        has_data=lambda user, _request=None: has_portfolio_sample_data(db, user),
    )
