"""Privacy-safe CSV structural inspection, parser scaffolding, dry-run, hook validation, and config apply."""

from __future__ import annotations

import csv
import io
import json
import os
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from suite.envfile import parse_env_file

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_YMD_SLASH_RE = re.compile(r"^\d{4}/\d{1,2}/\d{1,2}$")
_SLASH_4Y_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_SLASH_2Y_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{2})$")
_DASH_4Y_RE = re.compile(r"^(\d{1,2})-(\d{1,2})-(\d{4})$")

_ENUM_HEADER_HINTS = frozenset(
    {"type", "status", "action", "category", "transaction type", "account type"}
)
_DISTINCT_DESC_HEADERS = frozenset({"description", "merchant", "payee"})
_NUMERIC_RE = re.compile(r"^\(?[+-]?\$?\s*[\d,]+(?:\.\d+)?\)?$")
_HEADER_SCAN_LIMIT = 60

_APP_DIR_MAP: dict[str, str] = {
    "spending": "spending-tracker",
    "portfolio": "portfolio-planner",
    "giving": "giving-planner",
    "health": "health-tracker",
    "habits": "habits",
}

_HOOK_TARGETS_META: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "spending": (
        "spending-tracker",
        "custom_parsers.py",
        ("CUSTOM_CSV_DIALECTS", "CUSTOM_TRANSFER_PATTERNS", "CUSTOM_MERCHANT_HINTS", "CUSTOM_NOISE_PREFIXES"),
    ),
    "portfolio": (
        "portfolio-planner",
        "custom_broker_parsers.py",
        ("CUSTOM_BROKER_CSV_PARSERS",),
    ),
    "giving": (
        "giving-planner",
        "custom_parsers.py",
        ("CUSTOM_GIVING_DIALECTS", "CUSTOM_CSV_DIALECTS"),
    ),
}

_FORBIDDEN_CONFIG_SECRET_MARKERS = (
    "SECRET",
    "PASSWORD",
    "PASSWD",
    "API_KEY",
    "APIKEY",
    "TOKEN",
    "CREDENTIAL",
    "PRIVATE_KEY",
    "DSN",
    "CLIENT_ID",
)
_RAW_CRED_RE = re.compile(r"AIza[0-9A-Za-z_-]{20,}|GOCSPX-[0-9A-Za-z_-]{10,}|-----BEGIN .*PRIVATE KEY-----")

_HEADER_KEYWORDS = frozenset(
    {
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
        "grant date",
        "organization",
        "organization name",
        "grantee",
        "price",
        "cost basis",
    }
)


def _norm_header(h: str | None) -> str:
    return re.sub(r"\s+", " ", str(h or "").lstrip("\ufeff").strip().lower())


def _detect_csv_delimiter(text: str) -> str:
    """Detect CSV delimiter among ',', ';', '\\t' using csv.Sniffer with consistent-column fallback."""
    non_empty = [ln for ln in text.splitlines() if ln.strip()][:40]
    if not non_empty:
        return ","
    sample = "\n".join(non_empty)[:16384]

    # Prefer lines that look multi-column (ignoring single-cell preamble banners)
    def _modal_width(delim: str) -> tuple[int, int]:
        counts: Counter[int] = Counter()
        for ln in non_empty:
            try:
                row = next(csv.reader([ln], delimiter=delim))
            except csv.Error:
                continue
            if len(row) > 1:
                counts[len(row)] += 1
        if not counts:
            return (0, 0)
        width, freq = counts.most_common(1)[0]
        return (freq, width)

    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        cand = dialect.delimiter
        if cand in {",", ";", "\t"}:
            freq, width = _modal_width(cand)
            if freq >= 1 and width >= 2:
                return cand
    except csv.Error:
        pass

    best_delim = ","
    best_score = (-1, -1)
    for delim in (",", ";", "\t"):
        score = _modal_width(delim)
        if score > best_score:
            best_score = score
            best_delim = delim
    return best_delim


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


def _classify_ambiguous_date_group(
    pairs: Sequence[tuple[int, int]],
    *,
    md_label: str,
    dm_label: str,
) -> Counter[str]:
    counts: Counter[str] = Counter()
    if not pairs:
        return counts
    any_first_gt_12 = any(a > 12 for a, _ in pairs)
    any_second_gt_12 = any(b > 12 for _, b in pairs)
    if any_first_gt_12 and not any_second_gt_12:
        counts[dm_label] += len(pairs)
    elif any_second_gt_12 and not any_first_gt_12:
        counts[md_label] += len(pairs)
    elif not any_first_gt_12 and not any_second_gt_12:
        # Preserve MM/DD default when all numeric date components are <= 12
        counts[md_label] += len(pairs)
    else:
        for a, b in pairs:
            if a > 12 and b <= 12:
                counts[dm_label] += 1
            else:
                counts[md_label] += 1
    return counts


def _classify_date_column(values: Sequence[str]) -> Counter[str]:
    counts: Counter[str] = Counter()
    slash_4y: list[tuple[int, int]] = []
    slash_2y: list[tuple[int, int]] = []
    dash_4y: list[tuple[int, int]] = []

    for v in values:
        if _ISO_DATE_RE.match(v):
            counts["YYYY-MM-DD"] += 1
            continue
        if _YMD_SLASH_RE.match(v):
            counts["YYYY/MM/DD"] += 1
            continue
        m_s4 = _SLASH_4Y_RE.match(v)
        if m_s4:
            slash_4y.append((int(m_s4.group(1)), int(m_s4.group(2))))
            continue
        m_s2 = _SLASH_2Y_RE.match(v)
        if m_s2:
            slash_2y.append((int(m_s2.group(1)), int(m_s2.group(2))))
            continue
        m_d4 = _DASH_4Y_RE.match(v)
        if m_d4:
            dash_4y.append((int(m_d4.group(1)), int(m_d4.group(2))))
            continue
        counts["other"] += 1

    counts.update(_classify_ambiguous_date_group(slash_4y, md_label="MM/DD/YYYY", dm_label="DD/MM/YYYY"))
    counts.update(_classify_ambiguous_date_group(slash_2y, md_label="MM/DD/YY", dm_label="DD/MM/YY"))
    counts.update(_classify_ambiguous_date_group(dash_4y, md_label="MM-DD-YYYY", dm_label="DD-MM-YYYY"))
    return counts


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


_CUSTOM_MATCH_PROBE_SCRIPT = r"""
import contextlib
import importlib.util
import io
import json
import sys
from pathlib import Path

key = sys.argv[1]
app_dir = sys.argv[2]
hook_path = Path(sys.argv[3])
cols = set(json.loads(sys.argv[4]))

sys.path.insert(0, app_dir)
real_stdout = sys.stdout
out = {"matched": None, "count": 0}
try:
    spec = importlib.util.spec_from_file_location(f"toolbox_probe_{key}", hook_path)
    if spec and spec.loader:
        mod = importlib.util.module_from_spec(spec)
        with contextlib.redirect_stdout(io.StringIO()):
            spec.loader.exec_module(mod)
        if key == "portfolio":
            if importlib.util.find_spec("pypdf") is None:
                import types
                _stub = types.ModuleType("pypdf")
                _stub.PdfReader = None
                sys.modules["pypdf"] = _stub
            parsers = getattr(mod, "CUSTOM_BROKER_CSV_PARSERS", ()) or ()
            if isinstance(parsers, (list, tuple)):
                out["count"] = sum(1 for fn in parsers if callable(fn))
        else:
            raw_dialects = (
                getattr(mod, "CUSTOM_GIVING_DIALECTS", None)
                if key == "giving"
                else getattr(mod, "CUSTOM_CSV_DIALECTS", None)
            )
            if raw_dialects is None and key == "giving":
                raw_dialects = getattr(mod, "CUSTOM_CSV_DIALECTS", ()) or ()
            if isinstance(raw_dialects, (list, tuple)):
                out["count"] = len(raw_dialects)
                for d in raw_dialects:
                    if isinstance(d, dict) and callable(d.get("match")):
                        try:
                            if d["match"](cols):
                                out["matched"] = str(d.get("name") or "custom")
                                break
                        except Exception:
                            continue
except Exception:
    pass

real_stdout.write(json.dumps(out))
"""


def _probe_installed_custom_hooks(root_dir: Path | None, cols_set: set[str]) -> dict[str, Any]:
    """Safely check installed data/custom_*.py hooks against normalized column headers ONLY."""
    result: dict[str, Any] = {
        "spending": None,
        "giving": None,
        "portfolio_parsers_count": 0,
    }
    if root_dir is None:
        return result
    root = root_dir.resolve()
    cols_json = json.dumps(sorted(cols_set))

    for key, (dir_name, hook_filename, _) in _HOOK_TARGETS_META.items():
        app_dir = root / "apps" / dir_name
        hook_path = app_dir / "data" / hook_filename
        if not hook_path.is_file():
            continue
        python_exe = _resolve_hook_python(app_dir)
        cwd = str(app_dir) if app_dir.is_dir() else str(hook_path.parent)
        try:
            proc = subprocess.run(
                [python_exe, "-c", _CUSTOM_MATCH_PROBE_SCRIPT, key, str(app_dir), str(hook_path), cols_json],
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            parsed = json.loads(proc.stdout) if proc.stdout.strip() else {}
            if isinstance(parsed, dict):
                if key == "portfolio":
                    result["portfolio_parsers_count"] = int(parsed.get("count") or 0)
                else:
                    result[key] = parsed.get("matched")
        except (OSError, subprocess.SubprocessError, ValueError):
            continue
    return result


def inspect_csv_structure(
    csv_path: Path,
    *,
    max_scan_rows: int = 500,
    root_dir: Path | None = None,
) -> dict[str, Any]:
    """Inspect a local CSV file and return ONLY structural metadata (zero PII or financial rows).

    Supports ',', ';', and '\\t' delimiters via csv.Sniffer, scans up to 60 rows for
    preamble/multi-section headers, checks installed custom hooks when ``root_dir`` is given,
    and never emits merchant names, descriptions, account numbers, tickers, or dollar figures.
    """
    if not csv_path.is_file():
        raise FileNotFoundError(f"CSV file not found: {csv_path}")

    raw_bytes = csv_path.read_bytes()
    has_bom = raw_bytes.startswith(b"\xef\xbb\xbf")
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    delimiter = _detect_csv_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    all_rows = [r for r in reader if any(str(c or "").strip() for c in r)]
    if not all_rows:
        return {"ok": False, "error": "CSV file is empty."}

    # Scan up to 60 rows to support long preambles and multi-section CSV exports
    header_idx = 0
    best_score = -1
    header_candidates: list[dict[str, Any]] = []
    for idx, row in enumerate(all_rows[:_HEADER_SCAN_LIMIT]):
        norm_cells = [_norm_header(c) for c in row if str(c or "").strip()]
        if len(norm_cells) < 2:
            continue
        score = sum(1 for c in norm_cells if c in _HEADER_KEYWORDS)
        if score >= 2:
            header_candidates.append(
                {
                    "row_index": idx,
                    "column_count": len(row),
                    "headers": [str(c or "").strip() for c in row],
                }
            )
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

        # Date format detection (with column-level MM/DD vs DD/MM disambiguation)
        if "date" in h:
            date_formats.update(_classify_date_column(values))

        # Amount sign/shape detection (counts only — never values!)
        if any(
            tok in h
            for tok in ("amount", "debit", "credit", "withdrawal", "deposit", "value", "price", "fee")
        ):
            sign_counts: Counter[str] = Counter()
            for v in values:
                sig = _parse_sign(v)
                if sig:
                    sign_counts[sig] += 1
            if sign_counts:
                amount_columns[h] = dict(sign_counts)

        # Low-cardinality safe enum columns ONLY (e.g., Status, Type, Action, Category;
        # treat "details" as enum ONLY when a distinct description/merchant/payee column exists).
        is_safe_enum = h in _ENUM_HEADER_HINTS or (
            h == "details" and bool(cols_set & _DISTINCT_DESC_HEADERS)
        )
        if is_safe_enum:
            distinct = sorted(
                {v[:40] for v in values if len(v) <= 40 and not re.search(r"\d{4,}", v)}
            )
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
    installed_custom = _probe_installed_custom_hooks(root_dir, cols_set)

    needs_custom_spending = spending_dialect in {"generic_csv", "unrecognized"} and not bool(
        installed_custom["spending"]
    )
    needs_custom_portfolio = (not portfolio_match) and installed_custom["portfolio_parsers_count"] == 0
    needs_custom_giving = giving_dialect == "unrecognized" and not bool(installed_custom["giving"])

    return {
        "ok": True,
        "has_utf8_bom": has_bom,
        "delimiter": delimiter,
        "preamble_row_count": header_idx,
        "header_row_index": header_idx,
        "multi_section": len(header_candidates) > 1,
        "header_row_candidates": header_candidates,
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
        "installed_custom_matches": installed_custom,
        "needs_custom_spending_parser": needs_custom_spending,
        "needs_custom_portfolio_parser": needs_custom_portfolio,
        "needs_custom_giving_parser": needs_custom_giving,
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
    if key == "portfolio" and importlib.util.find_spec("pypdf") is None:
        import types
        _stub = types.ModuleType("pypdf")
        _stub.PdfReader = None
        sys.modules["pypdf"] = _stub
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


def _subprocess_env_with_core(root: Path, app_dir: Path) -> dict[str, str]:
    env = dict(os.environ)
    parts = [str(app_dir)]
    for core_cand in (
        root / "packages" / "toolbox-core",
        Path(__file__).resolve().parents[1] / "packages" / "toolbox-core",
    ):
        if core_cand.is_dir():
            cand_str = str(core_cand.resolve())
            if cand_str not in parts:
                parts.append(cand_str)
    if env.get("PYTHONPATH"):
        for raw_entry in env["PYTHONPATH"].split(os.pathsep):
            if not raw_entry:
                continue
            resolved = str(Path(raw_entry).resolve())
            if resolved not in parts:
                parts.append(resolved)
    env["PYTHONPATH"] = os.pathsep.join(parts)
    return env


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
            key,
            root / "apps" / dir_name,
            root / "apps" / dir_name / "data" / hook_file,
            exports,
        )
        for key, (dir_name, hook_file, exports) in _HOOK_TARGETS_META.items()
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
                env=_subprocess_env_with_core(root, app_dir),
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


# ── Privacy-Safe Parser Dry-Run ──────────────────────────────────────────────

_DRY_RUN_SCRIPT = r"""
import contextlib
import io
import json
import re
import sys
from pathlib import Path

app_key = sys.argv[1]
app_dir = sys.argv[2]
csv_path = Path(sys.argv[3])
sys.path.insert(0, app_dir)
real_stdout = sys.stdout

ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _safe_error(msg):
    s = str(msg or "")
    s = re.sub(r"\$?\s*[\d,]+(?:\.\d+)?", "<num>", s)
    return s[:240]


def _date_range(dates):
    valid = sorted(d for d in dates if isinstance(d, str) and ISO_DATE_RE.match(d))
    if not valid:
        return None
    return {"min": valid[0], "max": valid[-1]}


try:
    raw_bytes = csv_path.read_bytes()
    csv_text = raw_bytes.decode("utf-8-sig", errors="replace")

    with contextlib.redirect_stdout(io.StringIO()):
        if app_key == "spending":
            from app.parsers import get_custom_hook_errors, parse_transactions_csv

            parsed = parse_transactions_csv(
                csv_text,
                account={"id": "dry_run", "entity_scope": "personal", "account_type": "checking"},
                categories=[],
                rules=[],
            )
            rows = parsed.get("parsed_rows") or []
            debit_count = sum(1 for r in rows if float(r.get("amount_usd") or 0.0) < 0)
            credit_count = sum(1 for r in rows if float(r.get("amount_usd") or 0.0) > 0)
            dates = [str(r.get("tx_date") or "") for r in rows]
            errors = [_safe_error(e) for e in (get_custom_hook_errors() or ())]
            out = {
                "ok": True,
                "status": "ok",
                "app": "spending",
                "dialect": str(parsed.get("detected_format") or "unknown"),
                "row_count": len(rows),
                "rows_total": int(parsed.get("rows_total") or len(rows)),
                "date_range": _date_range(dates),
                "debit_count": debit_count,
                "credit_count": credit_count,
                "holdings_count": 0,
                "skipped_rows": int(parsed.get("rows_skipped") or 0),
                "errors": errors,
            }
        elif app_key == "portfolio":
            import importlib.util
            import types

            if importlib.util.find_spec("pypdf") is None:
                _stub = types.ModuleType("pypdf")
                _stub.PdfReader = None
                sys.modules["pypdf"] = _stub
            from app.privacy import get_custom_hook_errors, parse_csv_statement

            parsed = parse_csv_statement(raw_bytes, filename=csv_path.name)
            accounts = parsed.get("accounts") or []
            holdings_count = sum(len(a.get("holdings") or []) for a in accounts)
            cash_count = sum(
                1 for a in accounts for h in (a.get("holdings") or []) if h.get("is_cash")
            )
            dates = [str(a.get("as_of_date") or "") for a in accounts]
            errors = [_safe_error(e) for e in (get_custom_hook_errors() or ())]
            out = {
                "ok": True,
                "status": "ok",
                "app": "portfolio",
                "dialect": str(parsed.get("parser_mode") or "local_csv"),
                "row_count": holdings_count,
                "accounts_count": len(accounts),
                "date_range": _date_range(dates),
                "debit_count": 0,
                "credit_count": 0,
                "holdings_count": holdings_count,
                "cash_holdings_count": cash_count,
                "skipped_rows": 0,
                "errors": errors,
            }
        elif app_key == "giving":
            from app.parsers import get_custom_hook_errors, parse_giving_csv

            parsed = parse_giving_csv(csv_text, filename=csv_path.name)
            grants = parsed.get("grants") or []
            contribs = parsed.get("contributions") or []
            ckpt = parsed.get("checkpoint") or {}
            holdings = ckpt.get("holdings") or []
            dates = [
                *[str(g.get("grant_date") or "") for g in grants],
                *[str(c.get("contrib_date") or "") for c in contribs],
                str(ckpt.get("as_of_date") or ""),
            ]
            errors = [_safe_error(e) for e in (get_custom_hook_errors() or ())]
            row_count = len(grants) + len(contribs) + len(holdings)
            out = {
                "ok": not bool(parsed.get("needs_mapping")),
                "status": "ok" if not parsed.get("needs_mapping") else "unrecognized",
                "app": "giving",
                "dialect": str(parsed.get("detected_format") or "unrecognized"),
                "row_count": row_count,
                "rows_total": int(parsed.get("rows_total") or row_count),
                "grants_count": len(grants),
                "contributions_count": len(contribs),
                "date_range": _date_range(dates),
                "debit_count": len(grants),
                "credit_count": len(contribs),
                "holdings_count": len(holdings),
                "skipped_rows": int(parsed.get("rows_skipped") or 0),
                "errors": errors,
            }
        else:
            raise ValueError(f"Unsupported dry-run app: {app_key}")
except Exception as exc:  # noqa: BLE001
    out = {
        "ok": False,
        "status": "error",
        "app": app_key,
        "dialect": "error",
        "row_count": 0,
        "date_range": None,
        "debit_count": 0,
        "credit_count": 0,
        "holdings_count": 0,
        "skipped_rows": 0,
        "errors": [f"{type(exc).__name__}: {_safe_error(exc)}"],
    }

real_stdout.write(json.dumps(out))
"""


def dry_run_csv_parser(root_dir: Path, app_key: str, csv_path: Path) -> dict[str, Any]:
    """Run an app's real CSV parser in its .venv and return ONLY privacy-safe aggregate stats.

    NEVER emits merchant names, descriptions, tickers, organization names, account masks,
    or raw dollar amounts.
    """
    norm_key = app_key.strip().lower()
    if norm_key not in _HOOK_TARGETS_META:
        valid = ", ".join(_HOOK_TARGETS_META)
        raise ValueError(f"Unknown or non-CSV app key {app_key!r} (supported: {valid})")
    if not csv_path.is_file():
        raise FileNotFoundError(f"CSV file not found: {csv_path}")

    root = root_dir.resolve()
    dir_name = _HOOK_TARGETS_META[norm_key][0]
    app_dir = root / "apps" / dir_name
    if not app_dir.is_dir():
        raise FileNotFoundError(f"App directory not found: {app_dir}")

    python_exe = _resolve_hook_python(app_dir)
    child_env = _subprocess_env_with_core(root, app_dir)
    hook_env_map = {
        "spending": ("SPENDING_CUSTOM_PARSERS_FILE", app_dir / "data" / "custom_parsers.py"),
        "portfolio": ("PORTFOLIO_CUSTOM_PARSERS_FILE", app_dir / "data" / "custom_broker_parsers.py"),
        "giving": ("GIVING_CUSTOM_PARSERS_FILE", app_dir / "data" / "custom_parsers.py"),
    }
    env_var, hook_file = hook_env_map[norm_key]
    child_env[env_var] = str(hook_file)

    try:
        proc = subprocess.run(
            [python_exe, "-c", _DRY_RUN_SCRIPT, norm_key, str(app_dir), str(csv_path.resolve())],
            cwd=str(app_dir),
            env=child_env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            "ok": False,
            "status": "error",
            "app": norm_key,
            "dialect": "error",
            "row_count": 0,
            "date_range": None,
            "debit_count": 0,
            "credit_count": 0,
            "holdings_count": 0,
            "skipped_rows": 0,
            "errors": [str(exc)],
        }

    parsed = json.loads(proc.stdout) if proc.stdout.strip() else None
    if not isinstance(parsed, dict) or "ok" not in parsed:
        err = (proc.stderr or proc.stdout or f"Dry-run exited with code {proc.returncode}").strip()
        err = re.sub(r"\$?\s*[\d,]+(?:\.\d+)?", "<num>", err)[:240]
        return {
            "ok": False,
            "status": "error",
            "app": norm_key,
            "dialect": "error",
            "row_count": 0,
            "date_range": None,
            "debit_count": 0,
            "credit_count": 0,
            "holdings_count": 0,
            "skipped_rows": 0,
            "errors": [err],
        }
    return parsed


# ── Custom Parser Scaffolder ─────────────────────────────────────────────────


def _slug_identifier(raw: str, fallback: str = "custom_bank") -> str:
    clean = re.sub(r"[^a-z0-9_]+", "_", raw.strip().lower()).strip("_")
    if not clean:
        clean = fallback
    if clean[0].isdigit():
        clean = f"p_{clean}"
    return clean[:48]


def _pick_header(norm_headers: Sequence[str], candidates: Sequence[str]) -> str:
    header_set = set(norm_headers)
    for cand in candidates:
        if cand in header_set:
            return cand
    for h in norm_headers:
        for cand in candidates:
            if cand in h:
                return h
    return ""


def _render_spending_stub(parser_name: str, inspection: dict[str, Any]) -> str:
    norm_headers: list[str] = [h for h in inspection.get("normalized_headers", []) if h]
    match_cols = sorted(set(norm_headers[:4])) or ["date", "description", "amount"]
    date_col = _pick_header(norm_headers, ("transaction date", "posting date", "post date", "date")) or "date"
    post_col = _pick_header(norm_headers, ("post date", "posting date")) or date_col
    desc_col = _pick_header(norm_headers, ("description", "merchant", "payee", "name", "details")) or "description"
    cat_col = _pick_header(norm_headers, ("category",))
    type_col = _pick_header(norm_headers, ("type", "transaction type", "details"))
    memo_col = _pick_header(norm_headers, ("memo", "extended details", "notes"))
    status_col = _pick_header(norm_headers, ("status",))

    amount_layout = inspection.get("amount_layout", "single_signed")
    sign_counts = (inspection.get("amount_column_sign_counts") or {}).get("amount") or {}
    invert_sign = (
        amount_layout == "single_signed"
        and int(sign_counts.get("positive") or 0) > int(sign_counts.get("negative") or 0)
    )

    if amount_layout == "split_debit_credit":
        debit_col = _pick_header(norm_headers, ("debit",)) or "debit"
        credit_col = _pick_header(norm_headers, ("credit",)) or "credit"
        amt_block = (
            f"    deb = parse_money(rec.get({debit_col!r}))\n"
            f"    cred = parse_money(rec.get({credit_col!r}))\n"
            "    if deb is not None and deb != 0:\n"
            "        amount_usd = -abs(deb)\n"
            "    elif cred is not None and cred != 0:\n"
            "        amount_usd = abs(cred)\n"
            "    else:\n"
            "        return None\n"
        )
    elif amount_layout == "split_withdrawal_deposit":
        wd_col = _pick_header(norm_headers, ("withdrawal",)) or "withdrawal"
        dep_col = _pick_header(norm_headers, ("deposit",)) or "deposit"
        amt_block = (
            f"    wd = parse_money(rec.get({wd_col!r}))\n"
            f"    dep = parse_money(rec.get({dep_col!r}))\n"
            "    if wd is not None and wd != 0:\n"
            "        amount_usd = -abs(wd)\n"
            "    elif dep is not None and dep != 0:\n"
            "        amount_usd = abs(dep)\n"
            "    else:\n"
            "        return None\n"
        )
    else:
        amt_col = _pick_header(norm_headers, ("amount", "value", "total")) or "amount"
        sign_expr = "-raw_amt" if invert_sign else "raw_amt"
        sign_note = (
            "    # Detected mostly positive charges; invert sign so expenses are negative.\n"
            if invert_sign
            else "    # Spending Tracker expects expenses negative and inflows/refunds positive.\n"
        )
        amt_block = (
            f"    raw_amt = parse_money(rec.get({amt_col!r}))\n"
            "    if raw_amt is None:\n"
            "        return None\n"
            f"{sign_note}"
            f"    amount_usd = round({sign_expr}, 2)\n"
        )

    pending_block = ""
    if status_col:
        pending_block = (
            f"    if rec.get({status_col!r}, '').strip().lower() == 'pending':\n"
            "        return None\n"
        )

    return (
        '"""Local custom bank/card CSV parsers for Spending Tracker (gitignored & backed up)."""\n\n'
        "from __future__ import annotations\n\n"
        "from typing import Any\n\n"
        "from app.parsers import parse_date, parse_money\n\n\n"
        f"def _match_{parser_name}(cols: set[str]) -> bool:\n"
        f"    return {set(match_cols)!r}.issubset(cols)\n\n\n"
        f"def _parse_{parser_name}_row(rec: dict[str, str]) -> dict[str, Any] | None:\n"
        f"{pending_block}"
        f"    tx_date = parse_date(rec.get({date_col!r}, ''))\n"
        f"    desc = rec.get({desc_col!r}, '').strip()\n"
        "    if not tx_date or not desc:\n"
        "        return None\n"
        f"{amt_block}"
        "    return {\n"
        '        "tx_date": tx_date,\n'
        f'        "posted_date": parse_date(rec.get({post_col!r}, "")) or tx_date,\n'
        '        "raw_description": desc,\n'
        '        "amount_usd": round(amount_usd, 2),\n'
        f'        "source_category": rec.get({cat_col!r}, "") if {bool(cat_col)!r} else "",\n'
        f'        "source_type": rec.get({type_col!r}, "") if {bool(type_col)!r} else "",\n'
        f'        "memo": rec.get({memo_col!r}, "") if {bool(memo_col)!r} else "",\n'
        '        "check_number": "",\n'
        "    }\n\n\n"
        "CUSTOM_CSV_DIALECTS = [\n"
        f'    {{"name": {parser_name!r}, "match": _match_{parser_name}, "parse_row": _parse_{parser_name}_row}},\n'
        "]\n"
    )


def _render_portfolio_stub(parser_name: str, inspection: dict[str, Any]) -> str:
    norm_headers: list[str] = [h for h in inspection.get("normalized_headers", []) if h]
    delimiter = str(inspection.get("delimiter") or ",")
    required_cols = sorted(set(norm_headers[:4])) or ["symbol", "market value"]
    sym_col = _pick_header(norm_headers, ("symbol", "ticker", "cusip", "security")) or "symbol"
    name_col = _pick_header(norm_headers, ("description", "security name", "investment name", "name")) or sym_col
    shares_col = _pick_header(norm_headers, ("quantity", "shares", "qty", "units"))
    price_col = _pick_header(norm_headers, ("last price", "price", "current price", "nav"))
    val_col = (
        _pick_header(
            norm_headers,
            ("market value", "current value", "mkt val (market value)", "total value", "value"),
        )
        or "market value"
    )
    basis_col = _pick_header(norm_headers, ("cost basis total", "cost basis", "basis"))
    acct_col = _pick_header(norm_headers, ("account name", "account", "account type"))
    mask_col = _pick_header(norm_headers, ("account number", "account mask", "account id"))

    return (
        '"""Local custom brokerage CSV parsers for Portfolio Planner (gitignored & backed up)."""\n\n'
        "from __future__ import annotations\n\n"
        "import csv\n"
        "import io\n"
        "import re\n"
        "from typing import Any\n\n"
        "from app.privacy import mask_account_number, parse_money\n\n"
        f"_REQUIRED_COLS = {set(required_cols)!r}\n\n\n"
        "def _norm(val: str) -> str:\n"
        '    return re.sub(r"\\s+", " ", str(val or "").lstrip("\\ufeff").strip().lower())\n\n\n'
        f"def parse_{parser_name}(raw_bytes: bytes, filename: str) -> dict[str, Any] | None:\n"
        '    """Return canonical Portfolio Planner accounts/holdings payload, or None if unmatched."""\n'
        '    text = raw_bytes.decode("utf-8-sig", errors="replace")\n'
        f"    rows = [r for r in csv.reader(io.StringIO(text), delimiter={delimiter!r}) if any(c.strip() for c in r)]\n"
        "    hdr_idx = -1\n"
        "    headers: list[str] = []\n"
        "    for idx, row in enumerate(rows[:60]):\n"
        "        norm = [_norm(c) for c in row]\n"
        "        if _REQUIRED_COLS.issubset(set(norm)):\n"
        "            hdr_idx = idx\n"
        "            headers = norm\n"
        "            break\n"
        "    if hdr_idx < 0:\n"
        "        return None\n\n"
        "    accounts: dict[str, dict[str, Any]] = {}\n"
        "    for row in rows[hdr_idx + 1 :]:\n"
        '        rec = {headers[i]: (row[i].strip() if i < len(row) else "") for i in range(len(headers)) if headers[i]}\n'
        f"        ticker = rec.get({sym_col!r}, '').upper()\n"
        f"        mv = parse_money(rec.get({val_col!r}))\n"
        "        if not ticker or mv is None:\n"
        "            continue\n"
        f"        acct_name = (rec.get({acct_col!r}, '') if {bool(acct_col)!r} else '') or {parser_name.replace('_', ' ').title()!r}\n"
        f"        raw_mask = rec.get({mask_col!r}, '') if {bool(mask_col)!r} else ''\n"
        '        acct_mask = mask_account_number(raw_mask) if raw_mask else ""\n'
        '        acct_key = f"{acct_name}|{acct_mask}"\n'
        "        bucket = accounts.setdefault(\n"
        "            acct_key,\n"
        "            {\n"
        '                "account_name": acct_name,\n'
        f'                "institution": {parser_name.replace("_", " ").title()!r},\n'
        '                "account_mask": acct_mask,\n'
        '                "as_of_date": "",\n'
        '                "holdings": [],\n'
        "            },\n"
        "        )\n"
        '        is_cash = ticker in {"CASH", "USD", "MMF", "SPAXX", "SWVXX", "VMFXX"}\n'
        "        bucket['holdings'].append(\n"
        "            {\n"
        '                "ticker": "" if ticker == "CASH" else ticker,\n'
        f"                \"name\": (rec.get({name_col!r}, '') or ticker),\n"
        f"                \"shares\": parse_money(rec.get({shares_col!r})) if {bool(shares_col)!r} else None,\n"
        f"                \"price_usd\": parse_money(rec.get({price_col!r})) if {bool(price_col)!r} else None,\n"
        '                "market_value_usd": round(mv, 2),\n'
        f"                \"cost_basis_usd\": parse_money(rec.get({basis_col!r})) if {bool(basis_col)!r} else None,\n"
        '                "is_cash": is_cash,\n'
        "            }\n"
        "        )\n\n"
        "    if not accounts:\n"
        "        return None\n"
        '    return {"accounts": list(accounts.values())}\n\n\n'
        f"CUSTOM_BROKER_CSV_PARSERS = [parse_{parser_name}]\n"
    )


def _render_giving_stub(parser_name: str, inspection: dict[str, Any]) -> str:
    norm_headers: list[str] = [h for h in inspection.get("normalized_headers", []) if h]
    match_cols = sorted(set(norm_headers[:4])) or ["date", "organization", "amount"]
    cols_set = set(norm_headers)
    is_contrib = bool(
        cols_set & {"fair market value", "asset description", "asset source", "symbol", "contribution date"}
    )

    if is_contrib:
        date_col = _pick_header(norm_headers, ("contribution date", "requested date", "date")) or "date"
        fmv_col = _pick_header(norm_headers, ("fair market value", "amount", "value")) or "amount"
        sym_col = _pick_header(norm_headers, ("symbol", "ticker"))
        desc_col = _pick_header(norm_headers, ("asset description", "description"))
        shares_col = _pick_header(norm_headers, ("quantity", "shares"))
        return (
            '"""Local custom DAF / giving CSV parsers for Giving Planner (gitignored & backed up)."""\n\n'
            "from __future__ import annotations\n\n"
            "from typing import Any\n\n"
            "from app.parsers import parse_date, parse_float, parse_money\n\n\n"
            f"def _match_{parser_name}(cols: set[str]) -> bool:\n"
            f"    return {set(match_cols)!r}.issubset(cols)\n\n\n"
            f"def _parse_{parser_name}_row(rec: dict[str, str]) -> dict[str, Any] | None:\n"
            f"    cdate = parse_date(rec.get({date_col!r}, ''))\n"
            f"    fmv = parse_money(rec.get({fmv_col!r}))\n"
            "    if not cdate or fmv is None or fmv == 0:\n"
            "        return None\n"
            "    return {\n"
            '        "kind": "contribution",\n'
            '        "contrib_date": cdate,\n'
            '        "fmv_usd": round(abs(fmv), 2),\n'
            f'        "symbol": rec.get({sym_col!r}, "").strip().upper() if {bool(sym_col)!r} else "",\n'
            f'        "asset_description": rec.get({desc_col!r}, "").strip() if {bool(desc_col)!r} else "",\n'
            f'        "shares": parse_float(rec.get({shares_col!r})) if {bool(shares_col)!r} else None,\n'
            '        "status": "complete",\n'
            "    }\n\n\n"
            "CUSTOM_GIVING_DIALECTS = [\n"
            f'    {{"name": {parser_name!r}, "match": _match_{parser_name}, "parse_row": _parse_{parser_name}_row}},\n'
            "]\n"
        )

    date_col = _pick_header(norm_headers, ("grant date", "requested date", "date")) or "date"
    paid_col = _pick_header(norm_headers, ("paid date", "date paid"))
    org_col = (
        _pick_header(norm_headers, ("charity name", "organization name", "organization", "grantee", "recipient"))
        or "organization"
    )
    amt_col = _pick_header(norm_headers, ("grant amount", "amount", "total amount")) or "amount"
    ein_col = _pick_header(norm_headers, ("ein", "tax id"))
    desig_col = _pick_header(norm_headers, ("designation", "purpose", "memo"))
    status_col = _pick_header(norm_headers, ("status",))

    return (
        '"""Local custom DAF / giving CSV parsers for Giving Planner (gitignored & backed up)."""\n\n'
        "from __future__ import annotations\n\n"
        "from typing import Any\n\n"
        "from app.parsers import parse_date, parse_money\n\n\n"
        f"def _match_{parser_name}(cols: set[str]) -> bool:\n"
        f"    return {set(match_cols)!r}.issubset(cols)\n\n\n"
        f"def _parse_{parser_name}_row(rec: dict[str, str]) -> dict[str, Any] | None:\n"
        f"    gdate = parse_date(rec.get({date_col!r}, ''))\n"
        f"    org = rec.get({org_col!r}, '').strip()\n"
        f"    amt = parse_money(rec.get({amt_col!r}))\n"
        "    if not gdate or not org or amt is None or amt == 0:\n"
        "        return None\n"
        "    return {\n"
        '        "kind": "grant",\n'
        '        "grant_date": gdate,\n'
        f'        "paid_date": (parse_date(rec.get({paid_col!r}, "")) or "") if {bool(paid_col)!r} else "",\n'
        '        "org_name": org,\n'
        f'        "ein": rec.get({ein_col!r}, "") if {bool(ein_col)!r} else "",\n'
        '        "amount_usd": round(abs(amt), 2),\n'
        '        "channel": "daf",\n'
        f'        "status": (rec.get({status_col!r}, "") or "approved") if {bool(status_col)!r} else "approved",\n'
        f'        "designation": rec.get({desig_col!r}, "") if {bool(desig_col)!r} else "",\n'
        '        "external_ref": "",\n'
        '        "memo": "",\n'
        "    }\n\n\n"
        "CUSTOM_GIVING_DIALECTS = [\n"
        f'    {{"name": {parser_name!r}, "match": _match_{parser_name}, "parse_row": _parse_{parser_name}_row}},\n'
        "]\n"
    )


def scaffold_custom_parser(
    root_dir: Path,
    app_key: str,
    csv_path: Path,
    *,
    parser_name: str | None = None,
    write: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Generate a schema-compliant data/custom_*.py parser stub tailored to an inspected CSV."""
    norm_key = app_key.strip().lower()
    if norm_key not in _HOOK_TARGETS_META:
        valid = ", ".join(_HOOK_TARGETS_META)
        raise ValueError(f"Unknown or non-hook app key {app_key!r} (supported: {valid})")

    root = root_dir.resolve()
    inspection = inspect_csv_structure(csv_path, root_dir=root)
    if not inspection.get("ok"):
        return {"ok": False, "status": "error", "app": norm_key, "message": inspection.get("error", "Empty CSV.")}

    slug = _slug_identifier(parser_name or csv_path.stem, fallback=f"custom_{norm_key}")
    dir_name, hook_filename, _ = _HOOK_TARGETS_META[norm_key]
    target_path = root / "apps" / dir_name / "data" / hook_filename

    if norm_key == "spending":
        code = _render_spending_stub(slug, inspection)
    elif norm_key == "portfolio":
        code = _render_portfolio_stub(slug, inspection)
    else:
        code = _render_giving_stub(slug, inspection)

    # Verify generated stub compiles cleanly before ever writing
    compile(code, str(target_path), "exec")

    written = False
    validation: dict[str, Any] | None = None
    if write:
        if target_path.exists() and not overwrite:
            return {
                "ok": False,
                "status": "error",
                "app": norm_key,
                "parser_name": slug,
                "target_path": str(target_path),
                "written": False,
                "message": (
                    f"Custom hook file already exists at {target_path}. "
                    "Pass --overwrite to replace it or merge the generated code manually."
                ),
                "code": code,
            }
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(code, encoding="utf-8")
        written = True
        validation = validate_custom_hooks(root, app_key=norm_key)

    return {
        "ok": True if validation is None else bool(validation.get("ok")),
        "status": "ok" if (validation is None or validation.get("ok")) else "error",
        "app": norm_key,
        "parser_name": slug,
        "target_path": str(target_path),
        "written": written,
        "code": code,
        "inspection": inspection,
        **({"validation": validation} if validation is not None else {}),
    }


# ── Privacy-Safe App Config Apply (WAL-safe through each app's db.py) ────────

_APPLY_CONFIG_ALLOWED_SECTIONS: dict[str, frozenset[str]] = {
    "spending": frozenset({"user_email", "settings", "categories", "rules"}),
    "health": frozenset({"user_email", "profile", "habits", "interventions", "protocols", "meds"}),
    "habits": frozenset({"user_email", "profile", "tags", "ideas", "custom_ideas", "medications"}),
    "giving": frozenset({"user_email", "settings", "causes"}),
}

_APP_DEFAULT_DB: dict[str, str] = {
    "spending": "data/spending.db",
    "health": "data/health.db",
    "habits": "data/habits.db",
    "giving": "data/giving.db",
}


def _scan_config_for_secrets(obj: Any, path: str = "") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            key_str = str(k)
            upper = key_str.upper()
            full = f"{path}.{key_str}" if path else key_str
            if any(m in upper for m in _FORBIDDEN_CONFIG_SECRET_MARKERS):
                raise ValueError(
                    f"Refusing config containing secret-like key {full!r}. "
                    "Use ./setup.sh secrets for credentials."
                )
            _scan_config_for_secrets(v, full)
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _scan_config_for_secrets(item, f"{path}[{idx}]")
    elif isinstance(obj, str):
        if _RAW_CRED_RE.search(obj):
            raise ValueError(f"Refusing config value at {path!r} that appears to contain a raw credential.")


_APPLY_CONFIG_SCRIPT = r"""
import json
import sqlite3
import sys
from pathlib import Path

app_key = sys.argv[1]
app_dir = Path(sys.argv[2])
db_path = Path(sys.argv[3])
cfg = json.loads(sys.argv[4])
fallback_email = sys.argv[5].strip().lower()

sys.path.insert(0, str(app_dir))
real_stdout = sys.stdout


def _resolve_user(db, target_email: str) -> str:
    if target_email:
        if hasattr(db, "get_user_by_email"):
            u = db.get_user_by_email(target_email)
            if u:
                return str(u["id"])
        with sqlite3.connect(db_path, timeout=30.0) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT id FROM users WHERE lower(email) = ?", (target_email,)).fetchone()
            if row:
                return str(row["id"])
        u = db.upsert_user(
            email=target_email,
            name=target_email.split("@")[0],
            picture="",
            role="admin",
        )
        return str(u["id"])

    with sqlite3.connect(db_path, timeout=30.0) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT id, email FROM users ORDER BY created_at ASC").fetchall()
        if len(rows) == 1:
            return str(rows[0]["id"])
        if len(rows) > 1:
            raise ValueError(
                "Multiple users exist in this app DB; pass --email or set 'user_email' in the config JSON."
            )
    if fallback_email:
        u = db.upsert_user(
            email=fallback_email,
            name=fallback_email.split("@")[0],
            picture="",
            role="admin",
        )
        return str(u["id"])
    raise ValueError(
        "No user exists in this app DB yet; pass --email or set 'user_email' in the config JSON."
    )


try:
    requested_email = str(cfg.get("user_email") or "").strip().lower()
    applied = {}

    if app_key == "spending":
        from app.db import Database, slugify

        db = Database(db_path)
        uid = _resolve_user(db, requested_email)

        if isinstance(cfg.get("settings"), dict) and cfg["settings"]:
            db.update_settings(uid, dict(cfg["settings"]))
            applied["settings"] = {"updated": len(cfg["settings"])}

        if isinstance(cfg.get("categories"), list):
            existing = db.list_categories(uid)
            by_slug = {c["slug"]: c for c in existing}
            by_name_scope = {(c["name"].lower(), c["entity_scope"]): c for c in existing}
            created = updated = 0
            for entry in cfg["categories"]:
                name = str(entry.get("name") or "").strip()
                if not name:
                    continue
                scope = "llc" if str(entry.get("entity_scope") or "").lower() == "llc" else "personal"
                slug = str(entry.get("slug") or "").strip()
                norm_slug = slugify(slug) if slug else ""
                match = (by_slug.get(norm_slug) if norm_slug else None) or by_name_scope.get((name.lower(), scope))
                if match:
                    patch = {k: entry[k] for k in ("name", "entity_scope", "color", "sort_order") if k in entry}
                    db.update_category(uid, match["id"], patch)
                    updated += 1
                else:
                    cat = db.create_category(
                        uid,
                        name=name,
                        entity_scope=scope,
                        color=str(entry.get("color") or "#64748b"),
                        slug=slug,
                    )
                    by_slug[cat["slug"]] = cat
                    by_name_scope[(cat["name"].lower(), cat["entity_scope"])] = cat
                    created += 1
            applied["categories"] = {"created": created, "updated": updated}

        if isinstance(cfg.get("rules"), list):
            cats = db.list_categories(uid)
            cat_by_slug = {c["slug"]: c["id"] for c in cats}
            upserted = 0
            for rule in cfg["rules"]:
                pattern = str(rule.get("pattern") or "").strip()
                if not pattern:
                    continue
                cat_id = rule.get("category_id")
                if not cat_id and rule.get("category_slug"):
                    cat_id = cat_by_slug.get(str(rule["category_slug"]).strip())
                db.upsert_rule(
                    uid,
                    pattern=pattern,
                    match_type=str(rule.get("match_type") or "contains"),
                    account_scope=str(rule.get("account_scope") or "any"),
                    clean_merchant=str(rule.get("clean_merchant") or ""),
                    category_id=cat_id,
                    flow_kind=str(rule.get("flow_kind") or "expense"),
                    entity_scope=str(rule.get("entity_scope") or "auto"),
                    is_one_off=bool(rule.get("is_one_off", False)),
                    priority=int(rule.get("priority", 100)),
                    source=str(rule.get("source") or "config"),
                )
                upserted += 1
            applied["rules"] = {"upserted": upserted}

    elif app_key == "health":
        from app.db import Database

        db = Database(db_path)
        uid = _resolve_user(db, requested_email)

        if isinstance(cfg.get("profile"), dict) and cfg["profile"]:
            db.update_profile(uid, dict(cfg["profile"]))
            applied["profile"] = {"updated": len(cfg["profile"])}

        habit_items = []
        if isinstance(cfg.get("habits"), list):
            habit_items.extend(cfg["habits"])
        if isinstance(cfg.get("interventions"), list):
            habit_items.extend(cfg["interventions"])
        if habit_items:
            existing = {i["title"].strip().lower(): i for i in db.list_interventions(uid)}
            created = updated = 0
            for item in habit_items:
                title = str(item.get("title") or "").strip()
                if not title:
                    continue
                match = existing.get(title.lower())
                if match:
                    db.update_intervention(uid, match["id"], dict(item))
                    updated += 1
                else:
                    created_item = db.create_intervention(uid, dict(item))
                    existing[title.lower()] = created_item
                    created += 1
            applied["habits"] = {"created": created, "updated": updated}

        if isinstance(cfg.get("protocols"), list):
            existing = {p["title"].strip().lower(): p for p in db.list_protocols(uid)}
            created = updated = 0
            for item in cfg["protocols"]:
                title = str(item.get("title") or "").strip()
                if not title:
                    continue
                match = existing.get(title.lower())
                if match:
                    db.update_protocol(uid, match["id"], dict(item))
                    updated += 1
                else:
                    created_p = db.create_protocol(uid, dict(item))
                    existing[title.lower()] = created_p
                    created += 1
            applied["protocols"] = {"created": created, "updated": updated}

        if isinstance(cfg.get("meds"), list):
            existing = {m["name"].strip().lower(): m for m in db.list_meds(uid)}
            created = updated = 0
            for item in cfg["meds"]:
                name = str(item.get("name") or "").strip()
                if not name:
                    continue
                match = existing.get(name.lower())
                if match:
                    db.update_med(uid, match["id"], dict(item))
                    updated += 1
                else:
                    created_m = db.create_med(uid, dict(item))
                    existing[name.lower()] = created_m
                    created += 1
            applied["meds"] = {"created": created, "updated": updated}

    elif app_key == "habits":
        from app.db import FocusDB

        db = FocusDB(db_path)
        uid = _resolve_user(db, requested_email)

        if isinstance(cfg.get("profile"), dict) and cfg["profile"]:
            db.update_profile(uid, dict(cfg["profile"]))
            applied["profile"] = {"updated": len(cfg["profile"])}

        if isinstance(cfg.get("tags"), list):
            added = 0
            for item in cfg["tags"]:
                if isinstance(item, str):
                    label = item.strip()
                    slug = ""
                    category = "custom"
                elif isinstance(item, dict):
                    label = str(item.get("label") or item.get("name") or "").strip()
                    slug = str(item.get("slug") or "").strip()
                    category = str(item.get("category") or "custom").strip()
                else:
                    continue
                if not label:
                    continue
                db.add_user_tag(uid, label=label, slug=slug, category=category, source="config")
                added += 1
            applied["tags"] = {"upserted": added}

        idea_items = []
        if isinstance(cfg.get("ideas"), list):
            idea_items.extend(cfg["ideas"])
        if isinstance(cfg.get("custom_ideas"), list):
            idea_items.extend(cfg["custom_ideas"])
        if idea_items:
            existing_titles = {i["title"].strip().lower() for i in db.list_custom_ideas(uid, include_archived=True)}
            created = skipped = 0
            for item in idea_items:
                title = str(item.get("title") or "").strip()
                if not title:
                    continue
                if title.lower() in existing_titles:
                    skipped += 1
                    continue
                db.create_custom_idea(uid, dict(item))
                existing_titles.add(title.lower())
                created += 1
            applied["ideas"] = {"created": created, "skipped_existing": skipped}

        if isinstance(cfg.get("medications"), list):
            existing = {m["name"].strip().lower(): m for m in db.list_medications(uid, active_only=False)}
            created = updated = 0
            for item in cfg["medications"]:
                name = str(item.get("name") or "").strip()
                if not name:
                    continue
                match = existing.get(name.lower())
                if match:
                    db.update_medication(uid, match["id"], dict(item))
                    updated += 1
                else:
                    created_m = db.create_medication(uid, dict(item))
                    existing[name.lower()] = created_m
                    created += 1
            applied["medications"] = {"created": created, "updated": updated}

    elif app_key == "giving":
        from app.db import Database, slugify_cause

        db = Database(db_path)
        uid = _resolve_user(db, requested_email)

        if isinstance(cfg.get("settings"), dict) and cfg["settings"]:
            db.update_user_settings(uid, dict(cfg["settings"]))
            applied["settings"] = {"updated": len(cfg["settings"])}

        if isinstance(cfg.get("causes"), list):
            existing = db.list_causes(uid)
            by_slug = {c["slug"]: c for c in existing}
            by_name = {c["name"].strip().lower(): c for c in existing}
            created = updated = 0
            for item in cfg["causes"]:
                name = str(item.get("name") or "").strip()
                if not name:
                    continue
                raw_slug = str(item.get("slug") or "").strip()
                norm_slug = slugify_cause(raw_slug) if raw_slug else ""
                match = (by_slug.get(norm_slug) if norm_slug else None) or by_name.get(name.lower())
                if match:
                    patch = {k: item[k] for k in ("name", "target_pct", "color", "description") if k in item}
                    db.update_cause(uid, match["id"], patch)
                    updated += 1
                else:
                    created_c = db.create_cause(
                        uid,
                        name=name,
                        target_pct=float(item.get("target_pct") or 0.0),
                        color=str(item.get("color") or "#4a6318"),
                        description=str(item.get("description") or ""),
                        slug=raw_slug,
                    )
                    by_slug[created_c["slug"]] = created_c
                    by_name[created_c["name"].strip().lower()] = created_c
                    created += 1
            applied["causes"] = {"created": created, "updated": updated}

    else:
        raise ValueError(f"Unsupported app for apply-config: {app_key}")

    out = {
        "ok": True,
        "status": "ok",
        "app": app_key,
        "db_path": str(db_path),
        "applied": applied,
    }
except Exception as exc:  # noqa: BLE001
    out = {
        "ok": False,
        "status": "error",
        "app": app_key,
        "db_path": str(db_path),
        "message": str(exc),
    }

real_stdout.write(json.dumps(out))
"""


def apply_app_config(
    root_dir: Path,
    app_key: str,
    config_path: Path,
    *,
    user_email: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Apply structured non-secret JSON config through the target app's own WAL-safe db.py."""
    norm_key = app_key.strip().lower()
    if norm_key not in _APPLY_CONFIG_ALLOWED_SECTIONS:
        valid = ", ".join(sorted(_APPLY_CONFIG_ALLOWED_SECTIONS))
        raise ValueError(f"Unsupported app for apply-config: {app_key!r} (supported: {valid})")
    if not config_path.is_file():
        raise FileNotFoundError(f"Config JSON file not found: {config_path}")

    try:
        loaded = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Config file is not valid JSON: {exc}") from exc
    if not isinstance(loaded, dict):
        raise ValueError("Config file must contain a top-level JSON object.")

    _scan_config_for_secrets(loaded)
    allowed = _APPLY_CONFIG_ALLOWED_SECTIONS[norm_key]
    unknown = sorted(set(loaded.keys()) - allowed)
    if unknown:
        raise ValueError(
            f"Unsupported config section(s) for {norm_key!r}: {', '.join(unknown)} "
            f"(supported: {', '.join(sorted(allowed))})"
        )

    payload_cfg = dict(loaded)
    if user_email and user_email.strip():
        payload_cfg["user_email"] = user_email.strip().lower()

    root = root_dir.resolve()
    app_dir = root / "apps" / _APP_DIR_MAP[norm_key]
    if not app_dir.is_dir():
        raise FileNotFoundError(f"App directory not found: {app_dir}")
    db_path = app_dir / _APP_DEFAULT_DB[norm_key]

    if dry_run:
        planned = {
            k: (len(v) if isinstance(v, (list, dict)) else 1)
            for k, v in payload_cfg.items()
            if k != "user_email"
        }
        return {
            "ok": True,
            "status": "dry_run",
            "dry_run": True,
            "app": norm_key,
            "db_path": str(db_path),
            "planned_sections": planned,
        }

    # Check app .env for fallback admin email if DB has 0 users yet
    fallback_email = ""
    env_map = parse_env_file(app_dir / ".env")
    admins_raw = [e.strip().lower() for e in env_map.get("ADMIN_EMAILS", "").split(",") if e.strip()]
    if admins_raw:
        fallback_email = admins_raw[0]

    python_exe = _resolve_hook_python(app_dir)
    proc = subprocess.run(
        [
            python_exe,
            "-c",
            _APPLY_CONFIG_SCRIPT,
            norm_key,
            str(app_dir),
            str(db_path),
            json.dumps(payload_cfg),
            fallback_email,
        ],
        cwd=str(app_dir),
        env=_subprocess_env_with_core(root, app_dir),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    parsed = json.loads(proc.stdout) if proc.stdout.strip() else None
    if not isinstance(parsed, dict) or "ok" not in parsed:
        err = (proc.stderr or proc.stdout or f"apply-config exited with code {proc.returncode}").strip()
        return {
            "ok": False,
            "status": "error",
            "app": norm_key,
            "db_path": str(db_path),
            "message": err[:300],
        }
    parsed["dry_run"] = False
    return parsed
