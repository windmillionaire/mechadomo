from __future__ import annotations

import re
import subprocess
from io import BytesIO
from pathlib import Path
from typing import Any

try:
    from pypdf import PdfReader
except ImportError:  # pragma: no cover - optional when root venv lacks pypdf
    PdfReader = None  # type: ignore[assignment]

_RE_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_RE_SSN_LABELED = re.compile(
    r"(?i)\b(ssn|social\s+security(?:\s+number)?|tin|taxpayer\s+id(?:entification)?(?:\s+number)?|employee'?s?\s+ssn|your\s+social\s+security\s+number)\s*[:#]?\s*(\d{9}|\d{3}[-\s]\d{2}[-\s]\d{4})"
)
_RE_EIN_LABELED = re.compile(
    r"(?i)\b(ein|employer\s+id(?:entification)?(?:\s+number)?|payer'?s?\s+tin|fed(?:eral)?\s+id)\s*[:#]?\s*(\d{2}-\d{7}|\d{9})"
)
_RE_IP_PIN = re.compile(r"(?i)\b(identity\s+protection\s+pin|ip\s+pin|ptin)\s*[:#]?\s*[A-Z0-9-]{5,12}\b")
_RE_ROUTING = re.compile(r"(?i)\b(routing|aba)\s*(?:number|no\.?|#)?\s*[:#]?\s*\d{9}\b")
_RE_DOB = re.compile(
    r"(?i)\b(dob|date\s+of\s+birth|birth\s+date)\s*[:#]?\s*(\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})"
)
_RE_ACCT_LABELED = re.compile(
    r"(?i)\b(account\s*(?:number|no\.?|#|id)|acct\.?\s*(?:number|no\.?|#)|control\s*(?:number|no\.?))\s*[:#]?\s*([A-Z0-9][A-Z0-9-]{4,24})"
)
_RE_LONG_ACCT_DIGITS = re.compile(
    r"(?<![\d.$%-])(?<!\d,)\b(?:[A-Z]{1,2})?\d{9,16}\b(?![\d.%])(?!,\d)"
)
_RE_PHONE = re.compile(r"(?<!\d)(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}(?!\d)")
_RE_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_RE_STREET_LINE = re.compile(
    r"(?im)^\s*\d{1,6}\s+[A-Z0-9][A-Za-z0-9.\s'-]{2,45}\s+"
    r"(?:ST|STREET|AVE|AVENUE|RD|ROAD|DR|DRIVE|LN|LANE|BLVD|BOULEVARD|CT|COURT|PL|PLACE|WAY|CIR|CIRCLE|PKWY|TER|TERRACE)\.?"
    r"(?:\s+(?:APT|UNIT|STE|SUITE|#)\s*[A-Z0-9-]+)?\s*$"
)

# Priority keywords so large 40+ page tax return packets retain Form 1040, Schedules A/B/D/1, CA 540, and NY IT-201/203 first
_PRIORITY_PAGE_RE = re.compile(
    r"(?i)(form\s*1040\b|u\.?s\.?\s+individual\s+income\s+tax\s+return|schedule\s+[abd1]\s*\(form\s*1040\)|"
    r"california\s+resident\s+income\s+tax\s+return|form\s*540\b|schedule\s*ca\s*\(540\)|"
    r"form\s*it-?20[13]|form\s*it-?196|capital\s+loss\s+carryover\s+worksheet|charitable\s+contribution\s+carryover)"
)


def mask_account_number(raw: str) -> str:
    alnum = re.sub(r"[^A-Za-z0-9]", "", raw or "")
    if len(alnum) <= 4:
        return f"****{alnum}" if alnum else ""
    return f"****{alnum[-4:]}"


def scrub_pii(text: str) -> tuple[str, dict[str, int]]:
    """Redact SSNs, EINs, IP PINs, DOBs, routing/account numbers (keeping last 4), phones, emails, and addresses."""
    counts: dict[str, int] = {
        "ssn": 0,
        "ein": 0,
        "pins": 0,
        "dob": 0,
        "account_numbers": 0,
        "routing_numbers": 0,
        "phones": 0,
        "emails": 0,
        "addresses": 0,
    }

    def _sub_ssn_labeled(m: re.Match[str]) -> str:
        counts["ssn"] += 1
        return f"{m.group(1)}: [REDACTED-SSN]"

    def _sub_ssn(_: re.Match[str]) -> str:
        counts["ssn"] += 1
        return "[REDACTED-SSN]"

    def _sub_ein_labeled(m: re.Match[str]) -> str:
        counts["ein"] += 1
        return f"{m.group(1)}: [REDACTED-EIN]"

    def _sub_ip_pin(m: re.Match[str]) -> str:
        counts["pins"] += 1
        return f"{m.group(1)}: [REDACTED-PIN]"

    def _sub_dob(m: re.Match[str]) -> str:
        counts["dob"] += 1
        return f"{m.group(1)}: [REDACTED-DOB]"

    def _sub_routing(m: re.Match[str]) -> str:
        counts["routing_numbers"] += 1
        return f"{m.group(1)}: [REDACTED-ROUTING]"

    def _sub_acct_labeled(m: re.Match[str]) -> str:
        val = m.group(2)
        if re.search(r"\d{4,}", val):
            counts["account_numbers"] += 1
            return f"{m.group(1)}: {mask_account_number(val)}"
        return m.group(0)

    def _sub_long_digits(m: re.Match[str]) -> str:
        val = m.group(0)
        counts["account_numbers"] += 1
        return mask_account_number(val)

    def _sub_phone(_: re.Match[str]) -> str:
        counts["phones"] += 1
        return "[REDACTED-PHONE]"

    def _sub_email(_: re.Match[str]) -> str:
        counts["emails"] += 1
        return "[REDACTED-EMAIL]"

    def _sub_street(_: re.Match[str]) -> str:
        counts["addresses"] += 1
        return "[REDACTED-ADDRESS]"

    cleaned = _RE_SSN_LABELED.sub(_sub_ssn_labeled, text or "")
    cleaned = _RE_SSN.sub(_sub_ssn, cleaned)
    cleaned = _RE_EIN_LABELED.sub(_sub_ein_labeled, cleaned)
    cleaned = _RE_IP_PIN.sub(_sub_ip_pin, cleaned)
    cleaned = _RE_DOB.sub(_sub_dob, cleaned)
    cleaned = _RE_ROUTING.sub(_sub_routing, cleaned)
    cleaned = _RE_ACCT_LABELED.sub(_sub_acct_labeled, cleaned)
    cleaned = _RE_PHONE.sub(_sub_phone, cleaned)
    cleaned = _RE_EMAIL.sub(_sub_email, cleaned)
    cleaned = _RE_STREET_LINE.sub(_sub_street, cleaned)
    cleaned = _RE_LONG_ACCT_DIGITS.sub(_sub_long_digits, cleaned)
    return cleaned, {k: v for k, v in counts.items() if v > 0}


def scrub_text(text: str) -> str:
    cleaned, _ = scrub_pii(text or "")
    return cleaned.strip()


def extract_pdf_text_bytes(raw_bytes: bytes, *, max_pages: int = 80) -> dict[str, Any]:
    """Extract text from a digital tax PDF 100% locally and scrub PII before any model sees it."""
    priority_pages: list[str] = []
    other_pages: list[str] = []
    all_pages: list[str] = []
    page_count = 0
    if PdfReader is not None:
        try:
            reader = PdfReader(BytesIO(raw_bytes))
            page_count = len(reader.pages)
            for idx, page in enumerate(reader.pages[:max_pages], start=1):
                txt = (page.extract_text() or "").strip()
                if not txt:
                    continue
                block = f"--- PAGE {idx} ---\n{txt}"
                all_pages.append(block)
                if _PRIORITY_PAGE_RE.search(txt[:2000]):
                    priority_pages.append(block)
                else:
                    other_pages.append(block)
        except Exception:
            all_pages = []

    raw_ordered = "\n\n".join(priority_pages + other_pages) if priority_pages else "\n\n".join(all_pages)
    raw_text = raw_ordered.strip()
    non_ws = len(re.sub(r"\s+", "", raw_text))
    if non_ws < max(60, min(page_count, 5) * 35):
        try:
            proc = subprocess.run(
                ["pdftotext", "-layout", "-", "-"],
                input=raw_bytes,
                capture_output=True,
                timeout=25,
                check=False,
            )
            if proc.returncode == 0:
                alt = proc.stdout.decode("utf-8", errors="replace").strip()
                if len(re.sub(r"\s+", "", alt)) > non_ws:
                    raw_text = alt
                    non_ws = len(re.sub(r"\s+", "", alt))
        except OSError:
            pass

    is_scanned = non_ws < max(50, max(1, min(page_count, 5)) * 30)
    scrubbed, redactions = scrub_pii(raw_text)
    return {
        "page_count": page_count,
        "is_scanned": is_scanned,
        "scrubbed_text": scrubbed[:80_000],
        "pii_redactions": redactions,
    }


_MONEY_TOKEN_RE = re.compile(r"\$?\(?-?(?:\d{1,3}(?:,\d{3})+|\d+\.\d{2}|\d{3,})(?:\.\d{2})?\)?")


def _find_money_near(text: str, patterns: list[str]) -> float | None:
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            # Prefer the rightmost formatted money token on the matched line (skips embedded line refs like "lines 22 and 23")
            line_end = text.find("\n", m.start())
            snippet = text[m.start() : (len(text) if line_end == -1 else line_end)]
            tokens = _MONEY_TOKEN_RE.findall(snippet[len(m.group(0)) - len(m.group(1)) :])
            raw = (tokens[-1] if tokens else m.group(1)).replace("$", "").replace(",", "").strip()
            neg = raw.startswith("(") and raw.endswith(")")
            raw = raw.strip("()")
            try:
                val = float(raw)
                return round(-val if neg else val, 2)
            except ValueError:
                continue
    return None


def parse_tax_text_locally(scrubbed_text: str, filename: str = "") -> dict[str, Any]:
    """Deterministic local regex extraction from PII-scrubbed tax-form text (no LLM required)."""
    haystack = f"{filename}\n{scrubbed_text}"
    low = haystack.lower()

    is_payment_conf = bool(
        re.search(
            r"\b(irs\s+direct\s+pay|eftps|ftb\s+web\s+pay|web\s+pay\s+confirmation|1040-?es|540-?es|it-?2105|payment\s+confirmation)\b",
            low,
        )
    )
    has_1040 = bool(re.search(r"\b(form\s*1040(?!-?es)\b|u\.?s\.?\s+individual\s+income\s+tax\s+return)\b", low))
    has_ca540 = bool(re.search(r"\b(california\s+resident\s+income\s+tax\s+return|form\s*540(?!-?es)\b|540nr\b)\b", low))
    has_ny201 = bool(re.search(r"\b(form\s*it-?20[13]|new\s+york\s+state\s+resident\s+income\s+tax\s+return)\b", low))

    form_type = "Other"
    if is_payment_conf and not (has_1040 or has_ca540 or has_ny201):
        form_type = "Payment-Confirmation"
    elif has_1040:
        form_type = "Prior-1040"
    elif has_ca540:
        form_type = "CA-540"
    elif has_ny201:
        form_type = "NY-IT-201"
    elif re.search(r"\b(form\s*w-?2|wage\s+and\s+tax\s+statement)\b", low):
        form_type = "W-2"
    elif re.search(r"\b1099-?div\b|dividends\s+and\s+distributions", low):
        form_type = "1099-DIV"
    elif re.search(r"\b1099-?int\b|interest\s+income", low):
        form_type = "1099-INT"
    elif re.search(r"\b1099-?b\b|proceeds\s+from\s+broker", low):
        form_type = "1099-B"
    elif re.search(r"\b1099-?r\b|distributions\s+from\s+pensions", low):
        form_type = "1099-R"
    elif re.search(r"\bform\s*1098\b|mortgage\s+interest\s+statement", low):
        form_type = "1098"
    elif re.search(r"\b(donor[- ]advised|daf|schwab\s+charitable|fidelity\s+charitable)\b", low):
        form_type = "DAF-Receipt"
    elif re.search(r"\b(501\(c\)\(3\)|charitable\s+contribution|no\s+goods\s+or\s+services)\b", low):
        form_type = "Charity-Receipt"
    elif re.search(r"\b(non-primary\s+residence|pied[- ]a[- ]terre|nyc\s+department\s+of\s+finance|notice\s+of\s+property\s+value)\b", low):
        form_type = "NYC-DOF-Notice"
    elif re.search(r"\b(form\s*568|form\s*3522|llc\s+return\s+of\s+income)\b", low):
        form_type = "CA-568"
    elif is_payment_conf:
        form_type = "Payment-Confirmation"

    yr_m = re.search(r"\b(202[3-9])\b", haystack[:2000])
    tax_year = int(yr_m.group(1)) if yr_m else None

    issuer = Path(filename or "Tax Document").stem.replace("_", " ").replace("-", " ").strip()[:80]
    if form_type == "Prior-1040":
        issuer = f"IRS Form 1040{(' + CA 540' if has_ca540 else '')}{(' + NY' if has_ny201 else '')}"
    elif form_type == "CA-540":
        issuer = "California FTB Form 540"
    elif form_type == "NY-IT-201":
        issuer = "New York DTF Form IT-201/203"
    else:
        m_issuer = re.search(
            r"(?i)(?:employer'?s?\s+name|payer'?s?\s+name|recipient'?s?\s+institution|organization)\s*[:#]\s*([^\n]{3,70})",
            scrubbed_text,
        )
        if m_issuer:
            issuer = scrub_text(m_issuer.group(1))[:80]

    suggested_income: list[dict[str, Any]] = []
    suggested_deductions: list[dict[str, Any]] = []
    suggested_payments: list[dict[str, Any]] = []
    prior_return_summary: dict[str, Any] | None = None
    notes: list[str] = []

    money_re = r"(\$?\(?-?[\d,]+(?:\.\d{2})?\)?)"

    if form_type in {"Prior-1040", "CA-540", "NY-IT-201"}:
        f_status = "single"
        if re.search(r"(?i)\bmarried\s+filing\s+jointly\b.*?(?:x|✓|checked|\[x\])", scrubbed_text):
            f_status = "mfj"
        elif re.search(r"(?i)\bhead\s+of\s+household\b.*?(?:x|✓|checked|\[x\])", scrubbed_text):
            f_status = "hoh"

        wages = _find_money_near(
            scrubbed_text,
            [
                rf"(?:line\s*1z\b|1z\s+add\s+lines\s+1a|total\s+wages)[^\d$\n]{{0,50}}{money_re}",
                rf"(?:line\s*1a\b|1a\s+total\s+amount\s+from\s+form\(?s?\)?\s*w-?2)[^\d$\n]{{0,50}}{money_re}",
            ],
        )
        taxable_int = _find_money_near(
            scrubbed_text,
            [rf"(?:line\s*2b\b|2b\s+taxable\s+interest)[^\d$\n]{{0,45}}{money_re}"],
        )
        qual_div = _find_money_near(
            scrubbed_text,
            [rf"(?:line\s*3a\b|3a\s+qualified\s+dividends)[^\d$\n]{{0,45}}{money_re}"],
        )
        ord_div = _find_money_near(
            scrubbed_text,
            [rf"(?:line\s*3b\b|3b\s+ordinary\s+dividends)[^\d$\n]{{0,45}}{money_re}"],
        )
        cap_gain = _find_money_near(
            scrubbed_text,
            [rf"(?:line\s*7\b|7\s+capital\s+gain\s+or\s+\(loss\))[^\d$\n]{{0,45}}{money_re}"],
        )
        fed_agi = _find_money_near(
            scrubbed_text,
            [rf"(?:line\s*11\b|11\s+adjusted\s+gross\s+income|adjusted\s+gross\s+income\s*\(?agi\)?)[^\d$\n]{{0,55}}{money_re}"],
        )
        fed_ded = _find_money_near(
            scrubbed_text,
            [rf"(?:line\s*12\b|12\s+standard\s+deduction\s+or\s+itemized)[^\d$\n]{{0,65}}{money_re}"],
        )
        fed_total_tax = _find_money_near(
            scrubbed_text,
            [rf"(?:line\s*24\b|24\s+add\s+lines\s+22\s+and\s+23.*?total\s+tax|total\s+tax\s*\(line\s*24\))[^\d$\n]{{0,50}}{money_re}"],
        )
        fed_withheld = _find_money_near(
            scrubbed_text,
            [rf"(?:line\s*25d\b|25d\s+add\s+lines\s+25a|federal\s+income\s+tax\s+withheld)[^\d$\n]{{0,55}}{money_re}"],
        )
        fed_est_paid = _find_money_near(
            scrubbed_text,
            [rf"(?:line\s*26\b|26\s+\d{{4}}\s+estimated\s+tax\s+payments)[^\d$\n]{{0,60}}{money_re}"],
        )
        sch_a_prop = _find_money_near(
            scrubbed_text,
            [rf"(?:5b\s+state\s+and\s+local\s+real\s+estate\s+taxes|real\s+estate\s+taxes)[^\d$\n]{{0,45}}{money_re}"],
        )
        sch_a_mort = _find_money_near(
            scrubbed_text,
            [rf"(?:8a\s+home\s+mortgage\s+interest|home\s+mortgage\s+interest\s+and\s+points)[^\d$\n]{{0,55}}{money_re}"],
        )
        sch_a_char_cash = _find_money_near(
            scrubbed_text,
            [rf"(?:11\s+gifts\s+by\s+cash\s+or\s+check|gifts\s+by\s+cash\s+or\s+check)[^\d$\n]{{0,45}}{money_re}"],
        )
        sch_a_char_stock = _find_money_near(
            scrubbed_text,
            [rf"(?:12\s+other\s+than\s+by\s+cash\s+or\s+check|other\s+than\s+by\s+cash\s+or\s+check)[^\d$\n]{{0,45}}{money_re}"],
        )
        ca_total_tax = _find_money_near(
            scrubbed_text,
            [rf"(?:ca\s+total\s+tax|form\s*540[^\n]{{0,40}}total\s+tax|line\s*64\s+total\s+tax)[^\d$\n]{{0,45}}{money_re}"],
        )
        ca_treasury_sub = _find_money_near(
            scrubbed_text,
            [rf"(?:u\.?s\.?\s+treasury\s+(?:interest|obligations)\s+subtraction|treasury\s+interest\s+exempt)[^\d$\n]{{0,45}}{money_re}"],
        )
        ny_total_tax = _find_money_near(
            scrubbed_text,
            [rf"(?:ny\s+total\s+tax|total\s+new\s+york\s+state\s+and\s+city\s+tax|line\s*62\s+total)[^\d$\n]{{0,45}}{money_re}"],
        )
        cap_loss_cf = _find_money_near(
            scrubbed_text,
            [rf"(?:capital\s+loss\s+carry(?:over|forward)\s+(?:to\s+next\s+year|to\s+202\d))[^\d$\n]{{0,45}}{money_re}"],
        )
        char_cf = _find_money_near(
            scrubbed_text,
            [rf"(?:charitable\s+contribution\s+carry(?:over|forward))[^\d$\n]{{0,45}}{money_re}"],
        )

        if wages:
            suggested_income.append(
                {
                    "category": "w2",
                    "label": f"Form 1040 Line 1z Wages ({tax_year or 'Prior'})",
                    "payer": "Form 1040",
                    "amount_usd": abs(wages),
                    "fed_withheld_usd": abs(fed_withheld or 0.0),
                    "ca_withheld_usd": 0.0,
                    "ny_withheld_usd": 0.0,
                    "nyc_withheld_usd": 0.0,
                }
            )
        if taxable_int:
            treas = min(abs(taxable_int), abs(ca_treasury_sub or 0.0))
            bank = round(abs(taxable_int) - treas, 2)
            if treas > 0:
                suggested_income.append(
                    {"category": "interest_treasury", "label": "Form 1040 Line 2b U.S. Treasury Interest", "payer": "Form 1040 / Sch. CA", "amount_usd": treas}
                )
            if bank > 0:
                suggested_income.append(
                    {"category": "interest_bank", "label": "Form 1040 Line 2b Taxable Interest", "payer": "Form 1040", "amount_usd": bank}
                )
        if qual_div:
            suggested_income.append(
                {"category": "div_qualified", "label": "Form 1040 Line 3a Qualified Dividends", "payer": "Form 1040", "amount_usd": abs(qual_div)}
            )
        if ord_div and abs(ord_div) > abs(qual_div or 0.0):
            non_q = round(abs(ord_div) - abs(qual_div or 0.0), 2)
            if non_q > 0:
                suggested_income.append(
                    {"category": "div_ordinary", "label": "Form 1040 Line 3b Non-Qualified Dividends", "payer": "Form 1040", "amount_usd": non_q}
                )
        if cap_gain is not None and cap_gain != 0.0:
            suggested_income.append(
                {"category": "ltcg", "label": "Form 1040 Line 7 Net Capital Gain / (Loss)", "payer": "Form 1040 / Sch. D", "amount_usd": cap_gain}
            )

        if sch_a_prop:
            suggested_deductions.append(
                {"category": "property_tax", "label": "Schedule A Line 5b Property Taxes", "recipient": "Schedule A", "amount_usd": abs(sch_a_prop), "receipt_verified": True}
            )
        if sch_a_mort:
            suggested_deductions.append(
                {"category": "mortgage_interest", "label": "Schedule A Line 8a Mortgage Interest", "recipient": "Schedule A", "amount_usd": abs(sch_a_mort), "receipt_verified": True}
            )
        if sch_a_char_stock:
            suggested_deductions.append(
                {"category": "charity_stock", "label": "Schedule A Line 12 Non-Cash / DAF Stock", "recipient": "Schedule A", "amount_usd": abs(sch_a_char_stock), "receipt_verified": True}
            )
        if sch_a_char_cash:
            suggested_deductions.append(
                {"category": "charity_cash", "label": "Schedule A Line 11 Cash Charity", "recipient": "Schedule A", "amount_usd": abs(sch_a_char_cash), "receipt_verified": True}
            )

        if fed_est_paid and fed_est_paid > 0:
            suggested_payments.append(
                {"jurisdiction": "federal", "payment_type": "estimated_q4", "pay_date": f"{tax_year or 2025}-12-31", "amount_usd": abs(fed_est_paid), "memo": "Form 1040 Line 26 Estimated Payments"}
            )

        prior_return_summary = {
            "return_year": tax_year or 2025,
            "filing_status": f_status,
            "fed_agi_usd": abs(fed_agi) if fed_agi is not None else None,
            "fed_total_tax_usd": abs(fed_total_tax) if fed_total_tax is not None else None,
            "fed_deduction_usd": abs(fed_ded) if fed_ded is not None else None,
            "ca_total_tax_usd": abs(ca_total_tax) if ca_total_tax is not None else None,
            "ny_total_tax_usd": abs(ny_total_tax) if ny_total_tax is not None else None,
            "treasury_interest_usd": abs(ca_treasury_sub) if ca_treasury_sub is not None else None,
            "capital_loss_carryforward_usd": abs(cap_loss_cf) if cap_loss_cf is not None else 0.0,
            "charitable_carryforward_usd": abs(char_cf) if char_cf is not None else 0.0,
        }
        notes.append(f"Prior-year return summary parsed ({form_type})")

    elif form_type == "W-2":
        wages = _find_money_near(
            scrubbed_text,
            [rf"(?:box\s*1\b|wages,\s*tips,\s*other\s*comp(?:ensation)?\.?)[^\d$\n]{{0,30}}{money_re}"],
        )
        fed_wh = _find_money_near(
            scrubbed_text,
            [rf"(?:box\s*2\b|federal\s+income\s+tax\s+withheld)[^\d$\n]{{0,30}}{money_re}"],
        )
        state_wh = _find_money_near(
            scrubbed_text,
            [rf"(?:box\s*17\b|state\s+income\s+tax)[^\d$\n]{{0,30}}{money_re}"],
        )
        local_wh = _find_money_near(
            scrubbed_text,
            [rf"(?:box\s*19\b|local\s+income\s+tax)[^\d$\n]{{0,30}}{money_re}"],
        )
        is_ny = bool(re.search(r"\b(NY|NYC|New York)\b", scrubbed_text))
        if wages:
            suggested_income.append(
                {
                    "category": "w2",
                    "label": f"W-2 Wages ({issuer})",
                    "payer": issuer,
                    "amount_usd": abs(wages),
                    "fed_withheld_usd": abs(fed_wh or 0.0),
                    "ca_withheld_usd": 0.0 if is_ny else abs(state_wh or 0.0),
                    "ny_withheld_usd": abs(state_wh or 0.0) if is_ny else 0.0,
                    "nyc_withheld_usd": abs(local_wh or 0.0) if is_ny else 0.0,
                }
            )
    elif form_type == "1099-INT":
        bank_int = _find_money_near(
            scrubbed_text,
            [rf"(?:box\s*1\b|interest\s+income)[^\d$\n]{{0,30}}{money_re}"],
        )
        us_treas = _find_money_near(
            scrubbed_text,
            [rf"(?:box\s*3\b|u\.?s\.?\s+savings\s+bonds\s+and\s+treasury|treasury\s+obligations)[^\d$\n]{{0,30}}{money_re}"],
        )
        if bank_int:
            suggested_income.append(
                {"category": "interest_bank", "label": f"1099-INT Bank Interest ({issuer})", "payer": issuer, "amount_usd": abs(bank_int)}
            )
        if us_treas:
            suggested_income.append(
                {"category": "interest_treasury", "label": f"1099-INT U.S. Treasury ({issuer})", "payer": issuer, "amount_usd": abs(us_treas)}
            )
    elif form_type == "1099-DIV":
        ord_div = _find_money_near(
            scrubbed_text,
            [rf"(?:box\s*1a\b|total\s+ordinary\s+dividends)[^\d$\n]{{0,30}}{money_re}"],
        )
        qual_div = _find_money_near(
            scrubbed_text,
            [rf"(?:box\s*1b\b|qualified\s+dividends)[^\d$\n]{{0,30}}{money_re}"],
        )
        if qual_div:
            suggested_income.append(
                {"category": "div_qualified", "label": f"1099-DIV Qualified Dividends ({issuer})", "payer": issuer, "amount_usd": abs(qual_div)}
            )
        if ord_div and ord_div > (qual_div or 0.0):
            non_qual = round(abs(ord_div) - abs(qual_div or 0.0), 2)
            if non_qual > 0:
                suggested_income.append(
                    {"category": "div_ordinary", "label": f"1099-DIV Non-Qualified Dividends ({issuer})", "payer": issuer, "amount_usd": non_qual}
                )
    elif form_type == "1098":
        mort = _find_money_near(
            scrubbed_text,
            [rf"(?:box\s*1\b|mortgage\s+interest\s+received)[^\d$\n]{{0,30}}{money_re}"],
        )
        prop_tax = _find_money_near(
            scrubbed_text,
            [rf"(?:real\s+estate\s+tax|property\s+tax)[^\d$\n]{{0,30}}{money_re}"],
        )
        if mort:
            suggested_deductions.append(
                {"category": "mortgage_interest", "label": f"1098 Mortgage Interest ({issuer})", "recipient": issuer, "amount_usd": abs(mort), "receipt_verified": True}
            )
        if prop_tax:
            suggested_deductions.append(
                {"category": "property_tax", "label": f"Property Tax ({issuer})", "recipient": issuer, "amount_usd": abs(prop_tax), "receipt_verified": True}
            )
    elif form_type in {"DAF-Receipt", "Charity-Receipt"}:
        amt = _find_money_near(
            scrubbed_text,
            [rf"(?:fair\s+market\s+value|total\s+(?:contribution|gift|donation)|amount)[^\d$\n]{{0,30}}{money_re}"],
        )
        if amt:
            cat = "charity_stock" if re.search(r"\b(shares|securities|stock|fmv)\b", low) else "charity_cash"
            suggested_deductions.append(
                {"category": cat, "label": f"Charitable Gift ({issuer})", "recipient": issuer, "amount_usd": abs(amt), "receipt_verified": True}
            )
    elif form_type == "NYC-DOF-Notice":
        dof_val = _find_money_near(
            scrubbed_text,
            [rf"(?:market\s+value|estimated\s+market\s+value|dof\s+value)[^\d$\n]{{0,30}}{money_re}"],
        )
        if dof_val:
            notes.append(f"Detected NYC DOF Market Value: ${dof_val:,.0f}")
    elif form_type == "Payment-Confirmation":
        pay_amt = _find_money_near(
            scrubbed_text,
            [rf"(?:payment\s+amount|amount\s+paid|total\s+payment|amount)[^\d$\n]{{0,30}}{money_re}"],
        )
        jur = (
            "ca"
            if re.search(r"\b(ftb|franchise\s+tax|540-?es|california)\b", low)
            else "ny"
            if re.search(r"\b(ny\s+dtf|new\s+york|it-?2105)\b", low)
            else "federal"
        )
        dt_m = re.search(r"\b(202[4-9]-\d{2}-\d{2})\b", scrubbed_text)
        pay_dt = dt_m.group(1) if dt_m else ""
        if pay_amt and pay_amt > 0:
            suggested_payments.append(
                {
                    "tax_year": tax_year,
                    "jurisdiction": jur,
                    "payment_type": "estimated_q4" if (pay_dt and pay_dt[5:7] == "01") else "estimated_q1",
                    "pay_date": pay_dt,
                    "amount_usd": abs(pay_amt),
                    "memo": f"{issuer} payment confirmation",
                }
            )

    return {
        "form_type": form_type,
        "tax_year": tax_year,
        "issuer": issuer or "Tax Document",
        "suggested_income": suggested_income,
        "suggested_deductions": suggested_deductions,
        "suggested_payments": suggested_payments,
        "prior_return_summary": prior_return_summary,
        "notes": "; ".join(notes),
        "extractor_mode": "local_regex",
    }
