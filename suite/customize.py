"""Privacy-safe CSV structural inspection and custom parser hook verification."""

from __future__ import annotations

import csv
import io
import json
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

_DATE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("YYYY-MM-DD", re.compile(r"^\d{4}-\d{2}-\d{2}$")),
    ("MM/DD/YYYY", re.compile(r"^\d{1,2}/\d{1,2}/\d{4}$")),
    ("MM/DD/YY", re.compile(r"^\d{1,2}/\d{1,2}/\d{2}$")),
    ("MM-DD-YYYY", re.compile(r"^\d{1,2}-\d{1,2}-\d{4}$")),
    ("YYYY/MM/DD", re.compile(r"^\d{4}/\d{1,2}/\d{1,2}$")),
)

_ENUM_HEADER_HINTS = frozenset(
    {"type", "status", "action", "details", "category", "transaction type", "account type"}
)
_NUMERIC_RE = re.compile(r"^\(?[+-]?\$?\s*[\d,]+(?:\.\d+)?\)?$")


def _norm_header(h: str | None) -> str:
    return re.sub(r"\s+", " ", str(h or "").lstrip("\ufeff").strip().lower())


def _detect_spending_dialect(cols: set[str]) -> str:
    if {"transaction date", "post date", "description", "amount"}.issubset(cols):
        return "chase_credit_card"
    if {"details", "posting date", "description", "amount"}.issubset(cols):
        return "chase_checking"
    if {"posting date", "description", "debit", "credit"}.issubset(cols):
        return "chase_checking"
    if {"date", "description", "withdrawal", "deposit"}.issubset(cols):
        return "schwab_checking"
    if {"date", "action", "description", "amount"}.issubset(cols) and (
        "symbol" in cols or "fees & comm" in cols
    ):
        return "schwab_brokerage_cash"
    has_date = bool(cols & {"date", "tx date", "transaction date", "posting date", "post date"})
    has_desc = bool(cols & {"description", "merchant", "payee", "name", "memo", "details"})
    has_amt = (
        ("amount" in cols)
        or {"debit", "credit"}.issubset(cols)
        or {"withdrawal", "deposit"}.issubset(cols)
    )
    if has_date and has_desc and has_amt:
        return "generic_csv"
    return "unrecognized"


def _detect_giving_dialect(cols: set[str]) -> str:
    has_grant_org = bool(
        cols
        & {
            "charity name",
            "charity",
            "grantee",
            "grantee name",
            "grantee organization",
            "grantee organization name",
            "organization",
            "organization name",
            "recipient",
            "recipient name",
        }
    )
    has_grant_date = bool(
        cols
        & {
            "requested date",
            "date recommended",
            "grant date",
            "paid date",
            "date paid",
            "recommendation date",
            "date",
        }
    )
    has_grant_amt = bool(cols & {"amount", "grant amount", "total amount"})
    if has_grant_org and has_grant_date and has_grant_amt and "fair market value" not in cols:
        return "schwab_daf_grants"
    if "fair market value" in cols or (
        bool(cols & {"contribution date", "date received", "requested date", "date"})
        and bool(cols & {"asset source", "contribution type", "asset description", "asset type"})
        and bool(cols & {"fair market value", "amount", "value", "contribution amount"})
    ):
        return "schwab_daf_contributions"
    if bool(cols & {"symbol", "pool", "investment pool"}) and bool(
        cols & {"mkt val (market value)", "market value", "current value", "total value"}
    ):
        return "schwab_daf_positions"
    if {"date", "action", "description"}.issubset(cols) and ("symbol" in cols or "quantity" in cols):
        return "schwab_brokerage_daf_transfers"
    return "unrecognized"


def _detect_portfolio_match(cols: set[str]) -> bool:
    has_sym = bool(cols & {"symbol", "ticker", "cusip", "security"})
    has_val = bool(
        cols
        & {
            "current value",
            "market value",
            "total value",
            "value",
            "mkt val (market value)",
            "quantity",
            "shares",
        }
    )
    return has_sym and has_val


def _parse_sign(raw: str) -> str | None:
    s = raw.strip()
    if not s or not _NUMERIC_RE.match(s):
        return None
    if s.startswith("(") and s.endswith(")"):
        return "negative_parens"
    if s.startswith("-"):
        return "negative"
    cleaned = re.sub(r"[^0-9.]", "", s)
    try:
        val = float(cleaned)
    except ValueError:
        return None
    if val == 0:
        return "zero"
    return "positive"


def inspect_csv_structure(csv_path: Path, *, max_scan_rows: int = 500) -> dict[str, Any]:
    """Inspect a local CSV file and return ONLY structural metadata (zero PII or financial rows).

    Never emits merchant names, descriptions, account numbers, tickers, or dollar figures.
    """
    if not csv_path.is_file():
        raise FileNotFoundError(f"CSV file not found: {csv_path}")

    raw_bytes = csv_path.read_bytes()
    has_bom = raw_bytes.startswith(b"\xef\xbb\xbf")
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    reader = csv.reader(io.StringIO(text))
    all_rows = [r for r in reader if any(str(c or "").strip() for c in r)]
    if not all_rows:
        return {"ok": False, "error": "CSV file is empty."}

    # Locate the first plausible header row in the first 15 lines
    header_idx = 0
    best_score = -1
    header_keywords = {
        "date",
        "transaction date",
        "post date",
        "posting date",
        "description",
        "merchant",
        "payee",
        "amount",
        "debit",
        "credit",
        "withdrawal",
        "deposit",
        "symbol",
        "ticker",
        "quantity",
        "shares",
        "market value",
        "current value",
        "action",
        "category",
        "requested date",
        "charity name",
        "fair market value",
        "asset source",
        "asset description",
        "mkt val (market value)",
    }
    for idx, row in enumerate(all_rows[:15]):
        norm_cells = [_norm_header(c) for c in row if str(c or "").strip()]
        if len(norm_cells) < 2:
            continue
        score = sum(1 for c in norm_cells if c in header_keywords)
        if score > best_score:
            best_score = score
            header_idx = idx

    raw_headers = [str(c or "").strip() for c in all_rows[header_idx]]
    norm_headers = [_norm_header(c) for c in raw_headers]
    cols_set = {h for h in norm_headers if h}
    data_rows = all_rows[header_idx + 1 :]
    sampled = data_rows[:max_scan_rows]

    trailing_comma_rows = sum(1 for r in sampled if len(r) > len(raw_headers))
    date_formats: Counter[str] = Counter()
    amount_columns: dict[str, dict[str, int]] = {}
    enum_samples: dict[str, list[str]] = {}

    for col_i, h in enumerate(norm_headers):
        if not h:
            continue
        values = [r[col_i].strip() for r in sampled if col_i < len(r) and r[col_i].strip()]
        if not values:
            continue

        # Date format detection
        if "date" in h:
            for v in values:
                matched = False
                for fmt_name, rx in _DATE_PATTERNS:
                    if rx.match(v):
                        date_formats[fmt_name] += 1
                        matched = True
                        break
                if not matched:
                    date_formats["other"] += 1

        # Amount sign/shape detection (counts only — never values!)
        if any(tok in h for tok in ("amount", "debit", "credit", "withdrawal", "deposit", "value", "price", "fee")):
            sign_counts: Counter[str] = Counter()
            for v in values:
                sig = _parse_sign(v)
                if sig:
                    sign_counts[sig] += 1
            if sign_counts:
                amount_columns[h] = dict(sign_counts)

        # Low-cardinality safe enum columns ONLY (e.g., Status, Type, Action, Category)
        if h in _ENUM_HEADER_HINTS:
            distinct = sorted({v[:40] for v in values if len(v) <= 40 and not re.search(r"\d{4,}", v)})
            if 1 <= len(distinct) <= 25:
                enum_samples[h] = distinct

    if {"debit", "credit"}.issubset(cols_set):
        amount_layout = "split_debit_credit"
    elif {"withdrawal", "deposit"}.issubset(cols_set):
        amount_layout = "split_withdrawal_deposit"
    elif "amount" in cols_set:
        amount_layout = "single_signed"
    else:
        amount_layout = "other"

    spending_dialect = _detect_spending_dialect(cols_set)
    portfolio_match = _detect_portfolio_match(cols_set)
    giving_dialect = _detect_giving_dialect(cols_set)

    return {
        "ok": True,
        "has_utf8_bom": has_bom,
        "preamble_row_count": header_idx,
        "header_row_index": header_idx,
        "total_data_rows": len(data_rows),
        "column_count": len(raw_headers),
        "headers": raw_headers,
        "normalized_headers": norm_headers,
        "trailing_comma_rows": trailing_comma_rows,
        "detected_date_formats": dict(date_formats),
        "amount_layout": amount_layout,
        "amount_column_sign_counts": amount_columns,
        "enum_column_values": enum_samples,
        "builtin_matches": {
            "spending_tracker": spending_dialect,
            "portfolio_planner_csv_like": portfolio_match,
            "giving_planner": giving_dialect,
        },
        "needs_custom_spending_parser": spending_dialect in {"generic_csv", "unrecognized"},
    }


_HOOK_VALIDATOR_SCRIPT = r"""
import contextlib
import importlib.util
import io
import json
import re
import sys
from pathlib import Path

key = sys.argv[1]
app_dir = sys.argv[2]
hook_path = Path(sys.argv[3])
allowed_exports = json.loads(sys.argv[4])

sys.path.insert(0, app_dir)


def _validate_dialects(export_name, dialects):
    if not isinstance(dialects, (list, tuple)):
        raise TypeError(f"{export_name} must be a list/tuple of dialect dicts.")
    for idx, entry in enumerate(dialects):
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("name"), str)
            or not entry["name"].strip()
            or not callable(entry.get("match"))
            or not callable(entry.get("parse_row"))
        ):
            raise TypeError(
                f"Each {export_name} entry (index {idx}) needs a non-empty 'name', callable 'match', and callable 'parse_row'."
            )
    return len(dialects)


def _validate_regex(export_name, label, item):
    if isinstance(item, re.Pattern):
        return
    if isinstance(item, str):
        if not item:
            raise ValueError(f"{export_name}{label} must not be an empty regex string.")
        try:
            re.compile(item)
        except re.error as exc:
            raise ValueError(f"{export_name}{label} has invalid regex {item!r}: {exc}") from exc
        return
    raise TypeError(
        f"{export_name}{label} must be a regex string or compiled re.Pattern, got {type(item).__name__}."
    )


def _validate_regex_list(export_name, items):
    if not isinstance(items, (list, tuple)):
        raise TypeError(f"{export_name} must be a list/tuple of regex strings or compiled re.Pattern objects.")
    for idx, item in enumerate(items):
        _validate_regex(export_name, f"[{idx}]", item)
    return len(items)


def _validate_merchant_hints(hints):
    if not isinstance(hints, dict):
        raise TypeError("CUSTOM_MERCHANT_HINTS must be a dict mapping 'personal' and/or 'llc' to lists of (pattern, category_slug) pairs.")
    valid_scopes = {"personal", "llc"}
    unknown_scopes = [k for k in hints if k not in valid_scopes]
    if unknown_scopes:
        raise ValueError(
            f"CUSTOM_MERCHANT_HINTS has unsupported scope key(s): {', '.join(repr(k) for k in unknown_scopes)} (expected 'personal' and/or 'llc')."
        )
    count = 0
    for scope, entries in hints.items():
        if not isinstance(entries, (list, tuple)):
            raise TypeError(f"CUSTOM_MERCHANT_HINTS[{scope!r}] must be a list/tuple of (pattern, category_slug) pairs.")
        for idx, pair in enumerate(entries):
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise TypeError(
                    f"CUSTOM_MERCHANT_HINTS[{scope!r}][{idx}] must be a (pattern, category_slug) 2-tuple."
                )
            pat, slug = pair
            _validate_regex("CUSTOM_MERCHANT_HINTS", f"[{scope!r}][{idx}][0]", pat)
            if not isinstance(slug, str) or not slug.strip():
                raise TypeError(
                    f"CUSTOM_MERCHANT_HINTS[{scope!r}][{idx}][1] must be a non-empty category slug string."
                )
            count += 1
    return count


real_stdout = sys.stdout
try:
    spec = importlib.util.spec_from_file_location(f"toolbox_custom_{key}", hook_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Could not build import spec.")
    mod = importlib.util.module_from_spec(spec)
    with contextlib.redirect_stdout(io.StringIO()):
        spec.loader.exec_module(mod)

    found_exports = [name for name in allowed_exports if hasattr(mod, name)]
    csv_dialects_count = None
    giving_dialects_count = None
    broker_parsers_count = None

    if hasattr(mod, "CUSTOM_CSV_DIALECTS"):
        csv_dialects_count = _validate_dialects("CUSTOM_CSV_DIALECTS", mod.CUSTOM_CSV_DIALECTS)
    if hasattr(mod, "CUSTOM_GIVING_DIALECTS"):
        giving_dialects_count = _validate_dialects("CUSTOM_GIVING_DIALECTS", mod.CUSTOM_GIVING_DIALECTS)
    if hasattr(mod, "CUSTOM_BROKER_CSV_PARSERS"):
        parsers = mod.CUSTOM_BROKER_CSV_PARSERS
        if not isinstance(parsers, (list, tuple)) or not all(callable(fn) for fn in parsers):
            raise TypeError("CUSTOM_BROKER_CSV_PARSERS must be a list/tuple of callables.")
        broker_parsers_count = len(parsers)
    if hasattr(mod, "CUSTOM_TRANSFER_PATTERNS"):
        _validate_regex_list("CUSTOM_TRANSFER_PATTERNS", mod.CUSTOM_TRANSFER_PATTERNS)
    if hasattr(mod, "CUSTOM_NOISE_PREFIXES"):
        _validate_regex_list("CUSTOM_NOISE_PREFIXES", mod.CUSTOM_NOISE_PREFIXES)
    if hasattr(mod, "CUSTOM_MERCHANT_HINTS"):
        _validate_merchant_hints(mod.CUSTOM_MERCHANT_HINTS)

    if key == "giving":
        parser_count = (
            giving_dialects_count
            if giving_dialects_count
            else (csv_dialects_count or 0)
        )
    elif key == "portfolio":
        parser_count = broker_parsers_count or 0
    else:
        parser_count = csv_dialects_count or 0

    result = {
        "status": "ok",
        "path": str(hook_path),
        "exports": found_exports,
        "parser_count": parser_count,
    }
except Exception as exc:  # noqa: BLE001
    result = {
        "status": "error",
        "path": str(hook_path),
        "error": str(exc),
    }

real_stdout.write(json.dumps(result))
"""


def _resolve_hook_python(app_dir: Path) -> str:
    """Return the app's virtualenv Python when present, falling back to sys.executable."""
    venv_python = app_dir / ".venv" / "bin" / "python"
    if venv_python.is_file():
        return str(venv_python)
    return sys.executable


def validate_custom_hooks(
    root_dir: Path,
    *,
    app_key: str | None = None,
    apps: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Validate optional drop-in custom parser modules under apps/*/data/."""
    root = root_dir.resolve()
    targets: list[tuple[str, Path, Path, tuple[str, ...]]] = [
        (
            "spending",
            root / "apps" / "spending-tracker",
            root / "apps" / "spending-tracker" / "data" / "custom_parsers.py",
            ("CUSTOM_CSV_DIALECTS", "CUSTOM_TRANSFER_PATTERNS", "CUSTOM_MERCHANT_HINTS", "CUSTOM_NOISE_PREFIXES"),
        ),
        (
            "portfolio",
            root / "apps" / "portfolio-planner",
            root / "apps" / "portfolio-planner" / "data" / "custom_broker_parsers.py",
            ("CUSTOM_BROKER_CSV_PARSERS",),
        ),
        (
            "giving",
            root / "apps" / "giving-planner",
            root / "apps" / "giving-planner" / "data" / "custom_parsers.py",
            ("CUSTOM_GIVING_DIALECTS", "CUSTOM_CSV_DIALECTS"),
        ),
    ]

    requested: list[str] = []
    if app_key:
        for part in str(app_key).split(","):
            norm = part.strip().lower()
            if norm and norm not in requested:
                requested.append(norm)
    if apps:
        for item in apps:
            for part in str(item).split(","):
                norm = part.strip().lower()
                if norm and norm not in requested:
                    requested.append(norm)

    if requested:
        by_key = {t[0]: t for t in targets}
        unknown = [k for k in requested if k not in by_key]
        if unknown:
            valid = ", ".join(by_key.keys())
            raise ValueError(
                f"Unknown or non-hook app key(s): {', '.join(unknown)} (supported: {valid})"
            )
        targets = [by_key[k] for k in requested]

    results: dict[str, Any] = {}
    all_ok = True
    for key, app_dir, hook_path, allowed_exports in targets:
        if not hook_path.is_file():
            results[key] = {"status": "absent", "path": str(hook_path), "exports": []}
            continue

        python_exe = _resolve_hook_python(app_dir)
        cwd = str(app_dir) if app_dir.is_dir() else str(hook_path.parent)
        try:
            proc = subprocess.run(
                [
                    python_exe,
                    "-c",
                    _HOOK_VALIDATOR_SCRIPT,
                    key,
                    str(app_dir),
                    str(hook_path),
                    json.dumps(list(allowed_exports)),
                ],
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            parsed = json.loads(proc.stdout) if proc.stdout.strip() else None
            if not isinstance(parsed, dict) or "status" not in parsed:
                err = (proc.stderr or proc.stdout or f"Hook validator exited with code {proc.returncode}").strip()
                all_ok = False
                results[key] = {
                    "status": "error",
                    "path": str(hook_path),
                    "error": err,
                    "python": python_exe,
                }
                continue
            parsed["python"] = python_exe
            results[key] = parsed
            if parsed.get("status") != "ok":
                all_ok = False
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            all_ok = False
            results[key] = {
                "status": "error",
                "path": str(hook_path),
                "error": str(exc),
                "python": python_exe,
            }

    return {"ok": all_ok, "status": "ok" if all_ok else "error", "hooks": results}
