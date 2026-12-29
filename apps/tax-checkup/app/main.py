from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import re
from datetime import UTC, date, datetime
from email.parser import BytesParser
from email.policy import default as email_default_policy
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.agent_runner import DockerAgyRunner, TaxAgentRunner
from app.auth import SESSION_COOKIE, SESSION_MAX_AGE, AuthError, TokenSigner, verify_google_credential
from app.bridges import create_bridge_hub, fetch_all_bridges
from app.config import Settings, get_suite_apps_for_user, load_settings
from app.db import Database, new_id
from app.extractor import (
    ENTITY_EXTRACT_SCHEMA,
    ENTITY_EXTRACT_SYSTEM_PROMPT,
    ExtractionError,
    extract_tax_document,
    postprocess_entity_extraction,
)
from app.privacy import scrub_text
from app.prompts import (
    build_advisor_prompt,
    export_advisor_workspace,
)
from app.proposals import TaxProposalContext, build_proposal_registry
from app.tax_engine import (
    compute_tax_return,
    list_supported_tax_years,
    run_what_if_scenario,
    simulate_daf_bunching,
)
from toolbox_core.agent_runner import format_sse_event
from toolbox_core.auth import install_origin_csrf_middleware
from toolbox_core.bootstrap import register_bootstrap_routes
from toolbox_core.config import touch_activity
from toolbox_core.gemini_extract import register_extract_endpoint
from toolbox_core.proposals import ProposalError, ProposalUndoExpiredError
from toolbox_core.ui import (
    manifest_response,
    mount_app_static,
    mount_toolbox_ui,
    sw_response,
    toolbox_ui_head_tags,
)

logger = logging.getLogger("tax_checkup.main")

STATIC_DIR = Path(__file__).resolve().parent / "static"

CHAT_ATTACHMENT_MAX_BYTES = 20 * 1024 * 1024
CHAT_ATTACHMENT_MAX_EDGE = 2200
CHAT_ATTACHMENT_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".heif"})
CHAT_ATTACHMENT_MIME_TO_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/heic": ".heic",
    "image/heif": ".heif",
}
_SAFE_ATT_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _looks_like_valid_image(raw: bytes, ext: str) -> bool:
    if ext == ".png":
        return raw.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in {".jpg", ".jpeg"}:
        return raw.startswith(b"\xff\xd8\xff")
    if ext == ".gif":
        return raw.startswith((b"GIF87a", b"GIF89a"))
    if ext == ".webp":
        return len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"
    return False


def _save_chat_attachment(att_dir: Path, original_name: str, raw: bytes, content_type: str = "") -> dict[str, Any]:
    """Validate, EXIF-orient, resize if huge, and persist a pasted/uploaded screenshot for the AI Advisor."""
    if not raw:
        raise HTTPException(status_code=400, detail="Attached image is empty.")
    if len(raw) > CHAT_ATTACHMENT_MAX_BYTES:
        raise HTTPException(status_code=413, detail="Attached image exceeds the 20 MiB limit.")

    base = Path(original_name or "screenshot.png").name
    ext = Path(base).suffix.lower()
    clean_mime = (content_type or "").split(";")[0].strip().lower()
    if ext not in CHAT_ATTACHMENT_EXTS:
        ext = CHAT_ATTACHMENT_MIME_TO_EXT.get(clean_mime, "")
    if ext not in CHAT_ATTACHMENT_EXTS:
        raise HTTPException(
            status_code=400,
            detail="Only image screenshots (PNG, JPEG, WebP, GIF) can be attached in the Advisor. Drop PDFs in the Documents tab for local PII scrubbing.",
        )

    stem = _SAFE_ATT_NAME_RE.sub("-", Path(base).stem).strip(".-_")[:64] or "screenshot"
    out_ext = ".jpg" if ext == ".jpeg" else ext
    payload = raw
    out_mime = CHAT_ATTACHMENT_MIME_TO_EXT.get(clean_mime) and clean_mime or (mimetypes.guess_type(f"x{out_ext}")[0] or "image/png")

    pil_available = False
    try:
        try:
            import pillow_heif  # type: ignore[import-not-found]

            pillow_heif.register_heif_opener()
        except ImportError:
            pass
        from PIL import Image, ImageOps  # type: ignore[import-not-found]

        pil_available = True
    except ImportError:
        Image = None  # type: ignore[assignment]
        ImageOps = None  # type: ignore[assignment]

    if pil_available:
        try:
            with Image.open(BytesIO(raw)) as img:
                img = ImageOps.exif_transpose(img)
                needs_resize = max(img.size) > CHAT_ATTACHMENT_MAX_EDGE
                if needs_resize:
                    img.thumbnail((CHAT_ATTACHMENT_MAX_EDGE, CHAT_ATTACHMENT_MAX_EDGE), Image.Resampling.LANCZOS)
                if ext in {".heic", ".heif"} or (ext in {".jpg", ".jpeg"} and needs_resize):
                    buf = BytesIO()
                    img.convert("RGB").save(buf, format="JPEG", quality=88, optimize=True)
                    payload, out_ext, out_mime = buf.getvalue(), ".jpg", "image/jpeg"
                elif ext == ".png" and needs_resize:
                    buf = BytesIO()
                    img.save(buf, format="PNG", optimize=True)
                    payload, out_ext, out_mime = buf.getvalue(), ".png", "image/png"
                elif ext == ".webp" and needs_resize:
                    buf = BytesIO()
                    img.save(buf, format="WEBP", quality=88)
                    payload, out_ext, out_mime = buf.getvalue(), ".webp", "image/webp"
                elif ext == ".jpeg":
                    out_ext, out_mime = ".jpg", "image/jpeg"
                else:
                    out_mime = mimetypes.guess_type(f"x{out_ext}")[0] or "image/png"
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Could not decode attached image.") from exc
    else:
        if ext in {".heic", ".heif"}:
            raise HTTPException(status_code=400, detail="HEIC conversion requires Pillow on this server.")
        if not _looks_like_valid_image(raw, ext):
            raise HTTPException(status_code=400, detail="Could not decode attached image.")

    att_dir.mkdir(parents=True, exist_ok=True)
    candidate = f"{stem}{out_ext}"
    counter = 2
    while (att_dir / candidate).exists():
        candidate = f"{stem}-{counter}{out_ext}"
        counter += 1
    target = att_dir / candidate
    target.write_bytes(payload)
    return {
        "filename": candidate,
        "mime": out_mime,
        "size_bytes": len(payload),
        "url": f"/api/chat/attachments/{candidate}",
    }


async def _parse_form_and_files(request: Request) -> tuple[dict[str, str], list[tuple[str, str, bytes, str]]]:
    """Parse multipart/form-data or x-www-form-urlencoded cleanly with stdlib fallback (no python-multipart required).

    Returns ``(fields_dict, files_list)`` where each file tuple is
    ``(field_name, filename, raw_bytes, content_type)``.
    """
    content_type = (request.headers.get("content-type") or "").strip()
    low_ct = content_type.lower()
    fields: dict[str, str] = {}
    files: list[tuple[str, str, bytes, str]] = []

    if "application/json" in low_ct:
        try:
            body = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON request body.") from exc
        if isinstance(body, dict):
            for k, v in body.items():
                if v is not None:
                    fields[str(k)] = str(v)
        return fields, files

    if "multipart/form-data" in low_ct or "application/x-www-form-urlencoded" in low_ct:
        try:
            form = await request.form()
            for key, value in form.multi_items():
                if hasattr(value, "read"):
                    raw = await value.read()
                    files.append(
                        (
                            str(key),
                            str(getattr(value, "filename", "") or ""),
                            raw,
                            str(getattr(value, "content_type", "") or ""),
                        )
                    )
                else:
                    fields[str(key)] = str(value)
            return fields, files
        except (RuntimeError, AssertionError) as exc:
            if "python-multipart" not in str(exc):
                raise HTTPException(status_code=400, detail="Could not parse form payload.") from exc

        raw_body = await request.body()
        if "multipart/form-data" in low_ct:
            header_bytes = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1")
            msg = BytesParser(policy=email_default_policy).parsebytes(header_bytes + raw_body)
            if msg.is_multipart():
                for part in msg.iter_parts():
                    disp_name = (part.get_param("name", header="content-disposition") or "").strip()
                    part_filename = part.get_filename() or ""
                    payload = part.get_payload(decode=True) or b""
                    if part_filename or disp_name in {"file", "files", "image", "media"}:
                        files.append(
                            (
                                disp_name,
                                part_filename,
                                payload,
                                part.get_content_type() or "",
                            )
                        )
                    elif disp_name:
                        fields[disp_name] = payload.decode("utf-8", errors="replace")
            return fields, files

        parsed_qs = parse_qs(raw_body.decode("utf-8", errors="replace"), keep_blank_values=True)
        for k, vals in parsed_qs.items():
            if vals:
                fields[str(k)] = vals[0]
        return fields, files

    return fields, files


def _parse_bool_flag(raw: Any, default: bool = False) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    s = str(raw).strip().lower()
    if s in {"1", "true", "yes", "on"}:
        return True
    if s in {"0", "false", "no", "off", ""}:
        return False
    return default


def _resolve_chat_attachment(att_dir: Path, filename: str) -> Path | None:
    if not filename or "/" in filename or "\\" in filename or filename.startswith("."):
        return None
    root = att_dir.resolve()
    target = (root / filename).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    if not target.is_file() or target.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
        return None
    return target


# ── Pydantic Request Models ──────────────────────────────────────────────────


class GoogleAuthRequest(BaseModel):
    credential: str


class DevLoginRequest(BaseModel):
    email: str = ""


class ProfileUpdateRequest(BaseModel):
    filing_status: str | None = None
    residency_mode: str | None = None
    nyc_resident: bool | None = None
    move_date: str | None = None
    ca_days: int | None = Field(default=None, ge=0, le=366)
    ny_days: int | None = Field(default=None, ge=0, le=366)
    prior_year_fed_agi: float | None = Field(default=None, ge=0.0)
    prior_year_fed_tax: float | None = Field(default=None, ge=0.0)
    prior_year_ca_tax: float | None = Field(default=None, ge=0.0)
    prior_year_ny_tax: float | None = Field(default=None, ge=0.0)
    capital_loss_carryforward_usd: float | None = Field(default=None, ge=0.0)
    charitable_carryforward_usd: float | None = Field(default=None, ge=0.0)
    nyc_pied_a_terre_enabled: bool | None = None
    nyc_property_class: str | None = None
    nyc_dof_market_value_usd: float | None = Field(default=None, ge=0.0)
    nyc_exempt_reason: str | None = None
    tax_notes: str | None = Field(default=None, max_length=16000)


class IncomeCreateRequest(BaseModel):
    tax_year: int = Field(default=2026, ge=2024, le=2030)
    category: str = "w2"
    label: str = Field(..., min_length=1, max_length=140)
    payer: str = Field(default="", max_length=100)
    amount_usd: float = 0.0
    fed_withheld_usd: float = Field(default=0.0, ge=0.0)
    ca_withheld_usd: float = Field(default=0.0, ge=0.0)
    ny_withheld_usd: float = Field(default=0.0, ge=0.0)
    nyc_withheld_usd: float = Field(default=0.0, ge=0.0)
    state_source: str = "auto"
    event_date: str = ""
    memo: str = Field(default="", max_length=400)


class IncomeUpdateRequest(BaseModel):
    category: str | None = None
    label: str | None = Field(default=None, max_length=140)
    payer: str | None = Field(default=None, max_length=100)
    amount_usd: float | None = None
    fed_withheld_usd: float | None = Field(default=None, ge=0.0)
    ca_withheld_usd: float | None = Field(default=None, ge=0.0)
    ny_withheld_usd: float | None = Field(default=None, ge=0.0)
    nyc_withheld_usd: float | None = Field(default=None, ge=0.0)
    state_source: str | None = None
    event_date: str | None = None
    memo: str | None = Field(default=None, max_length=400)


class DeductionCreateRequest(BaseModel):
    tax_year: int = Field(default=2026, ge=2024, le=2030)
    category: str = "charity_cash"
    label: str = Field(..., min_length=1, max_length=140)
    recipient: str = Field(default="", max_length=100)
    amount_usd: float = Field(..., ge=0.0)
    cost_basis_usd: float | None = Field(default=None, ge=0.0)
    event_date: str = ""
    receipt_verified: bool = False
    memo: str = Field(default="", max_length=400)


class DeductionUpdateRequest(BaseModel):
    category: str | None = None
    label: str | None = Field(default=None, max_length=140)
    recipient: str | None = Field(default=None, max_length=100)
    amount_usd: float | None = Field(default=None, ge=0.0)
    cost_basis_usd: float | None = Field(default=None, ge=0.0)
    event_date: str | None = None
    receipt_verified: bool | None = None
    memo: str | None = Field(default=None, max_length=400)


class PaymentCreateRequest(BaseModel):
    tax_year: int = Field(default=2026, ge=2024, le=2030)
    jurisdiction: str = "federal"
    payment_type: str = "estimated_q1"
    pay_date: str = ""
    amount_usd: float = Field(..., ge=0.0)
    memo: str = Field(default="", max_length=300)


class PaymentUpdateRequest(BaseModel):
    tax_year: int | None = Field(default=None, ge=2024, le=2030)
    jurisdiction: str | None = None
    payment_type: str | None = None
    pay_date: str | None = None
    amount_usd: float | None = Field(default=None, ge=0.0)
    memo: str | None = Field(default=None, max_length=300)


class DocumentCreateRequest(BaseModel):
    tax_year: int = Field(default=2026, ge=2024, le=2030)
    form_type: str = "Other"
    issuer: str = Field(..., min_length=1, max_length=120)
    account_mask: str = Field(default="", max_length=24)
    status: str = "expected"
    received_date: str = ""
    notes: str = Field(default="", max_length=400)


class DocumentUpdateRequest(BaseModel):
    form_type: str | None = None
    issuer: str | None = Field(default=None, max_length=120)
    account_mask: str | None = Field(default=None, max_length=24)
    status: str | None = None
    received_date: str | None = None
    notes: str | None = Field(default=None, max_length=400)


class SideEntityCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    entity_type: str = "single_member_llc"
    formation_state: str = Field(default="CA", max_length=20)
    ca_nexus: bool = True
    ny_nexus: bool = False
    tax_treatment: str = "hobby_unreported"
    gross_revenue_usd: float = Field(default=0.0, ge=0.0)
    expenses_usd: float = Field(default=0.0, ge=0.0)
    ca_568_status: str = "pending"
    ca_sos_cancelled_date: str = ""
    renewal_due_date: str = ""
    notes: str = Field(default="", max_length=600)


class SideEntityUpdateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    entity_type: str | None = None
    formation_state: str | None = Field(default=None, max_length=20)
    ca_nexus: bool | None = None
    ny_nexus: bool | None = None
    tax_treatment: str | None = None
    gross_revenue_usd: float | None = Field(default=None, ge=0.0)
    expenses_usd: float | None = Field(default=None, ge=0.0)
    ca_568_status: str | None = None
    ca_sos_cancelled_date: str | None = None
    renewal_due_date: str | None = None
    notes: str | None = Field(default=None, max_length=600)


class MoveStepCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=160)
    detail: str = Field(default="", max_length=500)
    category: str = Field(default="tax_deadline", max_length=40)
    due_date: str = ""
    notes: str = Field(default="", max_length=500)


class MoveStepUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    detail: str | None = Field(default=None, max_length=500)
    category: str | None = Field(default=None, max_length=40)
    due_date: str | None = None
    completed: bool | None = None
    completed_date: str | None = None
    notes: str | None = Field(default=None, max_length=500)


class BunchingRequest(BaseModel):
    tax_year: int = Field(default=2026, ge=2024, le=2030)
    annual_giving_usd: float = Field(default=25000.0, ge=0.0, le=5_000_000.0)
    bunch_years: int = Field(default=3, ge=2, le=5)
    stock_basis_ratio: float = Field(default=0.25, ge=0.0, le=1.0)


class WhatIfRequest(BaseModel):
    tax_year: int = Field(default=2026, ge=2024, le=2030)
    residency_mode: str | None = None
    nyc_resident: bool | None = None
    move_date: str | None = None
    nyc_exempt_reason: str | None = None
    extra_ltcg_usd: float = 0.0
    extra_ltcg_source: str = "auto"
    roth_conversion_usd: float = Field(default=0.0, ge=0.0)
    roth_source: str = "auto"
    extra_daf_stock_usd: float = Field(default=0.0, ge=0.0)
    extra_charity_cash_usd: float = Field(default=0.0, ge=0.0)


class ScenarioCreateRequest(BaseModel):
    tax_year: int = Field(default=2026, ge=2024, le=2030)
    name: str = Field(..., min_length=1, max_length=120)
    params: dict[str, Any] = Field(default_factory=dict)
    notes: str = Field(default="", max_length=400)


class BridgeSyncRequest(BaseModel):
    tax_year: int = Field(default=2026, ge=2024, le=2030)
    source: str = "all"  # "giving" | "spending" | "portfolio" | "all"


class PriorReturnImportRequest(BaseModel):
    return_year: int = Field(default=2025, ge=2023, le=2029)
    active_tax_year: int = Field(default=2026, ge=2024, le=2030)
    form_type: str = "Prior-1040"
    filing_status: str | None = None
    replace_existing_year_items: bool = True
    seed_next_year_safe_harbor: bool = True
    prior_return_summary: dict[str, Any] = Field(default_factory=dict)
    suggested_income: list[dict[str, Any]] = Field(default_factory=list)
    suggested_deductions: list[dict[str, Any]] = Field(default_factory=list)
    suggested_payments: list[dict[str, Any]] = Field(default_factory=list)


class ClearDataRequest(BaseModel):
    scope: str = "sample"  # "sample" | "all"


class ChatStreamRequest(BaseModel):
    message: str = Field(default="", max_length=24000)
    thread_id: str = ""
    tax_year: int = Field(default=2026, ge=2024, le=2030)
    attachments: list[str] = Field(default_factory=list, max_length=8)
    context: dict[str, Any] = Field(default_factory=dict)


class ProposalApplyRequest(BaseModel):
    proposal_id: str = Field(..., min_length=1, max_length=120)
    tax_year: int = Field(default=2026, ge=2024, le=2030)


class ProposalBatchApplyRequest(BaseModel):
    proposal_ids: list[str] = Field(default_factory=list)
    tax_year: int = Field(default=2026, ge=2024, le=2030)


class ProposalDismissRequest(BaseModel):
    proposal_id: str | None = None
    proposal_ids: list[str] = Field(default_factory=list)
    reason: str = Field(default="", max_length=300)


# ── Helpers ──────────────────────────────────────────────────────────────────


def _touch_activity(settings: Settings) -> None:
    touch_activity(settings.activity_touch_path, data_dir=settings.data_dir)


def _build_ics_reminders(
    tax_year: int,
    origin: str,
    has_ca_llc: bool,
    nyc_pied_active: bool,
    checklist_steps: list[dict[str, Any]] | None = None,
) -> str:
    """Generate RFC 5545 .ics calendar reminders for Federal/CA/NY quarterly estimated taxes, CA/NYC deadlines, and dated checklist items."""
    now_stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    next_yr = tax_year + 1
    events = [
        (f"{tax_year}0415", f"Q1 Estimated Taxes — Fed + CA (30%) + NY ({tax_year})", "Federal 1040-ES Q1, CA Form 540-ES Q1 (30%), NY IT-2105 Q1 (25%)."),
        (f"{tax_year}0615", f"Q2 Estimated Taxes — Fed + CA (40%) + NY ({tax_year})", "Federal 1040-ES Q2, CA Form 540-ES Q2 (40%), NY IT-2105 Q2 (25%)."),
        (f"{tax_year}0915", f"Q3 Estimated Taxes — Fed + NY ({tax_year})", "Federal 1040-ES Q3 and NY IT-2105 Q3 (CA has 0% Q3 installment)."),
        (f"{tax_year}1115", f"Year-End Tax & DAF Bunching Checkup ({tax_year})", "Check SALT $505k cliff, 0.5% AGI charitable floor, DAF appreciated stock gift deadline, and CA vs. NYC timing."),
        (f"{next_yr}0115", f"Q4 Estimated Taxes — Fed + CA (30%) + NY ({tax_year})", "Final Q4 estimated payment for prior tax year."),
        (f"{next_yr}0415", f"Tax Filing Deadline — Fed 1040 + CA + NY ({tax_year})", "File Federal Form 1040, CA 540/540NR, and NY IT-201/IT-203 (or extensions)."),
    ]
    if has_ca_llc:
        events.append(
            (f"{tax_year}0415", f"CA LLC Form 3522 / Form 568 ($800 Annual Tax) — {tax_year}", "CA minimum $800 annual LLC tax due even at $0 gross revenue.")
        )
        events.append(
            (f"{tax_year}1215", f"CA SOS LLC Cancellation Cutoff Check ({tax_year})", "File Form LLC-4/7 before Dec 31 if winding down CA nexus to avoid next year's $800 CA minimum tax.")
        )
    if nyc_pied_active:
        events.append(
            (f"{next_yr}0315", "NYC DOF Primary Residence Exemption Check (Pied-à-Terre)", "Confirm NYC DOF primary-residence exemption filing once NYC domicile is established.")
        )
    for step in checklist_steps or []:
        if step.get("completed"):
            continue
        raw_due = str(step.get("due_date") or "").strip()[:10]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_due):
            desc = " ".join(p for p in (step.get("detail") or "", step.get("notes") or "") if p).strip()
            events.append((raw_due.replace("-", ""), f"Tax Action: {step.get('title') or 'Task'}", desc or "Tax Checkup checklist item."))

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Personal Toolbox//Tax Checkup//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ]
    for idx, (dt_str, summary, desc) in enumerate(events, start=1):
        uid = f"tax-checkup-{tax_year}-{idx}@toolbox.local"
        full_desc = f"{desc} Open Tax Checkup: {origin}"
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{uid}",
                f"DTSTAMP:{now_stamp}",
                f"DTSTART;VALUE=DATE:{dt_str}",
                f"SUMMARY:{summary}",
                f"DESCRIPTION:{full_desc}",
                "END:VEVENT",
            ]
        )
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


# ── App Factory ──────────────────────────────────────────────────────────────


def create_tax_app(
    settings: Settings | None = None,
    runner: DockerAgyRunner | None = None,
    bridge_fetcher: Any | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    signer = TokenSigner(cfg.app_secret_key)
    proposal_registry = build_proposal_registry()
    bridge_hub = create_bridge_hub(cfg)
    tax_capabilities: dict[str, Any] = {
        "advisor": True,
        "proposals": True,
        "proposal_undo": True,
        "multimodal_extract": True,
        "entity_extract": True,
        "bridges": ["portfolio", "giving", "spending"],
    }
    agy_runner = runner or TaxAgentRunner(
        cfg,
        proposal_registry=proposal_registry,
        bridge_hub=bridge_hub,
        capabilities=tax_capabilities,
    )
    get_bridges = bridge_fetcher or (lambda email, yr: fetch_all_bridges(cfg, email, yr))

    app = FastAPI(title="Tax Checkup", version="0.2.0")
    app.state.settings = cfg
    app.state.db = db
    app.state.runner = agy_runner
    app.state.proposal_registry = proposal_registry
    app.state.bridge_hub = bridge_hub

    install_origin_csrf_middleware(app, get_allowed_origins=(cfg.tax_origin,))
    mount_toolbox_ui(app)
    static_url = mount_app_static(app, STATIC_DIR)

    def get_current_user(request: Request) -> dict[str, Any]:
        token = request.cookies.get(SESSION_COOKIE)
        if not token:
            raise HTTPException(status_code=401, detail="Authentication required.")
        data = signer.verify_session(token)
        if not data:
            raise HTTPException(status_code=401, detail="Session expired. Please sign in again.")
        email = str(data.get("email") or "").strip().lower()
        live_role = cfg.role_for_email(email)
        if not live_role and not (cfg.dev_bypass_email and email == cfg.dev_bypass_email):
            raise HTTPException(status_code=403, detail="Access removed from allowlist.")
        role = live_role or str(data.get("role") or "admin")
        user = db.get_user(str(data["uid"]))
        if not user:
            raise HTTPException(status_code=401, detail="User record not found.")
        if user["role"] != role:
            db.update_user_role(user["id"], role)
            user["role"] = role
        _touch_activity(cfg)
        return user

    def _set_session_cookie(response: Response, user: dict[str, Any]) -> None:
        token = signer.sign_session(user["id"], user["email"], user["role"])
        response.set_cookie(
            key=SESSION_COOKIE,
            value=token,
            max_age=SESSION_MAX_AGE,
            httponly=True,
            secure=cfg.secure_cookies,
            samesite="lax",
            path="/",
        )

    def _suite_for_user(user: dict[str, Any]) -> dict[str, Any]:
        return get_suite_apps_for_user(
            email=user["email"],
            allowlist_file=cfg.allowlist_file,
            wake_origin=cfg.wake_origin,
            current_app_key="tax",
            base_domain=cfg.base_domain,
            user_role=str(user.get("role") or ""),
        )

    def _public_boot_config() -> dict[str, Any]:
        return {
            "app_name": "Tax Checkup",
            "google_oauth_client_id": cfg.google_oauth_client_id,
            "wake_origin": cfg.wake_origin,
            "base_domain": cfg.base_domain,
            "has_wake_hub": bool(cfg.wake_origin),
            "dev_bypass_enabled": bool(cfg.dev_bypass_email and not cfg.secure_cookies),
            "dev_bypass_email": cfg.dev_bypass_email if (cfg.dev_bypass_email and not cfg.secure_cookies) else "",
            "bridges_configured": {
                "portfolio": bool(cfg.portfolio_bridge_url and cfg.portfolio_bridge_token),
                "giving": bool(cfg.giving_bridge_url and cfg.giving_bridge_token),
                "spending": bool(cfg.spending_bridge_url and cfg.spending_bridge_token),
            },
            "sentry_frontend_dsn": cfg.sentry_frontend_dsn,
            "sentry_environment": cfg.sentry_environment,
            "sentry_release": cfg.sentry_release,
        }

    def _build_full_state(user: dict[str, Any], tax_year: int, *, include_bridges: bool = True) -> dict[str, Any]:
        uid = user["id"]
        profile = db.get_or_create_profile(uid, tax_year)
        income_items = db.list_income(uid, tax_year)
        deduction_items = db.list_deductions(uid, tax_year)
        payments = db.list_payments(uid, tax_year)
        documents = db.list_documents(uid, tax_year)
        entities = db.list_side_entities(uid)
        move_steps = db.list_move_checklist(uid)
        scenarios = db.list_scenarios(uid, tax_year)
        bridges = get_bridges(user["email"], tax_year) if include_bridges else {}

        comp = compute_tax_return(
            profile=profile,
            income_items=income_items,
            deduction_items=deduction_items,
            tax_payments=payments,
            giving_bridge=bridges.get("giving"),
            spending_bridge=bridges.get("spending"),
            side_entities=entities,
            data_dir=cfg.data_dir,
        )

        # Prior year comparison (full line-by-line if prior year has entries, or summary-only from profile safe-harbor fields)
        prior_income = db.list_income(uid, tax_year - 1)
        yoy_diff: dict[str, Any] | None = None

        def _yoy_row(key: str, label: str, prev: float, curr: float, *, unit: str = "usd") -> dict[str, Any]:
            delta = round(curr - prev, 2)
            pct = round((delta / abs(prev)) * 100.0, 1) if abs(prev) >= 1.0 else None
            return {"key": key, "label": label, "prior": round(prev, 2), "current": round(curr, 2), "delta": delta, "pct": pct, "unit": unit}

        if prior_income:
            prior_comp = compute_tax_return(
                profile=db.get_or_create_profile(uid, tax_year - 1),
                income_items=prior_income,
                deduction_items=db.list_deductions(uid, tax_year - 1),
                tax_payments=db.list_payments(uid, tax_year - 1),
                data_dir=cfg.data_dir,
            )
            p_inc, c_inc = prior_comp["income"], comp["income"]
            p_ded, c_ded = prior_comp["deductions"], comp["deductions"]
            p_fed, c_fed = prior_comp["federal"], comp["federal"]
            p_ca, c_ca = prior_comp["california"], comp["california"]
            p_ny, c_ny = prior_comp["new_york"], comp["new_york"]
            p_pied = p_ny["pied_a_terre"]["calendar_year_owed_usd"]
            c_pied = c_ny["pied_a_terre"]["calendar_year_owed_usd"]
            p_inv = p_inc["interest_bank"] + p_inc["interest_treasury"] + p_inc["div_ordinary"] + p_inc["div_qualified"]
            c_inv = c_inc["interest_bank"] + c_inc["interest_treasury"] + c_inc["div_ordinary"] + c_inc["div_qualified"]
            rows = [
                _yoy_row("fed_agi", "Federal AGI", p_inc["fed_agi_usd"], c_inc["fed_agi_usd"]),
                _yoy_row("w2", "W-2 Wages", p_inc["w2"], c_inc["w2"]),
                _yoy_row("inv", "Interest & Dividends", p_inv, c_inv),
                _yoy_row("cap", "Net Capital Gains / (Loss)", p_inc["net_capital_gain_or_loss_usd"], c_inc["net_capital_gain_or_loss_usd"]),
                _yoy_row("fed_ded", "Federal Deduction Used", p_ded["fed_deduction_used_usd"], c_ded["fed_deduction_used_usd"]),
                _yoy_row("charity", "Charitable Giving (Raw)", p_ded["total_charity_raw_usd"], c_ded["total_charity_raw_usd"]),
                _yoy_row("fed_tax", "Federal Total Tax", p_fed["total_tax_usd"], c_fed["total_tax_usd"]),
                _yoy_row("ca_tax", "California State Tax", p_ca["total_tax_usd"], c_ca["total_tax_usd"]),
                _yoy_row("ny_tax", "NY State + NYC Tax", p_ny["total_tax_usd"], c_ny["total_tax_usd"]),
            ]
            if p_pied > 0 or c_pied > 0:
                rows.append(_yoy_row("pied", "NYC Non-Primary Surcharge", p_pied, c_pied))
            rows.append(
                _yoy_row(
                    "total_tax",
                    "Combined Total Tax",
                    prior_comp["summary"]["grand_total_tax_incl_pied_usd"],
                    comp["summary"]["grand_total_tax_incl_pied_usd"],
                )
            )
            rows.append(
                _yoy_row(
                    "eff_rate",
                    "Effective Income Tax Rate",
                    prior_comp["summary"]["combined_effective_rate_pct"],
                    comp["summary"]["combined_effective_rate_pct"],
                    unit="pct",
                )
            )
            yoy_diff = {
                "mode": "full",
                "prior_year": tax_year - 1,
                "current_year": tax_year,
                "fed_agi_delta_usd": round(c_inc["fed_agi_usd"] - p_inc["fed_agi_usd"], 2),
                "fed_tax_delta_usd": round(c_fed["total_tax_usd"] - p_fed["total_tax_usd"], 2),
                "ca_tax_delta_usd": round(c_ca["total_tax_usd"] - p_ca["total_tax_usd"], 2),
                "ny_tax_delta_usd": round(c_ny["total_tax_usd"] - p_ny["total_tax_usd"], 2),
                "pied_delta_usd": round(c_pied - p_pied, 2),
                "total_tax_delta_usd": round(
                    comp["summary"]["grand_total_tax_incl_pied_usd"] - prior_comp["summary"]["grand_total_tax_incl_pied_usd"],
                    2,
                ),
                "rows": rows,
            }
        elif float(profile.get("prior_year_fed_agi") or 0) > 0 or float(profile.get("prior_year_fed_tax") or 0) > 0:
            p_agi = float(profile.get("prior_year_fed_agi") or 0.0)
            p_fed_t = float(profile.get("prior_year_fed_tax") or 0.0)
            p_ca_t = float(profile.get("prior_year_ca_tax") or 0.0)
            p_ny_t = float(profile.get("prior_year_ny_tax") or 0.0)
            p_tot = round(p_fed_t + p_ca_t + p_ny_t, 2)
            c_tot = comp["summary"]["grand_total_tax_incl_pied_usd"]
            rows = [
                _yoy_row("fed_agi", "Federal AGI", p_agi, comp["income"]["fed_agi_usd"]),
                _yoy_row("fed_tax", "Federal Total Tax", p_fed_t, comp["federal"]["total_tax_usd"]),
                _yoy_row("ca_tax", "California State Tax", p_ca_t, comp["california"]["total_tax_usd"]),
                _yoy_row("ny_tax", "NY State + NYC Tax", p_ny_t, comp["new_york"]["total_tax_usd"]),
                _yoy_row("total_tax", "Combined Total Tax", p_tot, c_tot),
            ]
            yoy_diff = {
                "mode": "summary_only",
                "prior_year": tax_year - 1,
                "current_year": tax_year,
                "fed_agi_delta_usd": round(comp["income"]["fed_agi_usd"] - p_agi, 2),
                "fed_tax_delta_usd": round(comp["federal"]["total_tax_usd"] - p_fed_t, 2),
                "ca_tax_delta_usd": round(comp["california"]["total_tax_usd"] - p_ca_t, 2),
                "ny_tax_delta_usd": round(comp["new_york"]["total_tax_usd"] - p_ny_t, 2),
                "pied_delta_usd": round(comp["new_york"]["pied_a_terre"]["calendar_year_owed_usd"], 2),
                "total_tax_delta_usd": round(c_tot - p_tot, 2),
                "rows": rows,
            }

        # Default bunching simulation seeded from actual charity total (or $25k)
        default_ann_giving = max(
            10000.0,
            float(comp["deductions"]["charity_cash"]) + float(comp["deductions"]["charity_stock"]),
        )
        bunching = simulate_daf_bunching(
            profile=profile,
            income_items=income_items,
            deduction_items=deduction_items,
            tax_payments=payments,
            annual_giving_usd=default_ann_giving,
            bunch_years=3,
            stock_basis_ratio=0.25,
            data_dir=cfg.data_dir,
        )

        # Evaluate saved scenarios deterministically
        evaluated_scenarios = []
        for sc in scenarios:
            res = run_what_if_scenario(
                profile=profile,
                income_items=income_items,
                deduction_items=deduction_items,
                tax_payments=payments,
                params=sc["params"],
                data_dir=cfg.data_dir,
            )
            evaluated_scenarios.append({**sc, "deltas": res["deltas"]})

        available_years = sorted(
            set(db.list_available_years(uid)) | set(list_supported_tax_years(cfg.data_dir)),
            reverse=True,
        )
        return {
            "tax_year": tax_year,
            "available_years": available_years,
            "is_sample_data": db.is_sample_active(uid, tax_year),
            "has_any_income": len(income_items) > 0,
            "profile": profile,
            "computation": comp,
            "income_items": income_items,
            "deduction_items": deduction_items,
            "tax_payments": payments,
            "documents": documents,
            "side_entities": entities,
            "move_checklist": move_steps,
            "scenarios": evaluated_scenarios,
            "bunching": bunching,
            "yoy_diff": yoy_diff,
            "bridges": bridges,
        }

    # ── Health & Static Frontend ─────────────────────────────────────────────

    @app.get("/healthz")
    def healthz() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/favicon.ico")
    def favicon() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "icon.svg",
            media_type="image/svg+xml",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/manifest.json")
    def manifest_json() -> Response:
        return manifest_response(STATIC_DIR / "manifest.json", static_url)

    @app.get("/sw.js")
    def service_worker_js() -> Response:
        return sw_response(
            "tax",
            app_static_dir=STATIC_DIR,
            extra_precache=[
                "/",
                "/manifest.json",
                static_url("icon.svg"),
                static_url("styles.css"),
                static_url("app.js"),
                static_url("charts.js"),
            ],
            extra_routes_js=(
                'self.__TOOLBOX_SW__.cacheableApiPaths = ["/api/overview", "/api/public-config"];'
            ),
        )

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        head_tags = toolbox_ui_head_tags("tax", include_advisor=True, include_importmap=True)
        html_doc = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        html_doc = html_doc.replace("<!-- TOOLBOX_UI_HEAD -->", head_tags)
        html_doc = html_doc.replace('href="/static/styles.css"', f'href="{static_url("styles.css")}"')
        html_doc = html_doc.replace('src="/static/app.js"', f'src="{static_url("app.js")}"')
        html_doc = html_doc.replace('href="/static/icon.svg"', f'href="{static_url("icon.svg")}"')
        html_doc = html_doc.replace('src="/static/icon.svg"', f'src="{static_url("icon.svg")}"')
        return HTMLResponse(
            html_doc,
            headers={"Cache-Control": "no-store"},
        )

    # ── Auth & Session ───────────────────────────────────────────────────────

    register_bootstrap_routes(
        app,
        app_key="tax",
        get_current_user=get_current_user,
        capabilities=tax_capabilities,
        extra_builder=lambda _u: {"config": _public_boot_config()},
        suite_builder=_suite_for_user,
        also_auth_me=True,
        allowlist_file=cfg.allowlist_file,
        wake_origin=cfg.wake_origin,
        base_domain=cfg.base_domain,
    )

    register_extract_endpoint(
        app,
        "/api/entities/extract",
        schema=ENTITY_EXTRACT_SCHEMA,
        system_prompt=ENTITY_EXTRACT_SYSTEM_PROMPT,
        get_current_user=get_current_user,
        postprocess=postprocess_entity_extraction,
        api_key_getter=lambda: cfg.gemini_api_key,
    )

    @app.get("/api/public-config")
    @app.get("/api/config")
    def public_config() -> dict[str, Any]:
        return _public_boot_config()

    @app.post("/api/auth/google")
    def auth_google(body: GoogleAuthRequest, response: Response) -> dict[str, Any]:
        try:
            info = verify_google_credential(body.credential, cfg)
        except AuthError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        user = db.upsert_user(
            email=info["email"],
            name=info["name"],
            picture=info["picture"],
            role=info["role"],
        )
        _set_session_cookie(response, user)
        _touch_activity(cfg)
        return {"user": user, "suite": _suite_for_user(user)}

    @app.post("/api/auth/dev-login")
    def auth_dev_login(body: DevLoginRequest, response: Response) -> dict[str, Any]:
        if cfg.secure_cookies or not cfg.dev_bypass_email:
            raise HTTPException(status_code=403, detail="Local dev bypass login is disabled.")
        email = (body.email or cfg.dev_bypass_email).strip().lower()
        role = cfg.role_for_email(email) or ("admin" if email == cfg.dev_bypass_email else None)
        if not role:
            raise HTTPException(status_code=403, detail="Email is not allowed for dev bypass.")
        user = db.upsert_user(email=email, name=email.split("@")[0].title(), picture="", role=role)
        _set_session_cookie(response, user)
        _touch_activity(cfg)
        return {"user": user, "suite": _suite_for_user(user)}

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, bool]:
        response.delete_cookie(key=SESSION_COOKIE, path="/")
        return {"ok": True}

    # ── Overview, Profile & Bridges ──────────────────────────────────────────

    @app.get("/api/overview")
    def get_overview(
        tax_year: int = Query(default=2026, ge=2024, le=2030),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        return _build_full_state(user, tax_year, include_bridges=True)

    @app.patch("/api/profile/{tax_year}")
    def patch_profile(
        tax_year: int,
        body: ProfileUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        db.update_profile(user["id"], tax_year, body.model_dump(exclude_none=True))
        return _build_full_state(user, tax_year, include_bridges=True)

    @app.post("/api/bridges/sync")
    def sync_bridges(
        body: BridgeSyncRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        """Pull live data from Giving Planner, Spending Tracker, and Portfolio Planner into Tax Checkup."""
        uid = user["id"]
        yr = body.tax_year
        bridges = get_bridges(user["email"], yr)
        summary: dict[str, int] = {"giving_items": 0, "spending_payments": 0, "expected_docs_added": 0, "llc_synced": 0}

        if body.source in {"giving", "all"}:
            gb = bridges.get("giving") or {}
            if gb.get("found"):
                deds: list[dict[str, Any]] = []
                stock_fmv = float(gb.get("daf_stock_contributions_fmv_usd") or 0.0)
                cash_daf = float(gb.get("daf_cash_contributions_fmv_usd") or 0.0)
                direct_cash = float(gb.get("direct_charitable_grants_usd") or 0.0)
                avoided_gain = float(gb.get("avoided_capital_gains_usd") or 0.0)
                if stock_fmv > 0:
                    basis = max(0.0, round(stock_fmv - avoided_gain, 2)) if avoided_gain > 0 else None
                    deds.append(
                        {
                            "category": "charity_stock",
                            "label": f"DAF Stock Contributions ({yr} via Giving Planner)",
                            "recipient": "Donor-Advised Fund",
                            "amount_usd": stock_fmv,
                            "cost_basis_usd": basis,
                            "receipt_verified": True,
                        }
                    )
                if cash_daf > 0:
                    deds.append(
                        {
                            "category": "charity_cash",
                            "label": f"DAF Cash Contributions ({yr} via Giving Planner)",
                            "recipient": "Donor-Advised Fund",
                            "amount_usd": cash_daf,
                            "receipt_verified": True,
                        }
                    )
                if direct_cash > 0:
                    deds.append(
                        {
                            "category": "charity_cash",
                            "label": f"Direct Charitable Grants ({yr} via Giving Planner)",
                            "recipient": "501(c)(3) Charities",
                            "amount_usd": direct_cash,
                            "receipt_verified": False,
                        }
                    )
                summary["giving_items"] = db.replace_bridge_deductions(uid, yr, "giving_bridge", deds)

        if body.source in {"spending", "all"}:
            sb = bridges.get("spending") or {}

            def _sync_spending_payments(target_yr: int, sb_payload: dict[str, Any]) -> int:
                manual_sigs = db.list_non_bridge_payment_signatures(uid, [target_yr - 1, target_yr, target_yr + 1])
                pays: list[dict[str, Any]] = []
                for p in sb_payload.get("tax_payments") or []:
                    jur = str(p.get("jurisdiction") or "other").lower()
                    if jur not in {"federal", "ca", "ny", "nyc"}:
                        continue
                    dt = str(p.get("tx_date") or "")[:10]
                    amt = round(max(0.0, float(p.get("amount_usd") or 0.0)), 2)
                    if (jur, dt, amt) in manual_sigs:
                        continue
                    inferred = str(p.get("inferred_payment_type") or "").lower()
                    if inferred in {"estimated_q1", "estimated_q2", "estimated_q3", "estimated_q4", "extension", "balance_due", "refund"}:
                        ptype = inferred
                    elif p.get("kind") == "refund":
                        ptype = "refund"
                    else:
                        mo = int(dt[5:7]) if len(dt) >= 7 and dt[5:7].isdigit() else 4
                        ptype = (
                            "estimated_q1" if mo <= 4 else "estimated_q2" if mo <= 6 else "estimated_q3" if mo <= 9 else "estimated_q4"
                        )
                    pays.append(
                        {
                            "jurisdiction": jur,
                            "payment_type": ptype,
                            "pay_date": dt,
                            "amount_usd": amt,
                            "memo": f"Synced from Spending: {p.get('merchant_name') or ''}",
                        }
                    )
                return db.replace_bridge_payments(uid, target_yr, "spending_bridge", pays)

            if sb.get("found"):
                summary["spending_payments"] = _sync_spending_payments(yr, sb)
                prop_tax = float(sb.get("property_tax_usd") or 0.0)
                if prop_tax > 0:
                    db.replace_bridge_deductions(
                        uid,
                        yr,
                        "spending_bridge",
                        [
                            {
                                "category": "property_tax",
                                "label": f"Property Tax Payments ({yr} via Spending Tracker)",
                                "recipient": "Local Tax Collector",
                                "amount_usd": prop_tax,
                                "receipt_verified": True,
                            }
                        ],
                    )
                # Auto-create or update single-member hobby LLC from Spending Tracker LLC ledger
                llc_info = sb.get("llc") or {}
                llc_label = str(sb.get("llc_label") or "").strip()
                has_spending_llc = bool(
                    llc_info.get("tx_count", 0) > 0
                    or llc_info.get("has_llc_account")
                    or (llc_label and llc_label.lower() != "llc")
                )
                ents = db.list_side_entities(uid)
                if has_spending_llc:
                    gross_rev = round(max(0.0, float(llc_info.get("gross_inflows_usd") or 0.0)), 2)
                    expenses = round(max(0.0, float(llc_info.get("gross_expenses_usd") or 0.0)), 2)
                    ca_800_paid = bool(llc_info.get("ca_800_paid"))
                    if not ents:
                        db.create_side_entity(
                            uid,
                            {
                                "name": llc_label or "Hobby LLC",
                                "entity_type": "single_member_llc",
                                "formation_state": "CA",
                                "ca_nexus": True,
                                "ny_nexus": False,
                                "tax_treatment": "hobby_unreported" if gross_rev == 0.0 else "hobby_sch1",
                                "gross_revenue_usd": gross_rev,
                                "expenses_usd": expenses,
                                "ca_568_status": "paid" if ca_800_paid else "pending",
                                "notes": f"Synced from Spending Tracker ({llc_info.get('tx_count', 0)} LLC tx in {yr}).",
                            },
                        )
                        summary["llc_synced"] = 1
                    else:
                        updates: dict[str, Any] = {
                            "gross_revenue_usd": gross_rev,
                            "expenses_usd": expenses,
                        }
                        if ca_800_paid and ents[0].get("ca_568_status") == "pending":
                            updates["ca_568_status"] = "paid"
                        db.update_side_entity(uid, ents[0]["id"], updates)
                        summary["llc_synced"] = 1
                # Also sync prior tax year's Spending payments so Jan 15 Q4 & spring refunds land in yr - 1 automatically
                if yr - 1 >= 2024:
                    prev_bridges = get_bridges(user["email"], yr - 1)
                    sb_prev = (prev_bridges or {}).get("spending") or {}
                    if sb_prev.get("found") and int(sb_prev.get("tax_year") or 0) == yr - 1:
                        summary["prior_year_spending_payments"] = _sync_spending_payments(yr - 1, sb_prev)

        if body.source in {"portfolio", "all"}:
            pb = bridges.get("portfolio") or {}
            if pb.get("found"):
                existing_docs = db.list_documents(uid, yr)
                existing_keys = {(d["form_type"], d["issuer"].lower()) for d in existing_docs}
                for acct in pb.get("accounts") or []:
                    if str(acct.get("tax_bucket") or "") != "taxable":
                        continue
                    issuer = str(acct.get("name") or acct.get("institution") or "Brokerage").strip()
                    for ft in ("1099-DIV", "1099-B"):
                        if (ft, issuer.lower()) not in existing_keys:
                            db.create_document(
                                uid,
                                yr,
                                {
                                    "form_type": ft,
                                    "issuer": issuer,
                                    "status": "expected",
                                    "notes": "Auto-added from Portfolio Planner taxable account",
                                },
                            )
                            existing_keys.add((ft, issuer.lower()))
                            summary["expected_docs_added"] += 1

        return {"summary": summary, "state": _build_full_state(user, yr, include_bridges=True)}

    # ── Income CRUD ──────────────────────────────────────────────────────────

    @app.post("/api/income")
    def create_income(body: IncomeCreateRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        item = db.create_income(user["id"], body.tax_year, body.model_dump())
        return {"item": item, "state": _build_full_state(user, body.tax_year, include_bridges=False)}

    @app.patch("/api/income/{item_id}")
    def update_income(
        item_id: str,
        body: IncomeUpdateRequest,
        tax_year: int = Query(default=2026),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        item = db.update_income(user["id"], item_id, body.model_dump(exclude_none=True))
        if not item:
            raise HTTPException(status_code=404, detail="Income item not found.")
        return {"item": item, "state": _build_full_state(user, int(item["tax_year"]), include_bridges=False)}

    @app.delete("/api/income/{item_id}")
    def delete_income(item_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_income(user["id"], item_id):
            raise HTTPException(status_code=404, detail="Income item not found.")
        return {"ok": True}

    # ── Deductions CRUD ──────────────────────────────────────────────────────

    @app.post("/api/deductions")
    def create_deduction(body: DeductionCreateRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        item = db.create_deduction(user["id"], body.tax_year, body.model_dump())
        return {"item": item, "state": _build_full_state(user, body.tax_year, include_bridges=False)}

    @app.patch("/api/deductions/{item_id}")
    def update_deduction(
        item_id: str,
        body: DeductionUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        item = db.update_deduction(user["id"], item_id, body.model_dump(exclude_unset=True))
        if not item:
            raise HTTPException(status_code=404, detail="Deduction item not found.")
        return {"item": item, "state": _build_full_state(user, int(item["tax_year"]), include_bridges=False)}

    @app.delete("/api/deductions/{item_id}")
    def delete_deduction(item_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_deduction(user["id"], item_id):
            raise HTTPException(status_code=404, detail="Deduction item not found.")
        return {"ok": True}

    # ── Tax Payments CRUD ────────────────────────────────────────────────────

    @app.post("/api/payments")
    def create_payment(body: PaymentCreateRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        item = db.create_payment(user["id"], body.tax_year, body.model_dump())
        return {"item": item, "state": _build_full_state(user, body.tax_year, include_bridges=False)}

    @app.patch("/api/payments/{payment_id}")
    def update_payment(
        payment_id: str,
        body: PaymentUpdateRequest,
        active_tax_year: int | None = Query(default=None, ge=2024, le=2030),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        item = db.update_payment(user["id"], payment_id, body.model_dump(exclude_none=True))
        if not item:
            raise HTTPException(status_code=404, detail="Tax payment not found.")
        view_yr = active_tax_year if active_tax_year is not None else int(item["tax_year"])
        return {"item": item, "state": _build_full_state(user, view_yr, include_bridges=False)}

    @app.delete("/api/payments/{payment_id}")
    def delete_payment(payment_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_payment(user["id"], payment_id):
            raise HTTPException(status_code=404, detail="Tax payment not found.")
        return {"ok": True}

    # ── Documents & PII-Safe Extraction ──────────────────────────────────────

    @app.post("/api/documents")
    def create_document(body: DocumentCreateRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        doc = db.create_document(user["id"], body.tax_year, body.model_dump())
        return {"document": doc}

    @app.patch("/api/documents/{doc_id}")
    def update_document(
        doc_id: str,
        body: DocumentUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        doc = db.update_document(user["id"], doc_id, body.model_dump(exclude_none=True))
        if not doc:
            raise HTTPException(status_code=404, detail="Document not found.")
        return {"document": doc}

    @app.delete("/api/documents/{doc_id}")
    def delete_document(doc_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_document(user["id"], doc_id):
            raise HTTPException(status_code=404, detail="Document not found.")
        return {"ok": True}

    @app.post("/api/documents/extract")
    async def extract_document_upload(
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        fields, files = await _parse_form_and_files(request)
        text = str(fields.get("text") or "")
        try:
            tax_year = int(fields.get("tax_year") or 2026)
        except ValueError:
            tax_year = 2026
        preview_only = _parse_bool_flag(fields.get("preview_only"), default=False)
        entry_kind = str(fields.get("entry_kind") or "")

        raw: bytes | None = None
        mime_type = ""
        filename = ""
        if files:
            _field, up_name, up_raw, up_mime = files[0]
            raw = up_raw
            mime_type = up_mime
            filename = up_name or "document.pdf"
        try:
            extracted = await asyncio.to_thread(
                extract_tax_document,
                cfg,
                raw,
                mime_type=mime_type,
                filename=filename,
                text=text,
                entry_kind=entry_kind,
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        if preview_only:
            return {"document": None, "extraction": extracted}

        yr = int(extracted.get("tax_year") or tax_year)
        if yr < 2024 or yr > 2030:
            yr = tax_year
        doc = db.create_document(
            user["id"],
            yr,
            {
                "form_type": extracted["form_type"],
                "issuer": extracted["issuer"],
                "account_mask": extracted.get("account_mask", ""),
                "status": "received",
                "received_date": date.today().isoformat(),
                "extracted": {
                    "suggested_income": extracted["suggested_income"],
                    "suggested_deductions": extracted["suggested_deductions"],
                    "suggested_payments": extracted.get("suggested_payments") or [],
                    "prior_return_summary": extracted.get("prior_return_summary"),
                    "extractor_mode": extracted["extractor_mode"],
                },
                "pii_redactions": extracted["pii_redactions"],
                "notes": extracted.get("notes", ""),
            },
        )
        return {"document": doc, "extraction": extracted}

    @app.post("/api/documents/import-prior-return")
    def import_prior_return(
        body: PriorReturnImportRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        """Atomically import a filed prior-year Form 1040 / CA 540 / NY IT-201 into return_year and seed next year's safe harbor & carryforwards."""
        uid = user["id"]
        yr = int(body.return_year)
        prs = body.prior_return_summary or {}
        is_state_only = body.form_type in {"CA-540", "NY-IT-201"} and not body.suggested_income

        if body.replace_existing_year_items and not is_state_only and (body.suggested_income or body.suggested_deductions):
            db.clear_year_items(uid, yr)

        # Update return_year profile filing status if detected
        prof_updates: dict[str, Any] = {}
        f_status = body.filing_status or prs.get("filing_status")
        if f_status in {"single", "mfj", "hoh", "mfs"}:
            prof_updates["filing_status"] = f_status
        if prof_updates:
            db.update_profile(uid, yr, prof_updates)

        inc_added = 0
        for item in body.suggested_income:
            if not isinstance(item, dict) or not item.get("label"):
                continue
            db.create_income(uid, yr, {**item, "is_sample": False})
            inc_added += 1

        ded_added = 0
        for item in body.suggested_deductions:
            if not isinstance(item, dict) or not item.get("label"):
                continue
            db.create_deduction(uid, yr, {**item, "source_origin": "doc", "is_sample": False})
            ded_added += 1

        pay_added = 0
        for item in body.suggested_payments:
            if not isinstance(item, dict) or float(item.get("amount_usd") or 0) <= 0:
                continue
            db.create_payment(uid, yr, {**item, "source_origin": "doc", "is_sample": False})
            pay_added += 1

        # If a standalone CA-540 provided Treasury interest subtraction and return_year already has bank interest, reclassify cleanly
        treas_sub = float(prs.get("treasury_interest_usd") or 0.0)
        if is_state_only and treas_sub > 0:
            existing_inc = db.list_income(uid, yr)
            has_treas = any(i["category"] == "interest_treasury" for i in existing_inc)
            if not has_treas:
                bank_row = next((i for i in existing_inc if i["category"] == "interest_bank" and i["amount_usd"] >= treas_sub), None)
                if bank_row:
                    rem = round(bank_row["amount_usd"] - treas_sub, 2)
                    db.update_income(uid, bank_row["id"], {"amount_usd": rem})
                    db.create_income(
                        uid,
                        yr,
                        {
                            "category": "interest_treasury",
                            "label": "U.S. Treasury Interest (from CA Schedule CA)",
                            "payer": "CA Form 540",
                            "amount_usd": treas_sub,
                        },
                    )
                    inc_added += 1

        # Compute return_year fallback summary if user didn't supply explicit total boxes
        prior_comp = compute_tax_return(
            profile=db.get_or_create_profile(uid, yr),
            income_items=db.list_income(uid, yr),
            deduction_items=db.list_deductions(uid, yr),
            tax_payments=db.list_payments(uid, yr),
            data_dir=cfg.data_dir,
        )

        seeded_next_year = None
        if body.seed_next_year_safe_harbor and yr + 1 <= 2030:
            next_yr = yr + 1
            next_updates: dict[str, Any] = {}
            agi_val = prs.get("fed_agi_usd")
            fed_tax_val = prs.get("fed_total_tax_usd")
            ca_tax_val = prs.get("ca_total_tax_usd")
            ny_tax_val = prs.get("ny_total_tax_usd")
            cap_cf = prs.get("capital_loss_carryforward_usd")
            char_cf = prs.get("charitable_carryforward_usd")

            if agi_val not in (None, ""):
                next_updates["prior_year_fed_agi"] = max(0.0, float(agi_val))
            elif inc_added > 0:
                next_updates["prior_year_fed_agi"] = prior_comp["income"]["fed_agi_usd"]

            if fed_tax_val not in (None, ""):
                next_updates["prior_year_fed_tax"] = max(0.0, float(fed_tax_val))
            elif inc_added > 0:
                next_updates["prior_year_fed_tax"] = prior_comp["federal"]["total_tax_usd"]

            if ca_tax_val not in (None, "") and float(ca_tax_val) > 0:
                next_updates["prior_year_ca_tax"] = max(0.0, float(ca_tax_val))
            elif inc_added > 0 and prior_comp["california"]["total_tax_usd"] > 0:
                next_updates["prior_year_ca_tax"] = prior_comp["california"]["total_tax_usd"]

            if ny_tax_val not in (None, "") and float(ny_tax_val) > 0:
                next_updates["prior_year_ny_tax"] = max(0.0, float(ny_tax_val))

            if cap_cf not in (None, "") and float(cap_cf) > 0:
                next_updates["capital_loss_carryforward_usd"] = max(0.0, float(cap_cf))
            if char_cf not in (None, "") and float(char_cf) > 0:
                next_updates["charitable_carryforward_usd"] = max(0.0, float(char_cf))

            if next_updates:
                db.update_profile(uid, next_yr, next_updates)
                seeded_next_year = next_yr

        return {
            "imported": {
                "return_year": yr,
                "income_added": inc_added,
                "deductions_added": ded_added,
                "payments_added": pay_added,
                "seeded_next_year": seeded_next_year,
            },
            "state": _build_full_state(user, body.active_tax_year, include_bridges=True),
        }

    # ── Side Entities (Hobby LLC Shield) & Move Checklist ────────────────────

    @app.post("/api/entities")
    def create_entity(body: SideEntityCreateRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        ent = db.create_side_entity(user["id"], body.model_dump())
        return {"entity": ent}

    @app.patch("/api/entities/{entity_id}")
    def update_entity(
        entity_id: str,
        body: SideEntityUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        ent = db.update_side_entity(user["id"], entity_id, body.model_dump(exclude_none=True))
        if not ent:
            raise HTTPException(status_code=404, detail="Entity not found.")
        return {"entity": ent}

    @app.delete("/api/entities/{entity_id}")
    def delete_entity(entity_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_side_entity(user["id"], entity_id):
            raise HTTPException(status_code=404, detail="Entity not found.")
        return {"ok": True}

    @app.post("/api/move-checklist")
    def create_move_step(
        body: MoveStepCreateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        step = db.create_move_step(user["id"], body.model_dump())
        return {"step": step}

    @app.patch("/api/move-checklist/{step_id}")
    def update_move_step(
        step_id: str,
        body: MoveStepUpdateRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        step = db.update_move_step(user["id"], step_id, body.model_dump(exclude_none=True))
        if not step:
            raise HTTPException(status_code=404, detail="Checklist step not found.")
        return {"step": step}

    @app.delete("/api/move-checklist/{step_id}")
    def delete_move_step(
        step_id: str,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, bool]:
        if not db.delete_move_step(user["id"], step_id):
            raise HTTPException(status_code=404, detail="Checklist step not found.")
        return {"ok": True}

    # ── Bunching Lab, What-If & Saved Scenarios ──────────────────────────────

    @app.post("/api/bunching")
    def post_bunching(body: BunchingRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        uid = user["id"]
        return simulate_daf_bunching(
            profile=db.get_or_create_profile(uid, body.tax_year),
            income_items=db.list_income(uid, body.tax_year),
            deduction_items=db.list_deductions(uid, body.tax_year),
            tax_payments=db.list_payments(uid, body.tax_year),
            annual_giving_usd=body.annual_giving_usd,
            bunch_years=body.bunch_years,
            stock_basis_ratio=body.stock_basis_ratio,
            data_dir=cfg.data_dir,
        )

    @app.post("/api/what-if")
    def post_what_if(body: WhatIfRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        uid = user["id"]
        return run_what_if_scenario(
            profile=db.get_or_create_profile(uid, body.tax_year),
            income_items=db.list_income(uid, body.tax_year),
            deduction_items=db.list_deductions(uid, body.tax_year),
            tax_payments=db.list_payments(uid, body.tax_year),
            params=body.model_dump(),
            data_dir=cfg.data_dir,
        )

    @app.post("/api/scenarios")
    def create_scenario(body: ScenarioCreateRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        sc = db.create_scenario(user["id"], body.tax_year, body.name, body.params, body.notes)
        return {"scenario": sc}

    @app.delete("/api/scenarios/{scenario_id}")
    def delete_scenario(scenario_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_scenario(user["id"], scenario_id):
            raise HTTPException(status_code=404, detail="Scenario not found.")
        return {"ok": True}

    # ── Calendar Reminders (.ics), Export, Sample Data ───────────────────────

    @app.get("/api/reminders.ics")
    def download_reminders_ics(
        tax_year: int = Query(default=2026, ge=2024, le=2030),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> Response:
        uid = user["id"]
        profile = db.get_or_create_profile(uid, tax_year)
        ents = db.list_side_entities(uid)
        has_ca_llc = any(e["ca_nexus"] and e["ca_568_status"] not in {"cancelled", "na"} for e in ents)
        ics = _build_ics_reminders(
            tax_year,
            cfg.tax_origin,
            has_ca_llc=has_ca_llc,
            nyc_pied_active=bool(profile.get("nyc_pied_a_terre_enabled")),
            checklist_steps=db.list_move_checklist(uid),
        )
        return Response(
            content=ics,
            media_type="text/calendar; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="tax-checkup-{tax_year}-reminders.ics"'},
        )

    @app.get("/api/export")
    def export_json(
        tax_year: int = Query(default=2026, ge=2024, le=2030),
        format: str = Query(default="json"),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> Response:
        state = _build_full_state(user, tax_year, include_bridges=True)
        # Strip user email from bridge blocks for clean export
        for b in (state.get("bridges") or {}).values():
            b.pop("email", None)
        payload = {
            "exported_at": datetime.now(UTC).isoformat(),
            "app": "Tax Checkup",
            **state,
        }
        return Response(
            content=json.dumps(payload, indent=2),
            media_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="tax-checkup-{tax_year}-packet.json"',
                "Cache-Control": "no-store",
            },
        )

    @app.post("/api/demo/seed")
    def seed_demo(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        db.seed_sample_data(user["id"])
        return _build_full_state(user, 2026, include_bridges=True)

    @app.post("/api/data/clear")
    def clear_data(body: ClearDataRequest, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        db.clear_data(user["id"], scope=body.scope)
        return _build_full_state(user, 2026, include_bridges=True)

    # ── AI Tax Advisor Threads, SSE Streaming & Proposals ────────────────────

    @app.get("/api/chat/threads")
    def list_chat_threads(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        threads = db.list_threads(user["id"])
        if not threads:
            threads = [db.create_thread(user["id"], "Tax Advisor")]
        return {"threads": threads}

    @app.post("/api/chat/threads")
    def create_chat_thread(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return {"thread": db.create_thread(user["id"], "New Tax Thread")}

    @app.get("/api/chat/threads/{thread_id}")
    def get_chat_thread(thread_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        thr = db.get_thread(user["id"], thread_id)
        if not thr:
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {"thread": thr, "messages": db.list_thread_messages(user["id"], thread_id)}

    @app.delete("/api/chat/threads/{thread_id}")
    def delete_chat_thread(thread_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        if not db.delete_thread(user["id"], thread_id):
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {"ok": True}

    @app.post("/api/chat/cancel")
    async def cancel_chat(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
        return {"cancelled": await agy_runner.cancel(f"tax:{user['id']}")}

    @app.post("/api/chat/attachments")
    async def upload_chat_attachments(
        request: Request,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        _fields, files = await _parse_form_and_files(request)
        if not files:
            raise HTTPException(status_code=400, detail="No files uploaded.")
        if len(files) > 8:
            raise HTTPException(status_code=400, detail="Attach up to 8 screenshots per message.")
        att_dir = cfg.user_workspace_dir(user["id"]) / "attachments"
        saved = []
        for _field, up_name, up_raw, up_mime in files:
            saved.append(_save_chat_attachment(att_dir, up_name or "screenshot.png", up_raw, up_mime))
        return {"attachments": saved}

    @app.get("/api/chat/attachments/{filename}")
    def get_chat_attachment(
        filename: str,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> FileResponse:
        att_dir = cfg.user_workspace_dir(user["id"]) / "attachments"
        target = _resolve_chat_attachment(att_dir, filename)
        if not target:
            raise HTTPException(status_code=404, detail="Attachment not found.")
        mime = mimetypes.guess_type(target.name)[0] or "image/png"
        return FileResponse(target, media_type=mime, headers={"Cache-Control": "private, max-age=300"})

    @app.delete("/api/chat/attachments/{filename}")
    def delete_chat_attachment(
        filename: str,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, bool]:
        att_dir = cfg.user_workspace_dir(user["id"]) / "attachments"
        target = _resolve_chat_attachment(att_dir, filename)
        if not target:
            raise HTTPException(status_code=404, detail="Attachment not found.")
        target.unlink(missing_ok=True)
        return {"ok": True}

    @app.post("/api/chat/stream")
    async def chat_stream(body: ChatStreamRequest, user: dict[str, Any] = Depends(get_current_user)) -> StreamingResponse:
        uid = user["id"]
        role = user["role"]
        limits = cfg.effective_limits()
        if role != "admin" and limits["member_monthly_token_limit"] > 0:
            if db.monthly_token_usage(uid) >= limits["member_monthly_token_limit"]:
                raise HTTPException(status_code=429, detail="Monthly AI Advisor token limit reached.")
        if limits["app_monthly_token_limit"] > 0:
            if db.monthly_token_usage() >= limits["app_monthly_token_limit"]:
                raise HTTPException(status_code=429, detail="App monthly AI token cap reached.")

        ws_dir = cfg.user_workspace_dir(uid)
        att_dir = ws_dir / "attachments"
        valid_attachments: list[str] = []
        for raw_name in body.attachments:
            resolved = _resolve_chat_attachment(att_dir, str(raw_name))
            if resolved and resolved.name not in valid_attachments:
                valid_attachments.append(resolved.name)

        user_msg = scrub_text(body.message)
        if not user_msg and not valid_attachments:
            raise HTTPException(status_code=400, detail="Enter a message or attach at least one screenshot.")

        thr = db.get_thread(uid, body.thread_id) if body.thread_id else db.get_or_create_active_thread(uid)
        if not thr:
            thr = db.create_thread(uid, "Tax Advisor")
        tid = thr["id"]

        if thr["title"] in {"Tax Advisor", "New Tax Thread"}:
            title_src = user_msg or (f"Screenshot: {valid_attachments[0]}" if valid_attachments else "Tax Advisor")
            db.update_thread(uid, tid, title=title_src[:56])
        db.add_chat_message(uid, tid, role="user", content=user_msg, attachments=valid_attachments)

        yr = body.tax_year
        state = _build_full_state(user, yr, include_bridges=True)
        # Also bundle concise adjacent-year (yr-1 and yr+1) snapshots so cross-year planning (e.g. 2025 baseline + 2027 move) works seamlessly
        adjacent_years: dict[str, Any] = {}
        for adj_yr in (yr - 1, yr + 1):
            if adj_yr < 2024 or adj_yr > 2030:
                continue
            adj_prof = db.get_or_create_profile(uid, adj_yr)
            adj_inc = db.list_income(uid, adj_yr)
            adj_ded = db.list_deductions(uid, adj_yr)
            adj_pay = db.list_payments(uid, adj_yr)
            adj_comp = compute_tax_return(
                profile=adj_prof,
                income_items=adj_inc,
                deduction_items=adj_ded,
                tax_payments=adj_pay,
                side_entities=state["side_entities"],
                data_dir=cfg.data_dir,
            )
            adjacent_years[str(adj_yr)] = {
                "profile": {
                    "filing_status": adj_prof.get("filing_status"),
                    "residency_mode": adj_prof.get("residency_mode"),
                    "nyc_resident": adj_prof.get("nyc_resident"),
                    "move_date": adj_prof.get("move_date"),
                    "nyc_pied_a_terre_enabled": adj_prof.get("nyc_pied_a_terre_enabled"),
                    "nyc_dof_market_value_usd": adj_prof.get("nyc_dof_market_value_usd"),
                    "nyc_exempt_reason": adj_prof.get("nyc_exempt_reason"),
                },
                "summary": adj_comp["summary"],
                "income_summary": adj_comp["income"],
                "deductions_summary": {
                    "fed_uses_itemized": adj_comp["deductions"]["fed_uses_itemized"],
                    "fed_deduction_used_usd": adj_comp["deductions"]["fed_deduction_used_usd"],
                    "allowed_salt_usd": adj_comp["deductions"]["allowed_salt_usd"],
                    "raw_salt_usd": adj_comp["deductions"]["raw_salt_usd"],
                    "total_charity_raw_usd": adj_comp["deductions"]["total_charity_raw_usd"],
                },
                "tax_payments": [
                    {
                        "id": p["id"],
                        "tax_year": adj_yr,
                        "jurisdiction": p["jurisdiction"],
                        "payment_type": p["payment_type"],
                        "pay_date": p.get("pay_date", ""),
                        "amount_usd": p["amount_usd"],
                    }
                    for p in adj_pay
                ],
                "has_income_items": len(adj_inc) > 0,
            }

        export_advisor_workspace(
            workspace_dir=ws_dir,
            tax_year=yr,
            profile=state["profile"],
            computation=state["computation"],
            income_items=state["income_items"],
            deduction_items=state["deduction_items"],
            tax_payments=state["tax_payments"],
            documents=state["documents"],
            side_entities=state["side_entities"],
            move_checklist=state["move_checklist"],
            bridges=state["bridges"],
            bunching=state["bunching"],
            yoy_diff=state["yoy_diff"],
            adjacent_years=adjacent_years,
        )

        prompt = build_advisor_prompt(
            user_message=user_msg,
            tax_year=yr,
            computation=state["computation"],
            profile=state["profile"],
            side_entities=state["side_entities"],
            bridges=state["bridges"],
            client_context=body.context,
            attachments=valid_attachments,
            custom_prompt="",
        )
        model, effort = cfg.effective_models_for_role(role)
        turn_id = new_id("turn")[-8:]
        active_tab = str((body.context or {}).get("active_tab") or "")
        bridges_summary = bridge_hub.manifest_summary(state["bridges"])

        async def event_gen():
            yield format_sse_event(
                {
                    "type": "status",
                    "status": "starting",
                    "thread_id": tid,
                    "model": model,
                }
            )
            async for ev in agy_runner.stream_turn(
                prompt=prompt,
                scope_id=f"tax:{uid}",
                turn_id=turn_id,
                user_id=uid,
                user_role=role,
                workspace_dir=ws_dir,
                conversation_id=thr.get("agy_conversation_id") or "",
                model=model,
                effort=effort,
                active_tab=active_tab,
                bridges_status=bridges_summary,
                capabilities=tax_capabilities,
            ):
                etype = ev.get("type")
                if etype == "status":
                    yield format_sse_event({**ev, "thread_id": tid})
                elif etype in {"text_delta", "tool_start", "tool_end", "proposal_building"}:
                    yield format_sse_event(ev)
                elif etype == "error":
                    yield format_sse_event({**ev, "thread_id": tid})
                    return
                elif etype == "done":
                    clean_md = str(ev.get("clean_text") or ev.get("content") or "").strip()
                    raw_props = list(ev.get("proposals") or [])
                    malformed = list(ev.get("malformed_proposals") or [])
                    if ev.get("conversation_id"):
                        db.update_thread(uid, tid, agy_conversation_id=str(ev["conversation_id"]))
                    resolved_model = str(ev.get("model") or model)
                    duration_s = float(ev.get("duration_seconds") or 0.0)
                    msg = db.add_chat_message(
                        uid,
                        tid,
                        role="assistant",
                        content=clean_md,
                        steps=list(ev.get("steps") or []),
                        model=resolved_model,
                        duration_seconds=duration_s,
                    )
                    saved_props: list[dict[str, Any]] = []
                    for prop in raw_props:
                        action = str(prop.get("action") or prop.get("proposal_type") or "").strip()
                        if not proposal_registry.has(action):
                            continue
                        payload = prop.get("payload")
                        if not isinstance(payload, dict):
                            continue
                        saved_props.append(
                            db.create_chat_proposal(
                                uid,
                                tid,
                                msg["id"],
                                action=action,
                                title=str(prop.get("title") or action.replace("_", " ").title()),
                                summary=str(prop.get("summary") or ""),
                                payload=payload,
                                meta=dict(prop.get("meta") or {}),
                            )
                        )
                    msg["proposals"] = saved_props
                    usage = ev.get("usage") or {}
                    db.record_usage(
                        user_id=uid,
                        email=user["email"],
                        user_role=role,
                        auth_mode=str(ev.get("auth_mode") or "api_key"),
                        workflow="advisor",
                        model=resolved_model,
                        input_tokens=int(usage.get("input_tokens") or 0),
                        output_tokens=int(usage.get("output_tokens") or 0),
                        cached_tokens=int(usage.get("cached_tokens") or 0),
                        duration_seconds=duration_s,
                    )
                    if saved_props or malformed:
                        yield format_sse_event(
                            {
                                "type": "proposals",
                                "items": saved_props,
                                "malformed": malformed,
                                "count": len(saved_props),
                                "thread_id": tid,
                            }
                        )
                    yield format_sse_event(
                        {
                            "type": "done",
                            "message": msg,
                            "thread_id": tid,
                            "model": resolved_model,
                            "duration_seconds": duration_s,
                            "proposals": saved_props,
                            "malformed_proposals": malformed,
                        }
                    )

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def _apply_persisted_proposal(uid: str, proposal_id: str, tax_year: int) -> dict[str, Any]:
        prop = db.get_proposal(uid, proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        if prop["status"] == "applied":
            return {
                "ok": True,
                "proposal": prop,
                "detail": "Already applied.",
                "summary": "Already applied.",
                "undoable": bool(prop.get("undo_payload") is not None),
                "refresh_hints": list((prop.get("meta") or {}).get("refresh_hints") or []),
            }

        ctx = TaxProposalContext(
            user_id=uid,
            tax_year=tax_year,
            db=db,
            proposal_title=str(prop.get("title") or ""),
            proposal_summary=str(prop.get("summary") or ""),
        )
        try:
            res = proposal_registry.apply_one(prop, context=ctx)
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        updated_prop = res["proposal"]
        persisted = db.update_proposal_state(
            uid,
            proposal_id,
            status=updated_prop["status"],
            applied_at=updated_prop.get("applied_at"),
            undo_payload=updated_prop.get("undo_payload"),
            meta=updated_prop.get("meta"),
        )
        if not res.get("ok"):
            err_msg = str(res.get("error") or "Failed to apply proposal.")
            code = 404 if "not found" in err_msg.lower() else 400
            raise HTTPException(status_code=code, detail=err_msg)

        summary = str(res.get("summary") or "Applied.")
        return {
            "ok": True,
            "proposal": persisted,
            "detail": summary,
            "summary": summary,
            "undoable": bool(res.get("undoable")),
            "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
            "refresh_hints": list(res.get("refresh_hints") or []),
        }

    def _dismiss_persisted_proposals(
        uid: str,
        proposal_ids: list[str],
        *,
        reason: str = "",
    ) -> dict[str, Any]:
        props = db.list_proposals_by_ids(uid, proposal_ids)
        if not props:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        batch = proposal_registry.dismiss_batch(props, reason=reason)
        persisted: list[dict[str, Any]] = []
        for item in batch["dismissed"]:
            row = db.update_proposal_state(
                uid,
                item["id"],
                status=item["status"],
                applied_at=item.get("applied_at"),
                undo_payload=item.get("undo_payload"),
                meta=item.get("meta"),
            )
            if row:
                persisted.append(row)
        return {
            "ok": True,
            "proposal": persisted[0] if persisted else props[0],
            "dismissed": persisted,
            "skipped": batch["skipped"],
            "count": len(persisted),
        }

    @app.post("/api/advisor/apply-proposal")
    def advisor_apply_proposal(
        body: ProposalApplyRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        return _apply_persisted_proposal(user["id"], body.proposal_id, body.tax_year)

    @app.post("/api/advisor/proposals/batch-apply")
    def advisor_batch_apply_proposals(
        body: ProposalBatchApplyRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        props = db.list_proposals_by_ids(uid, body.proposal_ids)
        applied: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        hints: list[str] = []
        for prop in props:
            if prop["status"] != "pending":
                skipped.append(prop)
                continue
            ctx = TaxProposalContext(
                user_id=uid,
                tax_year=body.tax_year,
                db=db,
                proposal_title=str(prop.get("title") or ""),
                proposal_summary=str(prop.get("summary") or ""),
            )
            try:
                res = proposal_registry.apply_one(prop, context=ctx)
            except ProposalError as exc:
                failed.append({**prop, "status": "failed", "error": str(exc)})
                continue
            updated = res["proposal"]
            persisted = (
                db.update_proposal_state(
                    uid,
                    prop["id"],
                    status=updated["status"],
                    applied_at=updated.get("applied_at"),
                    undo_payload=updated.get("undo_payload"),
                    meta=updated.get("meta"),
                )
                or updated
            )
            if res.get("ok"):
                applied.append(persisted)
                for h in res.get("refresh_hints") or ():
                    if h not in hints:
                        hints.append(h)
            else:
                failed.append(persisted)
        return {
            "ok": len(failed) == 0,
            "applied": applied,
            "failed": failed,
            "skipped": skipped,
            "count": len(applied),
            "refresh_hints": hints,
        }

    @app.post("/api/advisor/proposals/dismiss")
    def advisor_dismiss_proposals(
        body: ProposalDismissRequest,
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        ids = list(body.proposal_ids)
        if body.proposal_id and body.proposal_id not in ids:
            ids.insert(0, body.proposal_id)
        if not ids:
            raise HTTPException(status_code=400, detail="Provide proposal_id or proposal_ids.")
        return _dismiss_persisted_proposals(user["id"], ids, reason=body.reason)

    @app.post("/api/advisor/proposals/{proposal_id}/undo")
    def advisor_undo_proposal(
        proposal_id: str,
        tax_year: int = Query(default=2026, ge=2024, le=2030),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        uid = user["id"]
        prop = db.get_proposal(uid, proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        ctx = TaxProposalContext(
            user_id=uid,
            tax_year=tax_year,
            db=db,
            proposal_title=str(prop.get("title") or ""),
            proposal_summary=str(prop.get("summary") or ""),
        )
        try:
            res = proposal_registry.undo_applied(prop, context=ctx)
        except ProposalUndoExpiredError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        updated = res["proposal"]
        persisted = db.update_proposal_state(
            uid,
            proposal_id,
            status=updated["status"],
            applied_at=updated.get("applied_at"),
            undo_payload=updated.get("undo_payload"),
            meta=updated.get("meta"),
        )
        summary = str(res.get("summary") or "Undone.")
        return {
            "ok": True,
            "proposal": persisted,
            "detail": summary,
            "summary": summary,
            "refresh_hints": list(res.get("refresh_hints") or []),
        }

    @app.post("/api/chat/proposals/{proposal_id}/apply")
    def apply_proposal(
        proposal_id: str,
        tax_year: int = Query(default=2026, ge=2024, le=2030),
        user: dict[str, Any] = Depends(get_current_user),
    ) -> dict[str, Any]:
        return _apply_persisted_proposal(user["id"], proposal_id, tax_year)

    @app.post("/api/chat/proposals/{proposal_id}/dismiss")
    def dismiss_proposal(proposal_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
        return _dismiss_persisted_proposals(user["id"], [proposal_id])

    return app
