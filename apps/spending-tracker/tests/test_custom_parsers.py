"""Tests for optional drop-in local bank CSV parser hooks (data/custom_parsers.py)."""

from __future__ import annotations

from pathlib import Path

from app.parsers import parse_transactions_csv


def test_custom_bank_parser_dialect_and_hints(tmp_path: Path, monkeypatch) -> None:
    hook = tmp_path / "custom_parsers.py"
    hook.write_text(
        """
import re
from app.parsers import parse_date, parse_money

def _match_amex(cols):
    return {"date", "description", "card member", "amount"}.issubset(cols)

def _parse_amex(rec):
    d = parse_date(rec.get("date", ""))
    a = parse_money(rec.get("amount"))
    if not d or a is None:
        return None
    return {
        "tx_date": d,
        "posted_date": d,
        "raw_description": rec.get("description", ""),
        "amount_usd": round(-a, 2),
        "source_category": rec.get("category", ""),
        "source_type": "",
        "memo": "",
        "check_number": "",
    }

CUSTOM_CSV_DIALECTS = [{"name": "amex_test", "match": _match_amex, "parse_row": _parse_amex}]
CUSTOM_NOISE_PREFIXES = [r"^APLPAY\\s+"]
CUSTOM_TRANSFER_PATTERNS = [re.compile(r"(?i)\\bamex\\s+epayment\\b")]
CUSTOM_MERCHANT_HINTS = {"personal": [(re.compile(r"(?i)\\blocal\\s+roasters\\b"), "dining")]}
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("SPENDING_CUSTOM_PARSERS_FILE", str(hook))

    csv_text = (
        "Date,Description,Card Member,Amount,Category\n"
        "12/01/2026,APLPAY LOCAL ROASTERS,ALICE,12.50,Dining\n"
        "12/05/2026,AMEX EPAYMENT,ALICE,-500.00,Payment\n"
    )
    account = {"id": "acc_1", "entity_scope": "personal", "account_type": "credit_card", "institution": "Amex"}
    categories = [{"id": "cat_dining", "slug": "dining", "name": "Dining", "entity_scope": "personal"}]

    parsed = parse_transactions_csv(csv_text, account=account, categories=categories, rules=[])
    assert parsed["detected_format"] == "custom:amex_test"
    rows = {r["raw_description"]: r for r in parsed["parsed_rows"]}
    coffee = rows["APLPAY LOCAL ROASTERS"]
    assert coffee["amount_usd"] == -12.50
    assert coffee["merchant_name"] == "Local Roasters"
    assert coffee["category_id"] == "cat_dining"
    assert coffee["flow_kind"] == "expense"

    pay = rows["AMEX EPAYMENT"]
    assert pay["amount_usd"] == 500.00
    assert pay["flow_kind"] == "transfer"


def test_custom_parser_export_isolation_and_hook_errors(tmp_path: Path, monkeypatch) -> None:
    from app.parsers import get_custom_hook_errors

    hook = tmp_path / "custom_parsers_mixed.py"
    hook.write_text(
        """
from app.parsers import parse_date, parse_money

def _match_cu(cols):
    return {"tx_dt", "memo_desc", "amt"}.issubset(cols)

def _parse_cu(rec):
    d = parse_date(rec.get("tx_dt", ""))
    a = parse_money(rec.get("amt"))
    if not d or a is None:
        return None
    return {
        "tx_date": d,
        "posted_date": d,
        "raw_description": rec.get("memo_desc", ""),
        "amount_usd": a,
    }

CUSTOM_CSV_DIALECTS = [
    {"name": "cu_good", "match": _match_cu, "parse_row": _parse_cu},
    {"name": "bad_dialect"},
]
CUSTOM_TRANSFER_PATTERNS = [r"[unclosed_regex", r"\\bcu\\s+vault\\s+xfer\\b"]
CUSTOM_NOISE_PREFIXES = [r"(bad_group", r"^CU_POS\\s+"]
CUSTOM_MERCHANT_HINTS = {
    "personal": [
        (r"[broken_hint", "dining"),
        (r"\\bcorner\\s+bakery\\b", "dining"),
    ]
}
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("SPENDING_CUSTOM_PARSERS_FILE", str(hook))

    csv_text = (
        "tx_dt,memo_desc,amt\n"
        "2026-12-03,CU_POS CORNER BAKERY,-8.75\n"
        "2026-12-04,CU VAULT XFER,-250.00\n"
    )
    account = {"id": "acc_cu", "entity_scope": "personal", "account_type": "checking", "institution": "Credit Union"}
    categories = [{"id": "cat_dining", "slug": "dining", "name": "Dining", "entity_scope": "personal"}]

    parsed = parse_transactions_csv(csv_text, account=account, categories=categories, rules=[])
    assert parsed["detected_format"] == "custom:cu_good"
    rows = {r["raw_description"]: r for r in parsed["parsed_rows"]}
    assert rows["CU_POS CORNER BAKERY"]["merchant_name"] == "Corner Bakery"
    assert rows["CU_POS CORNER BAKERY"]["category_id"] == "cat_dining"
    assert rows["CU VAULT XFER"]["flow_kind"] == "transfer"

    errs = get_custom_hook_errors()
    assert len(errs) == 4
    assert any("CUSTOM_CSV_DIALECTS" in e for e in errs)
    assert any("CUSTOM_TRANSFER_PATTERNS" in e for e in errs)
    assert any("CUSTOM_NOISE_PREFIXES" in e for e in errs)
    assert any("CUSTOM_MERCHANT_HINTS" in e for e in errs)

    # Syntax error in hook file is reported cleanly without crashing built-in parsing
    bad_hook = tmp_path / "broken_spending.py"
    bad_hook.write_text("def broken(:\n", encoding="utf-8")
    monkeypatch.setenv("SPENDING_CUSTOM_PARSERS_FILE", str(bad_hook))
    syntax_errs = get_custom_hook_errors()
    assert len(syntax_errs) == 1
    assert "broken_spending.py" in syntax_errs[0]

