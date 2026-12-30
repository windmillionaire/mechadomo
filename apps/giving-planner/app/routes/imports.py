"""Multi-file CSV preview/commit and multimodal Gemini donation receipt extraction routes."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app.db import Database
from app.extractor import (
    GEMINI_MODEL,
    MAX_EXTRACT_BYTES,
    ExtractionError,
    extract_donation_receipt,
)
from app.parsers import BROKERAGE_TRANSFERS, ContributionMatcher, parse_giving_csv
from app.routes.deps import (
    check_usage_limits,
    estimate_cost_usd,
    get_current_user,
    get_db,
    get_settings,
    parse_form_and_files,
)

router = APIRouter()


def _parse_column_map(raw_map: str) -> dict[str, str] | None:
    if not raw_map.strip():
        return None
    try:
        obj = json.loads(raw_map)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="Invalid column_map JSON.") from exc


def _parse_import_files(
    uploaded_files: list[tuple[str, str, bytes, str]],
    cmap: dict[str, str] | None,
) -> list[tuple[int, str, dict[str, Any]]]:
    # Process statements before brokerage files so transfers without a price
    # can still supply dates. The response always uses the original order.
    files: list[tuple[int, str, dict[str, Any]]] = []
    for idx, (_, raw_fname, raw, _) in enumerate(uploaded_files[:10]):
        if not raw:
            continue
        fname = raw_fname or "upload.csv"
        try:
            parsed = parse_giving_csv(
                raw.decode("utf-8-sig", errors="replace"), filename=fname, column_map=cmap
            )
        except ValueError as exc:
            parsed = {"error": str(exc)}
        files.append((idx, fname, parsed))
    return sorted(files, key=lambda item: item[2].get("detected_format") == BROKERAGE_TRANSFERS)


def _commit_import_files(
    db: Database, uid: str, files: list[tuple[int, str, dict[str, Any]]]
) -> dict[str, Any]:
    existing_g_fps = db.existing_grant_fingerprints(uid)
    matcher = ContributionMatcher(db.contribution_import_rows(uid))
    results: dict[int, dict[str, Any]] = {}
    created_org_ids: list[str] = []

    for idx, fname, parsed in files:
        if "error" in parsed:
            raise HTTPException(status_code=400, detail=f"{fname}: {parsed['error']}")

        if parsed.get("needs_mapping"):
            raise HTTPException(
                status_code=400,
                detail=f"{fname}: unrecognized CSV dialect — provide column mapping in preview first.",
            )

        g_ins = g_dup = c_ins = c_dup = backfilled = 0
        ckpt_saved = False

        batch = db.record_import_batch(
            uid,
            filename=fname,
            detected_format=parsed["detected_format"],
            rows_total=parsed["rows_total"],
            rows_inserted=0,
            rows_duplicate=0,
            rows_skipped=parsed["rows_skipped"],
            summary={},
        )

        for g in parsed["grants"]:
            fp = g["fingerprint"]
            if fp in existing_g_fps:
                g_dup += 1
                continue
            org, was_new = db.find_or_create_org(uid, name=g["org_name"], ein=g.get("ein", ""))
            if was_new:
                created_org_ids.append(org["id"])
            db.create_grant(
                uid,
                org_id=org["id"],
                grant_date=g["grant_date"],
                paid_date=g.get("paid_date", ""),
                amount_usd=g["amount_usd"],
                channel=g.get("channel", "daf"),
                status=g.get("status", "approved"),
                designation=g.get("designation", ""),
                external_ref=g.get("external_ref", ""),
                fingerprint=fp,
                memo=g.get("memo", ""),
                raw_org_name=g["org_name"],
                import_batch_id=batch["id"],
            )
            existing_g_fps.add(fp)
            g_ins += 1

        for c in parsed["contributions"]:
            operation, row = matcher.match(c, parsed["detected_format"])
            if operation != "insert":
                if row is not None:
                    db.pair_contribution(uid, row)
                if operation == "backfill":
                    backfilled += 1
                elif operation == "duplicate":
                    c_dup += 1
                continue
            inserted = db.create_contribution(
                uid,
                contrib_date=c["contrib_date"],
                raw_date=c.get("raw_date", c["contrib_date"]),
                date_estimated=bool(c.get("date_estimated")),
                asset_kind=c.get("asset_kind", "stock"),
                asset_source=c.get("asset_source", ""),
                symbol=c.get("symbol", ""),
                asset_description=c.get("asset_description", ""),
                shares=c.get("shares"),
                fmv_usd=c["fmv_usd"],
                cost_basis_usd=c.get("cost_basis_usd"),
                status=c.get("status", "complete"),
                external_ref=c.get("external_ref", ""),
                fingerprint=c["fingerprint"],
                memo=c.get("memo", ""),
                import_batch_id=batch["id"],
            )
            assert row is not None
            row["id"] = inserted["id"]
            c_ins += 1

        ckpt = parsed.get("checkpoint")
        if ckpt:
            db.upsert_daf_checkpoint(
                uid,
                as_of_date=ckpt["as_of_date"],
                balance_usd=ckpt["balance_usd"],
                source="csv",
                holdings=ckpt.get("holdings"),
                notes=ckpt.get("notes", ""),
            )
            ckpt_saved = True

        db.update_import_batch_counts(
            batch["id"],
            rows_inserted=g_ins + c_ins + (1 if ckpt_saved else 0),
            rows_duplicate=g_dup + c_dup,
            summary={
                "grants_inserted": g_ins,
                "grants_duplicate": g_dup,
                "contributions_inserted": c_ins,
                "contributions_duplicate": c_dup,
                "dates_backfilled": backfilled,
                "checkpoint_saved": ckpt_saved,
            },
        )

        results[idx] = {
            "filename": fname,
            "detected_format": parsed["detected_format"],
            "grants_inserted": g_ins,
            "grants_duplicate": g_dup,
            "contributions_inserted": c_ins,
            "contributions_duplicate": c_dup,
            "dates_backfilled": backfilled,
            "checkpoint_saved": ckpt_saved,
            "warnings": parsed.get("warnings", []),
        }

    return {"files": [results[i] for i in sorted(results)], "created_org_ids": created_org_ids}


def _build_import_previews(
    db: Database,
    uid: str,
    uploaded_files: list[tuple[str, str, bytes, str]],
    cmap: dict[str, str] | None,
) -> dict[str, Any]:
    existing_g_fps = db.existing_grant_fingerprints(uid)
    matcher = ContributionMatcher(db.contribution_import_rows(uid))
    existing_orgs = db.list_orgs(uid)
    known_eins = {o["ein"] for o in existing_orgs if o.get("ein")}
    known_keys = {o["canonical_key"] for o in existing_orgs}

    previews: dict[int, dict[str, Any]] = {}
    for idx, fname, parsed in _parse_import_files(uploaded_files, cmap):
        if "error" in parsed:
            previews[idx] = {"filename": fname, "error": parsed["error"]}
            continue
        new_grants = [g for g in parsed["grants"] if g["fingerprint"] not in existing_g_fps]
        existing_g_fps.update(g["fingerprint"] for g in new_grants)
        dup_grants = len(parsed["grants"]) - len(new_grants)

        backfill_preview = dup_contribs = 0
        new_contribs = []
        for c in parsed["contributions"]:
            operation, _ = matcher.match(c, parsed["detected_format"])
            if operation == "backfill":
                backfill_preview += 1
            elif operation == "duplicate":
                dup_contribs += 1
            elif operation == "insert":
                new_contribs.append(c)

        discovered_orgs: list[str] = []
        seen_new: set[str] = set()
        for g in new_grants:
            ein = g.get("ein") or ""
            ck = g["canonical_key"]
            if (ein and ein in known_eins) or ck in known_keys or ck in seen_new:
                continue
            seen_new.add(ck)
            discovered_orgs.append(g["org_name"])

        previews[idx] = {
            "filename": fname,
            "detected_format": parsed["detected_format"],
            "needs_mapping": parsed.get("needs_mapping", False),
            "headers": parsed.get("headers", []),
            "as_of_date": parsed.get("as_of_date", ""),
            "rows_total": parsed["rows_total"],
            "rows_skipped": parsed["rows_skipped"],
            "new_grants_count": len(new_grants),
            "duplicate_grants_count": dup_grants,
            "new_contributions_count": len(new_contribs),
            "duplicate_contributions_count": dup_contribs,
            "backfill_dates_count": backfill_preview,
            "estimated_date_count": parsed.get("estimated_date_count", 0),
            "discovered_orgs": discovered_orgs[:25],
            "checkpoint": parsed.get("checkpoint"),
            "sample_grants": new_grants[:5],
            "sample_contributions": new_contribs[:5],
            "warnings": parsed.get("warnings", []),
        }
    return {"files": [previews[i] for i in sorted(previews)]}


@router.post("/api/import/preview")
async def api_import_preview(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    fields, uploaded_files = await parse_form_and_files(request)
    if not uploaded_files:
        raise HTTPException(status_code=400, detail="Provide at least one CSV file to preview.")
    cmap = _parse_column_map(fields.get("column_map") or "")
    return await asyncio.to_thread(_build_import_previews, db, user["id"], uploaded_files, cmap)


@router.post("/api/import/commit")
async def api_import_commit(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    fields, uploaded_files = await parse_form_and_files(request)
    if not uploaded_files:
        raise HTTPException(status_code=400, detail="Provide at least one CSV file to import.")
    cmap = _parse_column_map(fields.get("column_map") or "")

    def _run_commit() -> dict[str, Any]:
        files = _parse_import_files(uploaded_files, cmap)
        with db.transaction():
            return _commit_import_files(db, user["id"], files)

    return await asyncio.to_thread(_run_commit)


@router.post("/api/extract-receipt")
async def api_extract_receipt(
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
    entry_kind = (fields.get("entry_kind") or "").strip().lower()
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
            detail="Provide receipt text or upload an image/PDF to extract.",
        )

    usage: dict[str, int] = {}
    try:
        extracted = await asyncio.to_thread(
            extract_donation_receipt,
            cfg,
            raw,
            text=clean_text,
            mime_type=mime_type,
            filename=filename,
            default_entry_kind=entry_kind,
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
    return extracted
