"""Organizations, ProPublica IRS Form 990 enrichment, effectiveness audits, and org documents."""

from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.db import format_ein, normalize_ein, normalize_org_key
from app.extractor import (
    GEMINI_MODEL,
    MAX_EXTRACT_BYTES,
    ExtractionError,
    extract_org_profile,
    extract_pdf_text_local,
)
from app.propublica import ProPublicaError, fetch_org_990, search_nonprofits
from app.routes.deps import (
    ALLOWED_ORG_DOC_EXTENSIONS,
    SAFE_FILENAME_RE,
    build_user_overview,
    check_usage_limits,
    estimate_cost_usd,
    get_current_user,
    get_db,
    get_settings,
    parse_bool_flag,
    parse_form_and_files,
)
from app.routes.schemas import OrgAuditRequest, OrgCreateRequest, OrgEnrichRequest, OrgUpdateRequest

logger = logging.getLogger("giving_planner.routes.orgs")
router = APIRouter()


@router.get("/api/orgs")
def api_list_orgs(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    ov, _ = build_user_overview(
        get_settings(request), get_db(request), user, timeframe="12m", include_portfolio=False
    )
    return ov["organizations"]


@router.post("/api/orgs", status_code=201)
def api_create_org(
    request: Request,
    body: OrgCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        org, created = get_db(request).find_or_create_org(user["id"], **body.model_dump())
        return {**org, "created": created}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/orgs/extract")
async def api_extract_org(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    await asyncio.to_thread(check_usage_limits, cfg, db, user, auth_mode="api_key")
    fields, uploaded_files = await parse_form_and_files(
        request,
        max_file_bytes=MAX_EXTRACT_BYTES,
        max_files=4,
    )
    clean_text = (fields.get("text") or "").strip()[:16000]
    lookup_propublica = parse_bool_flag(fields.get("lookup_propublica"), default=True)
    raw: bytes | None = None
    mime_type = ""
    filename = ""
    if uploaded_files:
        _, filename, raw_bytes, mime_type = uploaded_files[0]
        if len(raw_bytes) > MAX_EXTRACT_BYTES:
            raise HTTPException(status_code=413, detail="File exceeds 12 MiB limit.")
        if not raw_bytes:
            if not clean_text:
                raise HTTPException(status_code=400, detail="Uploaded file is empty.")
        else:
            raw = raw_bytes

    if raw is None and not clean_text:
        raise HTTPException(
            status_code=400,
            detail="Provide a charity name, URL, blurb, or screenshot/PDF to extract.",
        )

    causes = await asyncio.to_thread(db.list_causes, user["id"])
    usage: dict[str, int] = {}
    try:
        extracted = await asyncio.to_thread(
            extract_org_profile,
            cfg,
            raw,
            text=clean_text,
            mime_type=mime_type,
            filename=filename,
            causes=causes,
            usage_out=usage,
        )
    except ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    if usage.get("input_tokens") or usage.get("output_tokens"):
        await asyncio.to_thread(
            db.record_usage,
            user["id"],
            model=GEMINI_MODEL,
            auth_mode="api_key",
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            cached_tokens=int(usage.get("cached_tokens") or 0),
            cost_usd=estimate_cost_usd(usage, GEMINI_MODEL),
        )

    propublica_info: dict[str, Any] | None = None
    if lookup_propublica:
        target_ein = normalize_ein(extracted.get("ein"))
        candidates: list[dict[str, Any]] = []
        try:
            if not target_ein and len(extracted.get("name") or "") >= 2:
                candidates = await asyncio.to_thread(search_nonprofits, extracted["name"], limit=5)
                if candidates:
                    ckey = normalize_org_key(extracted["name"])
                    exact = [c for c in candidates if normalize_org_key(c["name"]) == ckey]
                    if exact:
                        target_ein = exact[0]["ein"]
                    elif len(candidates) == 1:
                        target_ein = candidates[0]["ein"]

            if target_ein:
                res = await asyncio.to_thread(fetch_org_990, target_ein)
                org_meta = res.get("org_meta") or {}
                filings = res.get("filings") or []
                extracted["ein"] = res["ein"]
                extracted["ein_formatted"] = format_ein(res["ein"])
                if not extracted["name"] and org_meta.get("name"):
                    extracted["name"] = str(org_meta["name"])[:160]
                propublica_info = {
                    "matched": True,
                    "ein": res["ein"],
                    "ein_formatted": format_ein(res["ein"]),
                    "org_meta": org_meta,
                    "filings_count": len(filings),
                    "latest_990": filings[0] if filings else None,
                }
            elif candidates:
                propublica_info = {
                    "matched": False,
                    "candidates": candidates,
                }
        except ProPublicaError as exc:
            logger.debug("Optional ProPublica enrichment skipped during org extract: %s", exc)

    return {**extracted, "propublica": propublica_info}


@router.post("/api/orgs/enrich-missing")
def api_enrich_missing_orgs(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    db = get_db(request)
    orgs = db.list_orgs(user["id"])
    targets = [o for o in orgs if o.get("status") != "sunset" and not o.get("filings_990")]
    enriched: list[str] = []
    needs_review: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    for idx, org in enumerate(targets[:15]):
        if idx > 0:
            time.sleep(0.25)
        ein = normalize_ein(org.get("ein"))
        try:
            if not ein:
                cands = search_nonprofits(org["name"], limit=5)
                if not cands:
                    needs_review.append({"org_id": org["id"], "name": org["name"], "reason": "No ProPublica match"})
                    continue
                ckey = normalize_org_key(org["name"])
                exact = [c for c in cands if normalize_org_key(c["name"]) == ckey]
                if exact:
                    ein = exact[0]["ein"]
                elif len(cands) == 1:
                    ein = cands[0]["ein"]
                else:
                    needs_review.append(
                        {
                            "org_id": org["id"],
                            "name": org["name"],
                            "reason": f"{len(cands)} matches — pick EIN in org detail",
                            "candidates": cands[:4],
                        }
                    )
                    continue
            res = fetch_org_990(ein)
            db.save_org_propublica(
                user["id"],
                org["id"],
                ein=res["ein"],
                org_meta=res["org_meta"],
                filings=res["filings"],
            )
            enriched.append(org["name"])
        except ProPublicaError as exc:
            errors.append({"org_id": org["id"], "name": org["name"], "error": str(exc)})

    return {
        "checked": len(targets[:15]),
        "enriched": enriched,
        "needs_review": needs_review,
        "errors": errors,
    }


@router.get("/api/orgs/{org_id}")
def api_get_org(request: Request, org_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    db = get_db(request)
    org = db.get_org(user["id"], org_id)
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found.")
    org["grants"] = db.list_grants(user["id"], org_id=org_id)
    return org


@router.patch("/api/orgs/{org_id}")
def api_update_org(
    request: Request,
    org_id: str,
    body: OrgUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    payload = body.model_dump(exclude_unset=True)
    updated = get_db(request).update_org(user["id"], org_id, payload)
    if not updated:
        raise HTTPException(status_code=404, detail="Organization not found.")
    return updated


@router.delete("/api/orgs/{org_id}")
def api_delete_org(
    request: Request, org_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, bool]:
    if not get_db(request).delete_org(user["id"], org_id):
        raise HTTPException(status_code=404, detail="Organization not found.")
    return {"deleted": True}


@router.get("/api/propublica/search")
def api_propublica_search(
    q: str = Query(..., min_length=2, max_length=120),
    state: str = Query(default="", max_length=2),
    _user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        results = search_nonprofits(q, state=state, limit=12)
        return {"query": q, "results": results}
    except ProPublicaError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/api/orgs/{org_id}/enrich-990")
def api_enrich_org_990(
    request: Request,
    org_id: str,
    body: OrgEnrichRequest | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    org = db.get_org(user["id"], org_id)
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found.")
    req = body or OrgEnrichRequest()
    target_ein = normalize_ein(req.ein) or normalize_ein(org.get("ein"))
    candidates: list[dict[str, Any]] = []

    if not target_ein:
        try:
            candidates = search_nonprofits(org["name"], limit=8)
        except ProPublicaError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        if not candidates:
            raise HTTPException(
                status_code=404,
                detail=f"No ProPublica matches found for '{org['name']}'. Search manually or enter its 9-digit EIN.",
            )
        org_ckey = normalize_org_key(org["name"])
        exact = [c for c in candidates if normalize_org_key(c["name"]) == org_ckey]
        if exact:
            target_ein = exact[0]["ein"]
        elif len(candidates) == 1:
            target_ein = candidates[0]["ein"]
        else:
            return {
                "matched": False,
                "needs_selection": True,
                "org": org,
                "candidates": candidates,
            }

    if (
        not req.force_refresh
        and org.get("ein") == target_ein
        and org.get("propublica_synced_at")
        and org.get("filings_990")
    ):
        try:
            synced_dt = date.fromisoformat(org["propublica_synced_at"][:10])
            if date.today() - synced_dt < timedelta(days=7):
                return {"matched": True, "cached": True, "org": org}
        except ValueError:
            pass

    try:
        res = fetch_org_990(target_ein)
    except ProPublicaError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    updated = db.save_org_propublica(
        user["id"],
        org_id,
        ein=res["ein"],
        org_meta=res["org_meta"],
        filings=res["filings"],
    )
    return {"matched": True, "cached": False, "org": updated}


@router.post("/api/orgs/{org_id}/audits", status_code=201)
def api_add_org_audit(
    request: Request,
    org_id: str,
    body: OrgAuditRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    updated = get_db(request).add_org_audit(user["id"], org_id, **body.model_dump(), created_by="user")
    if not updated:
        raise HTTPException(status_code=404, detail="Organization not found.")
    return updated


@router.post("/api/orgs/{org_id}/documents", status_code=201)
async def api_upload_org_doc(
    org_id: str,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    org = await asyncio.to_thread(db.get_org, user["id"], org_id)
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found.")
    fields, uploaded_files = await parse_form_and_files(
        request,
        max_file_bytes=20 * 1024 * 1024,
        max_files=4,
    )
    doc_kind = fields.get("doc_kind") or "impact_report"
    if not uploaded_files:
        raise HTTPException(status_code=400, detail="Uploaded document is required.")
    _, raw_fname, raw, raw_mime = uploaded_files[0]
    if not raw:
        raise HTTPException(status_code=400, detail="Uploaded document is empty.")
    if len(raw) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Document exceeds 20 MiB limit.")

    orig_name = Path(raw_fname or "report.pdf").name
    ext = Path(orig_name).suffix.lower()
    if ext not in ALLOWED_ORG_DOC_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unsupported document file extension '{ext or 'none'}'. "
                f"Allowed types: {', '.join(sorted(ALLOWED_ORG_DOC_EXTENSIONS))}."
            ),
        )
    safe_name = SAFE_FILENAME_RE.sub("_", orig_name)[:120] or f"report{ext}"
    mime = (raw_mime or "application/pdf").split(";")[0].strip().lower()

    def _save_and_index_doc() -> dict[str, Any]:
        docs_dir = cfg.user_org_docs_dir(user["id"])
        stored = docs_dir / f"{uuid.uuid4().hex[:8]}_{safe_name}"
        stored.write_bytes(raw)
        os.chmod(stored, 0o600)

        if mime == "application/pdf" or ext == ".pdf":
            extracted = extract_pdf_text_local(raw)
        elif mime.startswith("text/") or ext in {".txt", ".csv"}:
            extracted = raw.decode("utf-8", errors="replace")[:100_000]
        else:
            extracted = ""

        return db.add_org_document(
            user["id"],
            org_id,
            filename=orig_name,
            stored_path=str(stored),
            mime_type=mime,
            extracted_text=extracted,
            doc_kind=doc_kind,
        )

    doc = await asyncio.to_thread(_save_and_index_doc)
    return {
        "id": doc["id"],
        "filename": doc["filename"],
        "doc_kind": doc["doc_kind"],
        "text_length": len(doc["extracted_text"]),
        "uploaded_at": doc["uploaded_at"],
    }


@router.delete("/api/orgs/{org_id}/documents/{doc_id}")
def api_delete_org_doc(
    request: Request,
    org_id: str,
    doc_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    deleted = get_db(request).delete_org_document(user["id"], doc_id, org_id=org_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Document not found.")
    try:
        Path(deleted["stored_path"]).unlink(missing_ok=True)
    except OSError:
        pass
    return {"deleted": True}
