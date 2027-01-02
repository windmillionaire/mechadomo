"""Shared demo spending seeder and Sample Workspace provider for Spending Tracker."""

from __future__ import annotations

import shutil
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from app.db.schema import SAMPLE_LIFE_NOTES, utc_now
from app.parsers import parse_transactions_csv
from toolbox_core.sample_workspace import SampleScenario, SampleWorkspaceProvider
from toolbox_core.tz import today_in_tz

if TYPE_CHECKING:
    from fastapi import Request

    from app.config import Settings
    from app.db import Database


SPENDING_SAMPLE_SCENARIOS: tuple[SampleScenario, ...] = (
    SampleScenario(
        key="rich",
        label="Categorized ledger & rules",
        description="6 months of personal and LLC accounts, reconciled transfers, opaque triage items, and a pending AI Advisor proposal",
        default_role="member",
    ),
    SampleScenario(
        key="near_cap",
        label="Near budget cap",
        description="Categorized ledger & rules plus synthetic monthly AI usage near the member budget cap",
        default_role="member",
    ),
    SampleScenario(
        key="empty",
        label="Empty state",
        description="Blank workspace for reviewing CSV import and account onboarding",
        default_role="member",
    ),
)


def seed_demo_spending(db: Database, user_id: str, *, today: date | None = None) -> dict[str, Any]:
    """Populate 6 months of synthetic personal + LLC accounts, CSV imports, transfers, and one-offs."""
    from app.routes.deps import reconcile_user_transfers

    ref_today = today or date.today()
    acc_p_chk = db.create_account(
        user_id,
        name="Chase Personal Checking",
        institution="Chase",
        account_mask="****4120",
        account_type="checking",
        entity_scope="personal",
        is_sample=True,
    )
    acc_p_cc = db.create_account(
        user_id,
        name="Chase Sapphire Reserve",
        institution="Chase",
        account_mask="****8891",
        account_type="credit_card",
        entity_scope="personal",
        is_sample=True,
    )
    acc_llc = db.create_account(
        user_id,
        name="Hobby LLC Business Checking",
        institution="Chase",
        account_mask="****7734",
        account_type="checking",
        entity_scope="llc",
        is_sample=True,
    )
    acc_schwab = db.create_account(
        user_id,
        name="Schwab Investor Checking",
        institution="Schwab",
        account_mask="****3055",
        account_type="checking",
        entity_scope="personal",
        is_sample=True,
    )

    categories = db.list_categories(user_id)
    rules = db.list_rules(user_id)

    p_chk_lines = ["Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #"]
    p_cc_lines = ["Transaction Date,Post Date,Description,Category,Type,Amount,Memo"]
    llc_lines = ["Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #"]
    schwab_lines = ["Date,Status,Type,CheckNumber,Description,Withdrawal,Deposit,RunningBalance"]

    for m_offset in range(6):
        ref = ref_today.replace(day=15) - timedelta(days=30 * m_offset)
        ym = ref.strftime("%Y-%m")
        d05 = f"{ym}-05"
        d10 = f"{ym}-10"
        d14 = f"{ym}-14"
        d18 = f"{ym}-18"
        d22 = f"{ym}-22"

        schwab_lines.append(f"{d05},Posted,TRANSFER,,Funds Transfer from Brokerage ...465,,$12000.00,$30500.00")
        schwab_lines.append(f"{d05},Posted,ACH,,Electronic Withdrawal,$12000.00,,$18500.00")
        p_chk_lines.append(f"CREDIT,{d05},CHARLES SCHWAB MONEYLINK TRANSFER,12000.00,ACH_CREDIT,24500.00,")
        p_chk_lines.append(f"DEBIT,{d10},ONLINE TRANSFER TO BUSINESS LLC CHK 7734,-4200.00,ACCT_XFER,20300.00,")
        llc_lines.append(f"CREDIT,{d10},ONLINE TRANSFER FROM PERSONAL CHK 4120,4200.00,ACCT_XFER,16200.00,")
        p_chk_lines.append(f"DEBIT,{d05},CHASE HOME LENDING MORTGAGE,-3450.00,ACH_DEBIT,21050.00,")
        p_chk_lines.append(f"DEBIT,{d14},DUKE ENERGY ELECTRIC CO,-215.40,ACH_DEBIT,20084.60,")
        p_chk_lines.append(f"DEBIT,{d22},PAYMENT TO CHASE CARD ENDING IN 8891,-3120.00,ACH_DEBIT,16964.60,")
        p_cc_lines.append(f"{d22},{d22},AUTOMATIC PAYMENT - THANK,,Payment,3120.00,")

        p_cc_lines.append(f"{d05},{d05},WHOLE FOODS MARKET 10244,Groceries,Sale,-685.30,")
        p_cc_lines.append(f"{d10},{d10},TRADER JOES #118,Groceries,Sale,-242.15,")
        p_cc_lines.append(f"{d14},{d14},SWEETGREEN & LOCAL BISTRO,Food & Drink,Sale,-465.80,")
        p_cc_lines.append(f"{d18},{d18},AMZN MKTP US*2K9P11,Shopping,Sale,-389.45,")
        p_cc_lines.append(f"{d18},{d18},DELTA AIR LINES,Travel,Sale,-620.00,")
        p_cc_lines.append(f"{d22},{d22},NETFLIX.COM,Entertainment,Sale,-22.99,")
        p_cc_lines.append(f"{d22},{d22},SHELL OIL 57442,Gas,Sale,-118.40,")

        llc_lines.append(f"DEBIT,{d05},ORIG CO NAME:AMAZON WEB SERVICES,-1480.00,ACH_DEBIT,14720.00,")
        llc_lines.append(f"DEBIT,{d10},ORIG CO NAME:ANTHROPIC API,-620.00,ACH_DEBIT,14100.00,")
        llc_lines.append(f"DEBIT,{d14},ORIG CO NAME:NORTHSTAR LABS CONSULTING,-1650.00,ACH_DEBIT,12450.00,")
        llc_lines.append(f"DEBIT,{d18},ORIG CO NAME:MCMASTER-CARR SUPPLY,-395.00,ACH_DEBIT,12055.00,")

    recent = (ref_today - timedelta(days=20)).isoformat()
    p_chk_lines.append(f"DEBIT,{recent},IRS USATAXPYMT ESTIMATED TAX,-11500.00,ACH_DEBIT,9500.00,")
    p_chk_lines.append(f"CHECK,{recent},CHECK #1042,-850.00,CHECK_PAID,8650.00,1042")
    p_chk_lines.append(f"DEBIT,{recent},ZELLE PAYMENT TO ALEX RIVERA,-420.00,QUICKPAY_DEBIT,8230.00,")
    p_cc_lines.append(f"{recent},{recent},APEX ROOFING & SOLAR REPAIR,Home,Sale,-8400.00,")

    total_inserted = 0
    for acc, fname, lines in (
        (acc_p_chk, "sample_chase_personal_checking.csv", p_chk_lines),
        (acc_p_cc, "sample_chase_credit_card.csv", p_cc_lines),
        (acc_llc, "sample_chase_llc_checking.csv", llc_lines),
        (acc_schwab, "sample_schwab_checking.csv", schwab_lines),
    ):
        parsed = parse_transactions_csv("\n".join(lines), account=acc, categories=categories, rules=rules)
        imp = db.create_import_and_insert_transactions(
            user_id,
            account_id=acc["id"],
            filename=fname,
            detected_format=parsed["detected_format"],
            rows_total=parsed["rows_total"],
            rows_skipped=parsed["rows_skipped"],
            parsed_rows=parsed["parsed_rows"],
            is_sample=True,
        )
        total_inserted += int(imp.get("rows_inserted") or 0)
    reconcile_user_transfers(db, user_id)

    for t in db.list_transactions(user_id, search="APEX ROOFING", limit=5):
        db.update_transaction(user_id, t["id"], {"is_one_off": True, "memo": "One-time roof repair"}, mark_manual=True)

    if not db.get_settings(user_id).get("life_notes"):
        db.update_settings(user_id, {"life_notes": SAMPLE_LIFE_NOTES})
    return {"accounts": 4, "transactions": total_inserted}


def _remove_user_dirs(cfg: Settings, uid: str) -> None:
    safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in str(uid))[:80] or "user"
    for name in {uid, safe}:
        target = cfg.users_dir / name
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)


def reset_spending_sample(db: Database, cfg: Settings, user: dict[str, Any]) -> dict[str, int]:
    """Delete all accounts, transactions, rules, triage/imports, advisor threads, usage logs, and files."""
    uid = str(user["id"])
    removed: dict[str, int] = {}
    with db._conn() as conn:
        for table in (
            "transaction_splits",
            "transactions",
            "imports",
            "accounts",
            "merchant_rules",
            "ai_suggestions",
            "duplicate_reviews",
            "chat_threads",
            "usage_logs",
            "categories",
            "user_settings",
        ):
            cur = conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (uid,))
            removed[table] = cur.rowcount
        db._ensure_user_defaults_in_tx(conn, uid, utc_now())
    _remove_user_dirs(cfg, uid)
    return removed


def has_spending_sample_data(db: Database, user: dict[str, Any]) -> bool:
    return bool(db.list_accounts(str(user["id"]), include_archived=True))


def _seed_sample_advisor_thread(db: Database, uid: str) -> None:
    with db._conn() as conn:
        conn.execute("DELETE FROM chat_threads WHERE user_id = ?", (uid,))
    thread = db.create_chat_thread(uid, title="Recurring spend & LLC rules")
    db.add_chat_message(
        uid,
        thread["id"],
        role="user",
        content=(
            "Our monthly Hobby LLC consulting invoice from Northstar Labs keeps showing up with a raw ACH prefix. "
            "Can we create a clean rule so it categorizes automatically every month?"
        ),
    )
    asst_msg = db.add_chat_message(
        uid,
        thread["id"],
        role="assistant",
        content=(
            "All 6 monthly ACH debits from `ORIG CO NAME:NORTHSTAR LABS CONSULTING` ($1,650/mo) come from "
            "Hobby LLC Business Checking. I drafted a merchant rule below to normalize the name to "
            "**Northstar Labs** under **Contractors & Freelancers** and backfill existing transactions."
        ),
        context={"model": "gemini-4-neon-medium"},
    )
    db.create_chat_proposal(
        uid,
        thread["id"],
        asst_msg["id"],
        action="create_rule",
        title="Create rule: Northstar Labs -> Contractors & Freelancers",
        summary="Match NORTHSTAR LABS on LLC accounts, rename to Northstar Labs, and assign Contractors & Freelancers.",
        payload={
            "pattern": "NORTHSTAR LABS",
            "match_type": "contains",
            "account_scope": "llc",
            "clean_merchant": "Northstar Labs",
            "category_slug": "llc_contractors",
            "entity_scope": "llc",
            "apply_to_existing": True,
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
    db.record_usage(
        uid,
        email=email,
        user_role="member",
        auth_mode="api_key",
        workflow="sample_advisor_turn",
        model="gemini-4-neon-medium",
        usage={"input_tokens": in_tok, "output_tokens": out_tok, "total_tokens": target_tokens},
        cost_usd=target_usd,
    )


def seed_spending_sample(
    db: Database,
    cfg: Settings,
    user: dict[str, Any],
    scenario: str,
    request: Request | None = None,
) -> dict[str, int]:
    """Seed one curated Spending Tracker scenario into the sample user's isolated workspace."""
    uid = str(user["id"])
    if request is not None:
        from app.routes.deps import request_tz

        ref_today = today_in_tz(request_tz(request, user))
    else:
        ref_today = date.today()

    if scenario == "empty":
        return {"accounts": 0, "transactions": 0}
    seeded = seed_demo_spending(db, uid, today=ref_today)
    _seed_sample_advisor_thread(db, uid)
    counts: dict[str, int] = {
        "accounts": int(seeded["accounts"]),
        "transactions": int(seeded["transactions"]),
        "proposals": 1,
    }
    if scenario == "near_cap":
        _seed_near_cap_usage(db, cfg, uid, str(user.get("email") or ""))
        counts["usage_logs"] = 1
    return counts


def build_spending_sample_provider(db: Database, cfg: Settings) -> SampleWorkspaceProvider:
    return SampleWorkspaceProvider(
        scenarios=SPENDING_SAMPLE_SCENARIOS,
        default_scenario="rich",
        seed=lambda user, scenario, request=None: seed_spending_sample(db, cfg, user, scenario, request),
        reset=lambda user, _request=None: reset_spending_sample(db, cfg, user),
        has_data=lambda user, _request=None: has_spending_sample_data(db, user),
    )
