"""Tests for privacy-safe CSV structure inspector and custom hook validation."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

import suite.__main__ as suite_cli
from suite.customize import inspect_csv_structure, validate_custom_hooks


def test_inspect_csv_leaks_zero_merchants_amounts_or_account_numbers(tmp_path: Path) -> None:
    sample = tmp_path / "amex.csv"
    sample.write_text(
        "Date,Description,Card Member,Account #,Amount,Extended Details,Category\n"
        "12/01/2026,SUPER SECRET COFFEE SHOP #9941,JANE DOE,-12345,47.83,Secret memo 9876543210,Restaurant-Cafe\n"
        "12/03/2026,AUTOPAY PAYMENT - THANK YOU,JANE DOE,-12345,-1250.00,Online payment,Payment\n",
        encoding="utf-8",
    )
    report = inspect_csv_structure(sample)
    assert report["ok"] is True
    assert report["header_row_index"] == 0
    assert report["total_data_rows"] == 2
    assert report["detected_date_formats"] == {"MM/DD/YYYY": 2}
    assert report["amount_layout"] == "single_signed"
    assert report["amount_column_sign_counts"]["amount"] == {"positive": 1, "negative": 1}
    assert report["needs_custom_spending_parser"] is True

    # Ensure zero real descriptions, names, account digits, or amounts appear anywhere in output
    dumped = json.dumps(report)
    for sensitive in ("SUPER SECRET COFFEE", "JANE DOE", "9876543210", "47.83", "1250.00", "12345"):
        assert sensitive not in dumped


def test_validate_custom_hooks_handles_valid_and_invalid_modules(tmp_path: Path) -> None:
    spending_hook = tmp_path / "apps" / "spending-tracker" / "data" / "custom_parsers.py"
    spending_hook.parent.mkdir(parents=True)
    spending_hook.write_text(
        "CUSTOM_CSV_DIALECTS = [{'name': 'amex', 'match': lambda c: 'card member' in c, 'parse_row': lambda r: None}]\n",
        encoding="utf-8",
    )
    res = validate_custom_hooks(tmp_path, app_key="spending")
    assert res["ok"] is True
    assert res["hooks"]["spending"]["status"] == "ok"
    assert res["hooks"]["spending"]["parser_count"] == 1

    # Broken export shape caught
    spending_hook.write_text("CUSTOM_CSV_DIALECTS = 'not-a-list'\n", encoding="utf-8")
    res_bad = validate_custom_hooks(tmp_path, app_key="spending")
    assert res_bad["ok"] is False
    assert res_bad["hooks"]["spending"]["status"] == "error"


def test_inspect_csv_detects_schwab_daf_exports_without_leaking_pii(tmp_path: Path) -> None:
    grants_csv = tmp_path / "schwab_grants.csv"
    grants_csv.write_text(
        "Requested Date,Status,Charity Name,Amount,Submitted By\n"
        '12/01/2026,Approved,"Direct Cash Foundation","$1,250.00",Alex Donor\n',
        encoding="utf-8",
    )
    rep = inspect_csv_structure(grants_csv)
    assert rep["ok"] is True
    assert rep["builtin_matches"]["giving_planner"] == "schwab_daf_grants"
    dumped = json.dumps(rep)
    for sensitive in ("Direct Cash Foundation", "Alex Donor", "1,250.00"):
        assert sensitive not in dumped

    contribs_csv = tmp_path / "schwab_contribs.csv"
    contribs_csv.write_text(
        "Requested Date,Status,Asset Source,Quantity,Symbol,Asset Description,Asset Type,Fair Market Value,Attributed to\n"
        '01/01/2001,Complete,Journal,15,ACME,ACME CORP,Security,"$4,500.00",Alex Donor\n',
        encoding="utf-8",
    )
    rep_c = inspect_csv_structure(contribs_csv)
    assert rep_c["builtin_matches"]["giving_planner"] == "schwab_daf_contributions"
    assert "ACME CORP" not in json.dumps(rep_c)


def test_validate_custom_hooks_imports_app_parsers_and_prefers_app_venv(tmp_path: Path) -> None:
    app_dir = tmp_path / "apps" / "spending-tracker"
    (app_dir / "app").mkdir(parents=True)
    (app_dir / "app" / "__init__.py").write_text("", encoding="utf-8")
    (app_dir / "app" / "parsers.py").write_text(
        "def parse_date(s): return s\n"
        "def parse_money(s): return float(s)\n",
        encoding="utf-8",
    )
    hook = app_dir / "data" / "custom_parsers.py"
    hook.parent.mkdir(parents=True)
    hook.write_text(
        "import re\n"
        "from app.parsers import parse_date, parse_money\n"
        "print('noisy stdout at import time')\n"
        "def _match(cols): return 'card member' in cols\n"
        "def _parse(rec): return {'tx_date': parse_date('2026-01-01'), 'amount_usd': parse_money('10.0')}\n"
        "CUSTOM_CSV_DIALECTS = [{'name': 'amex', 'match': _match, 'parse_row': _parse}]\n"
        "CUSTOM_TRANSFER_PATTERNS = [re.compile(r'(?i)\\bamex\\s+epayment\\b'), r'(?i)\\bautopay\\b']\n"
        "CUSTOM_NOISE_PREFIXES = [r'^APLPAY\\s+', re.compile(r'^TST\\*\\s*')]\n"
        "CUSTOM_MERCHANT_HINTS = {'personal': [(re.compile(r'(?i)\\bco-?op\\b'), 'groceries')], 'llc': [(r'(?i)saas', 'llc_software')]}\n",
        encoding="utf-8",
    )

    res = validate_custom_hooks(tmp_path, app_key="spending")
    assert res["ok"] is True
    sp = res["hooks"]["spending"]
    assert sp["status"] == "ok"
    assert sp["parser_count"] == 1
    assert set(sp["exports"]) == {
        "CUSTOM_CSV_DIALECTS",
        "CUSTOM_TRANSFER_PATTERNS",
        "CUSTOM_NOISE_PREFIXES",
        "CUSTOM_MERCHANT_HINTS",
    }
    assert sp["python"] == sys.executable

    # When an app .venv Python exists, validate_custom_hooks executes inside it
    venv_py = app_dir / ".venv" / "bin" / "python"
    venv_py.parent.mkdir(parents=True)
    venv_py.symlink_to(sys.executable)

    res_venv = validate_custom_hooks(tmp_path, app_key="spending")
    assert res_venv["ok"] is True
    assert res_venv["hooks"]["spending"]["python"] == str(venv_py)


def test_validate_custom_hooks_validates_giving_dialects(tmp_path: Path) -> None:
    app_dir = tmp_path / "apps" / "giving-planner"
    (app_dir / "app").mkdir(parents=True)
    (app_dir / "app" / "__init__.py").write_text("", encoding="utf-8")
    (app_dir / "app" / "parsers.py").write_text(
        "def parse_date(s): return s\n"
        "def parse_money(s): return float(s)\n",
        encoding="utf-8",
    )
    hook = app_dir / "data" / "custom_parsers.py"
    hook.parent.mkdir(parents=True)
    hook.write_text(
        "from app.parsers import parse_date, parse_money\n"
        "CUSTOM_GIVING_DIALECTS = [{\n"
        "    'name': 'fidelity_daf',\n"
        "    'match': lambda cols: {'grant date', 'organization name'}.issubset(cols),\n"
        "    'parse_row': lambda r: {'kind': 'grant', 'grant_date': parse_date('2026-01-01'), 'amount_usd': parse_money('50')},\n"
        "}]\n",
        encoding="utf-8",
    )

    res = validate_custom_hooks(tmp_path, app_key="giving")
    assert res["ok"] is True
    assert res["hooks"]["giving"]["status"] == "ok"
    assert res["hooks"]["giving"]["exports"] == ["CUSTOM_GIVING_DIALECTS"]
    assert res["hooks"]["giving"]["parser_count"] == 1

    # Invalid CUSTOM_GIVING_DIALECTS shape must fail
    hook.write_text(
        "CUSTOM_GIVING_DIALECTS = [{'name': '', 'match': lambda c: True, 'parse_row': 'not-callable'}]\n",
        encoding="utf-8",
    )
    res_bad = validate_custom_hooks(tmp_path, app_key="giving")
    assert res_bad["ok"] is False
    assert res_bad["hooks"]["giving"]["status"] == "error"
    assert "CUSTOM_GIVING_DIALECTS" in res_bad["hooks"]["giving"]["error"]


@pytest.mark.parametrize(
    ("code", "expected_fragment"),
    [
        ("CUSTOM_TRANSFER_PATTERNS = [r'[unclosed']\n", "CUSTOM_TRANSFER_PATTERNS"),
        ("CUSTOM_TRANSFER_PATTERNS = [123]\n", "CUSTOM_TRANSFER_PATTERNS"),
        ("CUSTOM_TRANSFER_PATTERNS = r'bare_string'\n", "CUSTOM_TRANSFER_PATTERNS"),
        ("CUSTOM_NOISE_PREFIXES = [r'(unclosed']\n", "CUSTOM_NOISE_PREFIXES"),
        ("CUSTOM_NOISE_PREFIXES = ['']\n", "CUSTOM_NOISE_PREFIXES"),
        ("CUSTOM_MERCHANT_HINTS = {'business': [(r'acme', 'misc')]}\n", "CUSTOM_MERCHANT_HINTS"),
        ("CUSTOM_MERCHANT_HINTS = {'personal': [(r'[bad', 'dining')]}\n", "CUSTOM_MERCHANT_HINTS"),
        ("CUSTOM_MERCHANT_HINTS = {'personal': [(r'ok', '')]}\n", "CUSTOM_MERCHANT_HINTS"),
        ("CUSTOM_MERCHANT_HINTS = {'personal': ['not-a-pair']}\n", "CUSTOM_MERCHANT_HINTS"),
    ],
)
def test_validate_custom_hooks_rejects_invalid_regexes_and_hints(
    tmp_path: Path, code: str, expected_fragment: str
) -> None:
    hook = tmp_path / "apps" / "spending-tracker" / "data" / "custom_parsers.py"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text(code, encoding="utf-8")

    res = validate_custom_hooks(tmp_path, app_key="spending")
    assert res["ok"] is False
    assert res["hooks"]["spending"]["status"] == "error"
    assert expected_fragment in res["hooks"]["spending"]["error"]


def test_validate_custom_hooks_multi_app_and_cli_forwarding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sp_hook = tmp_path / "apps" / "spending-tracker" / "data" / "custom_parsers.py"
    sp_hook.parent.mkdir(parents=True)
    sp_hook.write_text(
        "CUSTOM_CSV_DIALECTS = [{'name': 'amex', 'match': lambda c: True, 'parse_row': lambda r: None}]\n",
        encoding="utf-8",
    )
    pf_hook = tmp_path / "apps" / "portfolio-planner" / "data" / "custom_broker_parsers.py"
    pf_hook.parent.mkdir(parents=True)
    pf_hook.write_text("CUSTOM_BROKER_CSV_PARSERS = ['not-callable']\n", encoding="utf-8")

    # Both spending and portfolio are checked; giving is excluded; overall fails because portfolio fails
    res = validate_custom_hooks(tmp_path, apps=["spending", "portfolio"])
    assert res["ok"] is False
    assert set(res["hooks"].keys()) == {"spending", "portfolio"}
    assert res["hooks"]["spending"]["status"] == "ok"
    assert res["hooks"]["portfolio"]["status"] == "error"

    # Fixing portfolio makes multi-app check pass
    pf_hook.write_text("CUSTOM_BROKER_CSV_PARSERS = [lambda b, f: None]\n", encoding="utf-8")
    res_ok = validate_custom_hooks(tmp_path, apps=["spending", "portfolio"])
    assert res_ok["ok"] is True
    assert res_ok["hooks"]["spending"]["parser_count"] == 1
    assert res_ok["hooks"]["portfolio"]["parser_count"] == 1

    # Unknown app raises ValueError instead of silently succeeding
    with pytest.raises(ValueError, match="Unknown or non-hook app key"):
        validate_custom_hooks(tmp_path, apps=["spending", "nonexistent"])

    # CLI forwards ALL --app flags to validate_custom_hooks
    captured: dict[str, object] = {}

    def _fake_validate(root_dir: Path, *, app_key: str | None = None, apps=None):
        captured["app_key"] = app_key
        captured["apps"] = apps
        return {"ok": True, "status": "ok", "hooks": {"spending": {"status": "ok"}, "portfolio": {"status": "ok"}}}

    monkeypatch.setattr(suite_cli, "validate_custom_hooks", _fake_validate)
    rc = suite_cli.main(["customize", "test-hooks", "--app", "spending", "--app", "portfolio", "--json"])
    assert rc == 0
    assert captured["apps"] == ["spending", "portfolio"]
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
