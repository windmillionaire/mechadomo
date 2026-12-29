"""Tests for privacy-safe CSV structure inspector and custom hook validation."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

import suite.__main__ as suite_cli
from suite.customize import (
    apply_app_config,
    dry_run_csv_parser,
    inspect_csv_structure,
    scaffold_custom_parser,
    validate_custom_hooks,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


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


def test_inspect_csv_supports_delimiters_deep_preambles_multi_section_and_installed_hooks(
    tmp_path: Path,
) -> None:
    # 1. Semicolon-delimited CSV
    semi = tmp_path / "euro_bank.csv"
    semi.write_text(
        "Date;Description;Amount;Status\n"
        "2026-05-01;PRIVATE CAFE;-18.50;Posted\n"
        "2026-05-02;SALARY DEPOSIT;3200.00;Posted\n",
        encoding="utf-8",
    )
    rep_semi = inspect_csv_structure(semi)
    assert rep_semi["ok"] is True
    assert rep_semi["delimiter"] == ";"
    assert rep_semi["headers"] == ["Date", "Description", "Amount", "Status"]
    assert "PRIVATE CAFE" not in json.dumps(rep_semi)

    # 2. Tab-delimited CSV with 22 preamble lines (>15!) and a second section header
    preamble = "\n".join(f"Account Statement Meta Line {i}" for i in range(22))
    tsv = tmp_path / "multi_section.tsv"
    tsv.write_text(
        f"{preamble}\n"
        "Symbol\tDescription\tQuantity\tMarket Value\n"
        "VTI\tTotal Stock ETF\t10\t2800.00\n"
        "Account B Banner\n"
        "Symbol\tDescription\tQuantity\tMarket Value\n"
        "VXUS\tIntl Stock ETF\t20\t1200.00\n",
        encoding="utf-8",
    )
    rep_tsv = inspect_csv_structure(tsv)
    assert rep_tsv["ok"] is True
    assert rep_tsv["delimiter"] == "\t"
    assert rep_tsv["header_row_index"] == 22
    assert rep_tsv["multi_section"] is True
    assert len(rep_tsv["header_row_candidates"]) == 2
    assert rep_semi["needs_custom_giving_parser"] is True
    assert rep_tsv["needs_custom_portfolio_parser"] is False
    assert rep_tsv["builtin_matches"]["giving_planner"] == "schwab_daf_positions"
    assert rep_tsv["needs_custom_giving_parser"] is False
    assert "Total Stock ETF" not in json.dumps(rep_tsv)

    # 3. Installed custom hooks update needs_custom_* flags when root_dir is passed
    custom_csv = tmp_path / "amex_custom.csv"
    custom_csv.write_text(
        "Date,Description,Card Member,Amount\n"
        "12/01/2026,SECRET ROASTERS,ALEX,19.95\n",
        encoding="utf-8",
    )
    before = inspect_csv_structure(custom_csv, root_dir=tmp_path)
    assert before["needs_custom_spending_parser"] is True
    assert before["needs_custom_portfolio_parser"] is True
    assert before["needs_custom_giving_parser"] is True

    sp_hook = tmp_path / "apps" / "spending-tracker" / "data" / "custom_parsers.py"
    sp_hook.parent.mkdir(parents=True)
    sp_hook.write_text(
        "CUSTOM_CSV_DIALECTS = [{'name': 'amex_card', 'match': lambda c: 'card member' in c, 'parse_row': lambda r: None}]\n",
        encoding="utf-8",
    )
    pf_hook = tmp_path / "apps" / "portfolio-planner" / "data" / "custom_broker_parsers.py"
    pf_hook.parent.mkdir(parents=True)
    pf_hook.write_text("CUSTOM_BROKER_CSV_PARSERS = [lambda b, f: None]\n", encoding="utf-8")
    gv_hook = tmp_path / "apps" / "giving-planner" / "data" / "custom_parsers.py"
    gv_hook.parent.mkdir(parents=True)
    gv_hook.write_text(
        "CUSTOM_GIVING_DIALECTS = [{'name': 'custom_daf', 'match': lambda c: 'card member' in c, 'parse_row': lambda r: None}]\n",
        encoding="utf-8",
    )

    after = inspect_csv_structure(custom_csv, root_dir=tmp_path)
    assert after["installed_custom_matches"]["spending"] == "amex_card"
    assert after["installed_custom_matches"]["giving"] == "custom_daf"
    assert after["installed_custom_matches"]["portfolio_parsers_count"] == 1
    assert after["needs_custom_spending_parser"] is False
    assert after["needs_custom_portfolio_parser"] is False
    assert after["needs_custom_giving_parser"] is False


def test_dry_run_csv_parser_and_scaffold_custom_parser_zero_pii_leak(tmp_path: Path) -> None:
    # 1. Spending Tracker dry-run against real app parser
    chase_csv = tmp_path / "chase_cc.csv"
    chase_csv.write_text(
        "Transaction Date,Post Date,Description,Category,Type,Amount,Memo\n"
        "12/01/2026,12/02/2026,ULTRA PRIVATE GROCERY #8812,Groceries,Sale,-84.19,Secret note\n"
        "12/05/2026,12/06/2026,PAYMENT THANK YOU,Payment,Payment,500.00,\n",
        encoding="utf-8",
    )
    sp_res = dry_run_csv_parser(REPO_ROOT, "spending", chase_csv)
    assert sp_res["ok"] is True
    assert sp_res["app"] == "spending"
    assert sp_res["dialect"] == "chase_credit_card"
    assert sp_res["row_count"] == 2
    assert sp_res["debit_count"] == 1
    assert sp_res["credit_count"] == 1
    assert sp_res["date_range"] == {"min": "2026-12-01", "max": "2026-12-05"}
    sp_dump = json.dumps(sp_res)
    for secret in ("ULTRA PRIVATE GROCERY", "8812", "84.19", "500.00", "Secret note"):
        assert secret not in sp_dump

    # 2. Portfolio Planner dry-run against real app parser
    pf_csv = tmp_path / "positions.csv"
    pf_csv.write_text(
        "Account Name,Account Number,Symbol,Description,Quantity,Last Price,Current Value,Cost Basis Total\n"
        "Individual Brokerage,X12345678,NVDA,NVIDIA CORP,10,$140.00,$1400.00,$900.00\n"
        "Individual Brokerage,X12345678,SPAXX,FIDELITY GOVT MONEY MARKET,500,$1.00,$500.00,$500.00\n",
        encoding="utf-8",
    )
    pf_res = dry_run_csv_parser(REPO_ROOT, "portfolio", pf_csv)
    assert pf_res["ok"] is True
    assert pf_res["app"] == "portfolio"
    assert pf_res["holdings_count"] == 2
    assert pf_res["accounts_count"] == 1
    pf_dump = json.dumps(pf_res)
    for secret in ("X12345678", "NVDA", "NVIDIA", "1400.00", "SPAXX"):
        assert secret not in pf_dump

    # 3. Giving Planner dry-run against real app parser
    gv_csv = tmp_path / "grants.csv"
    gv_csv.write_text(
        "Requested Date,Status,Charity Name,Amount,Submitted By\n"
        '11/10/2026,Approved,"Secret Charity Org","$777.00",Taylor Private\n',
        encoding="utf-8",
    )
    gv_res = dry_run_csv_parser(REPO_ROOT, "giving", gv_csv)
    assert gv_res["ok"] is True
    assert gv_res["app"] == "giving"
    assert gv_res["dialect"] == "schwab_daf_grants"
    assert gv_res["row_count"] == 1
    assert gv_res["grants_count"] == 1
    assert gv_res["date_range"] == {"min": "2026-11-10", "max": "2026-11-10"}
    gv_dump = json.dumps(gv_res)
    for secret in ("Secret Charity Org", "777.00", "Taylor Private"):
        assert secret not in gv_dump

    # 4. Scaffold custom parser in an isolated copy of spending/portfolio/giving app dirs
    fake_root = tmp_path / "fake_repo"
    for app_dir in ("spending-tracker", "portfolio-planner", "giving-planner"):
        src = REPO_ROOT / "apps" / app_dir / "app"
        dst = fake_root / "apps" / app_dir / "app"
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.symlink_to(src)

    amex_csv = tmp_path / "amex_card.csv"
    amex_csv.write_text(
        "Date,Description,Card Member,Amount,Category\n"
        "12/01/2026,COFFEE ROASTER,JANE,12.50,Dining\n"
        "12/02/2026,BOOKSHOP,JANE,24.00,Shopping\n"
        "12/03/2026,AUTOPAY,JANE,-36.50,Payment\n",
        encoding="utf-8",
    )
    # Preview mode does not write
    prev = scaffold_custom_parser(fake_root, "spending", amex_csv, parser_name="amex_card", write=False)
    assert prev["ok"] is True
    assert prev["written"] is False
    assert "CUSTOM_CSV_DIALECTS" in prev["code"]
    assert "round(-raw_amt, 2)" in prev["code"]

    # Write mode writes, passes validate_custom_hooks, and dry_run_csv_parser uses the new dialect!
    written = scaffold_custom_parser(fake_root, "spending", amex_csv, parser_name="amex_card", write=True)
    assert written["ok"] is True
    assert written["written"] is True
    assert written["validation"]["ok"] is True

    # Refuses accidental overwrite unless overwrite=True
    refused = scaffold_custom_parser(fake_root, "spending", amex_csv, parser_name="amex_card", write=True)
    assert refused["ok"] is False

    # Now dry-run picks up the scaffolded amex_card dialect with inverted expense signs!
    dry_amex = dry_run_csv_parser(fake_root, "spending", amex_csv)
    assert dry_amex["ok"] is True
    assert dry_amex["dialect"] == "custom:amex_card"
    assert dry_amex["row_count"] == 3
    assert dry_amex["debit_count"] == 2
    assert dry_amex["credit_count"] == 1

    # Portfolio & Giving scaffolds compile and validate cleanly too
    pf_scaf = scaffold_custom_parser(fake_root, "portfolio", pf_csv, parser_name="my_broker", write=True)
    assert pf_scaf["ok"] is True
    assert pf_scaf["validation"]["ok"] is True
    assert "account_name" in pf_scaf["code"] and "is_cash" in pf_scaf["code"]

    gv_scaf = scaffold_custom_parser(fake_root, "giving", gv_csv, parser_name="my_daf", write=True)
    assert gv_scaf["ok"] is True
    assert gv_scaf["validation"]["ok"] is True
    assert "CUSTOM_GIVING_DIALECTS" in gv_scaf["code"]


def test_apply_app_config_through_real_app_dbs_and_rejects_secrets(tmp_path: Path) -> None:
    fake_root = tmp_path / "repo"
    for app_dir in ("spending-tracker", "health-tracker", "focus-lab", "giving-planner"):
        src = REPO_ROOT / "apps" / app_dir / "app"
        dst = fake_root / "apps" / app_dir / "app"
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.symlink_to(src)
        (fake_root / "apps" / app_dir / "data").mkdir(parents=True, exist_ok=True)

    # Secret keys rejected
    bad_cfg = tmp_path / "bad.json"
    bad_cfg.write_text(json.dumps({"settings": {"api_key": "nope"}}), encoding="utf-8")
    with pytest.raises(ValueError, match="secret-like"):
        apply_app_config(fake_root, "spending", bad_cfg)

    # Spending: settings + categories + rules (dry-run, apply, idempotent re-apply)
    sp_cfg = tmp_path / "spending_cfg.json"
    sp_cfg.write_text(
        json.dumps(
            {
                "settings": {"llc_label": "Studio LLC"},
                "categories": [
                    {"name": "Coffee & Tea", "entity_scope": "personal", "color": "#8f510c", "slug": "coffee"}
                ],
                "rules": [
                    {"pattern": "blue bottle", "category_slug": "coffee", "clean_merchant": "Blue Bottle"}
                ],
            }
        ),
        encoding="utf-8",
    )
    dry = apply_app_config(fake_root, "spending", sp_cfg, user_email="admin@example.com", dry_run=True)
    assert dry["ok"] is True
    assert dry["status"] == "dry_run"
    assert not (fake_root / "apps" / "spending-tracker" / "data" / "spending.db").exists()

    res1 = apply_app_config(fake_root, "spending", sp_cfg, user_email="admin@example.com")
    assert res1["ok"] is True
    assert res1["applied"]["settings"]["updated"] == 1
    assert res1["applied"]["categories"]["created"] == 1
    assert res1["applied"]["rules"]["upserted"] == 1

    res2 = apply_app_config(fake_root, "spending", sp_cfg, user_email="admin@example.com")
    assert res2["ok"] is True
    assert res2["applied"]["categories"]["updated"] == 1
    assert res2["applied"]["categories"]["created"] == 0

    # Health: habits + protocols
    hl_cfg = tmp_path / "health_cfg.json"
    hl_cfg.write_text(
        json.dumps(
            {
                "habits": [{"title": "Morning Walk", "rule_text": "20m sunlight walk", "target_metric": "energy"}],
                "protocols": [{"title": "Sleep Wind-Down", "category": "sleep", "body_md": "Dim lights at 9pm"}],
            }
        ),
        encoding="utf-8",
    )
    hl_res = apply_app_config(fake_root, "health", hl_cfg, user_email="admin@example.com")
    assert hl_res["ok"] is True
    assert hl_res["applied"]["habits"]["created"] == 1
    assert hl_res["applied"]["protocols"]["created"] == 1

    # Focus: tags + ideas
    fc_cfg = tmp_path / "focus_cfg.json"
    fc_cfg.write_text(
        json.dumps(
            {
                "tags": [{"label": "Deep Work", "category": "work"}],
                "ideas": [{"title": "Phone in other room", "rule_text": "No phone for first 90m"}],
            }
        ),
        encoding="utf-8",
    )
    fc_res = apply_app_config(fake_root, "focus", fc_cfg, user_email="admin@example.com")
    assert fc_res["ok"] is True
    assert fc_res["applied"]["tags"]["upserted"] == 1
    assert fc_res["applied"]["ideas"]["created"] == 1

    # Giving: causes + settings
    gv_cfg = tmp_path / "giving_cfg.json"
    gv_cfg.write_text(
        json.dumps(
            {
                "settings": {"annual_giving_target_usd": 5000},
                "causes": [{"name": "Global Health", "target_pct": 60.0, "color": "#4a6318"}],
            }
        ),
        encoding="utf-8",
    )
    gv_res = apply_app_config(fake_root, "giving", gv_cfg, user_email="admin@example.com")
    assert gv_res["ok"] is True
    assert gv_res["applied"]["causes"]["created"] == 1
    assert gv_res["applied"]["settings"]["updated"] == 1


def test_inspect_csv_blocks_details_merchant_leak_and_disambiguates_dmy_dates(tmp_path: Path) -> None:
    # 1. Bank CSV where "Details" IS the merchant description (no separate Description/Merchant/Payee column)
    uk_csv = tmp_path / "uk_bank.csv"
    uk_csv.write_text(
        "Date,Details,Amount\n"
        "31/12/2025,DR SMITH PRIVATE CLINIC,-120.00\n"
        "05/12/2025,SECRET PAYROLL ACME LTD,4500.00\n",
        encoding="utf-8",
    )
    rep_uk = inspect_csv_structure(uk_csv)
    assert rep_uk["ok"] is True
    assert rep_uk["detected_date_formats"] == {"DD/MM/YYYY": 2}
    assert "details" not in rep_uk["enum_column_values"]
    dumped_uk = json.dumps(rep_uk)
    assert "DR SMITH PRIVATE CLINIC" not in dumped_uk
    assert "SECRET PAYROLL ACME LTD" not in dumped_uk

    # 2. Chase Checking CSV where "Details" is low-cardinality DEBIT/CREDIT alongside distinct "Description"
    chase_chk = tmp_path / "chase_checking.csv"
    chase_chk.write_text(
        "Details,Posting Date,Description,Amount,Type\n"
        "DEBIT,12/28/2025,PRIVATE COFFEE HOUSE,-8.50,ACH_DEBIT\n"
        "CREDIT,12/05/2025,EMPLOYER PAYROLL,3000.00,ACH_CREDIT\n",
        encoding="utf-8",
    )
    rep_chk = inspect_csv_structure(chase_chk)
    assert rep_chk["ok"] is True
    assert rep_chk["detected_date_formats"] == {"MM/DD/YYYY": 2}
    assert rep_chk["enum_column_values"]["details"] == ["CREDIT", "DEBIT"]
    assert "PRIVATE COFFEE HOUSE" not in json.dumps(rep_chk)
    assert "EMPLOYER PAYROLL" not in json.dumps(rep_chk)
