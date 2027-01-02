"""Omni-Log multimodal quick capture and offline batch sync routes."""

from __future__ import annotations

import asyncio
import base64
import logging
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app import parsers
from app.db import new_id
from app.parsers import (
    infer_local_datetime,
    now_in_tz,
    parse_quick_local,
    sanitize_parsed_payload,
)
from app.prompts import build_omni_parse_prompt
from app.routes.deps import (
    ALLOWED_IMAGE_EXTS,
    MAX_UPLOAD_BYTES,
    RAW_IMAGE_CONSENT_DETAIL,
    check_usage_limits,
    commit_parsed_items,
    fire_push_daily_summary,
    fire_push_mark_done,
    get_current_user,
    get_db,
    get_push,
    get_runner,
    get_settings,
    parse_bool_flag,
    parse_form_or_json_request,
    sanitize_user_ai_error,
)
from app.routes.schemas import BatchSyncRequest
from toolbox_core.sample_workspace import is_sample_user
from toolbox_core.tz import resolve_request_tz

logger = logging.getLogger("health_tracker.omni")

router = APIRouter()


async def process_omni_submission(
    *,
    request: Request,
    user: dict[str, Any],
    client_id: str = "",
    text: str,
    local_date: str = "",
    occurred_at: str = "",
    file_bytes: bytes | None = None,
    file_name: str = "",
    keep_lab_file: bool = False,
    allow_raw_image: bool = False,
    use_ai: bool = True,
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    agy = get_runner(request)
    push = get_push(request)
    uid = user["id"]

    if len(client_id) > 200:
        raise HTTPException(status_code=400, detail="Invalid client ID.")

    def _load_initial() -> tuple[dict[str, Any] | None, dict[str, Any], list[dict[str, Any]]]:
        if client_id and (prior_row := db.get_omni_receipt(uid, client_id)):
            return prior_row, {}, []
        return None, db.get_profile(uid), db.list_trackers(uid, active_only=True)

    prior, profile, active_trackers = await asyncio.to_thread(_load_initial)
    if prior is not None:
        return prior
    tz = resolve_request_tz(request, pinned_tz=profile.get("timezone"))
    client_ref_dt: datetime | None = None
    if occurred_at:
        try:
            client_ref_dt = datetime.fromisoformat(occurred_at.strip()[:16])
        except ValueError:
            client_ref_dt = None
    elif local_date:
        try:
            d_parsed = date.fromisoformat(local_date.strip()[:10])
            now_tz = now_in_tz(tz)
            client_ref_dt = datetime(d_parsed.year, d_parsed.month, d_parsed.day, now_tz.hour, now_tz.minute)
        except ValueError:
            client_ref_dt = None

    inf_date, inf_occ, _ = infer_local_datetime(text, tz_name=tz, ref_dt=client_ref_dt)
    eff_date = inf_date[:10] if client_ref_dt is not None else (local_date or inf_date)[:10]
    eff_occ = inf_occ if client_ref_dt is not None else (occurred_at or inf_occ)

    has_file = bool(file_bytes)
    ext = Path(file_name or "").suffix.lower()
    is_pdf = ext == ".pdf"
    is_image = has_file and not is_pdf
    if has_file and len(file_bytes or b"") > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="Uploaded file exceeds 12 MB limit.")
    if has_file and ext not in (ALLOWED_IMAGE_EXTS | {".pdf"}):
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{ext or '(none)'}'. Upload a PNG, JPEG, WebP, GIF, HEIC image or PDF.",
        )

    lab_text = ""
    if is_pdf and file_bytes:
        try:
            lab_text = await asyncio.to_thread(parsers.extract_pdf_text, file_bytes)
        except Exception as exc:
            logger.warning("Omni-Log PDF extraction failed (%s): %s", file_name, exc)
            raise HTTPException(status_code=400, detail="Could not read that PDF file.") from exc

    # Fast-path deterministic parse if text-only & pure vitals/trackers (e.g. "BP 126/80, 183.4 lbs, energy 4")
    local_parsed = (
        parse_quick_local(text, tz_name=tz, ref_dt=client_ref_dt, active_trackers=active_trackers)
        if text.strip()
        else {
            "entries": [],
            "vitals": [],
            "med_events": [],
            "labs": [],
            "tracker_logs": [],
            "needs_ai": False,
            "summary": "",
        }
    )
    batch_id = new_id("bat")
    used_ai = False
    ai_error = ""
    final_parsed: dict[str, Any] | None = None

    should_call_ai = use_ai and (has_file or local_parsed.get("needs_ai"))
    if should_call_ai:
        scanned_pdf_fname = "upload.pdf" if (is_pdf and file_bytes and not lab_text.strip()) else ""
        if (is_image or scanned_pdf_fname) and not allow_raw_image:
            raise HTTPException(status_code=400, detail=RAW_IMAGE_CONSENT_DETAIL)
        auth_mode = agy.auth_mode_for_role(user["role"])

        def _check_budget_and_meds() -> list[dict[str, Any]]:
            check_usage_limits(db, cfg, user, auth_mode)
            return [m for m in db.list_meds(uid) if m.get("active")]

        active_meds = await asyncio.to_thread(_check_budget_and_meds)
        img_fname = f"upload{ext}" if is_image else ""
        prompt = build_omni_parse_prompt(
            text=text,
            default_date=eff_date,
            default_occurred_at=eff_occ,
            timezone=tz,
            units=profile.get("units") or "us",
            active_meds=active_meds,
            active_trackers=active_trackers,
            has_image=is_image,
            image_filename=img_fname,
            has_lab_text=bool(lab_text),
            lab_text=lab_text,
            pdf_filename=scanned_pdf_fname,
        )
        res = await agy.run_omni_parse(
            job_id=batch_id,
            user_id=uid,
            user_role=user["role"],
            prompt=prompt,
            image_bytes=file_bytes if is_image else None,
            image_filename=img_fname,
            lab_text=lab_text,
            pdf_bytes=file_bytes if scanned_pdf_fname else None,
            pdf_filename=scanned_pdf_fname,
        )
        if res.get("usage"):
            await asyncio.to_thread(
                db.record_usage,
                uid,
                workflow="omni_parse",
                model=str(res.get("model") or cfg.parse_model),
                auth_mode=str(res.get("auth_mode") or auth_mode),
                usage=res.get("usage"),
            )
        if res.get("ok") and res.get("parsed"):
            used_ai = True
            default_src = "ai_screenshot" if has_file else "ai_text"
            final_parsed = sanitize_parsed_payload(
                res["parsed"],
                default_date=eff_date,
                default_occurred_at=eff_occ,
                default_source=default_src,
                raw_input=text or (f"Screenshot: {file_name}" if file_name else "Screenshot"),
                active_trackers=active_trackers,
            )
            # Preserve explicit BP vitals parsed locally if AI omitted them or produced empty BP
            local_bp = [v for v in (local_parsed.get("vitals") or []) if v.get("vital_type") == "bp"]
            has_ai_bp = any(v.get("vital_type") == "bp" for v in (final_parsed.get("vitals") or []))
            if local_bp and not has_ai_bp and re.search(r"(?i)\b(?:bp|blood\s*pressure)\b", text or ""):
                final_parsed["vitals"].extend(local_bp)
        else:
            raw_ai_err = str(res.get("error") or "AI parser unavailable")
            ai_error = sanitize_user_ai_error(
                raw_ai_err,
                context="omni_file" if (has_file and not text.strip()) else "omni_fallback",
            )

    if final_parsed is None:
        if has_file and not text.strip():
            raise HTTPException(
                status_code=502,
                detail=ai_error or sanitize_user_ai_error("", context="omni_file"),
            )
        final_parsed = local_parsed

    # Never hold a write transaction across AI/network awaits. Recheck
    # under the write lock for a racing request from another tab.
    def _commit_and_notify() -> dict[str, Any]:
        saved_lab_file = ""
        try:
            with db.transaction():
                if client_id and (prior_row := db.get_omni_receipt(uid, client_id)):
                    return prior_row
                # Keep attachment ONLY if user opted in AND it produced lab results (otherwise auto-purged!)
                if keep_lab_file and file_bytes and (final_parsed.get("labs") or is_pdf):
                    safe_ext = ext if ext in (ALLOWED_IMAGE_EXTS | {".pdf"}) else ".bin"
                    saved_lab_file = f"{batch_id}{safe_ext}"
                    (cfg.user_labs_dir(uid) / saved_lab_file).write_bytes(file_bytes)

                committed = commit_parsed_items(
                    db, uid, final_parsed, batch_id=batch_id, attachment_name=saved_lab_file
                )
                total_saved = (
                    len(committed["entries"])
                    + len(committed["vitals"])
                    + len(committed["med_events"])
                    + len(committed["labs"])
                    + len(committed.get("tracker_logs") or [])
                )
                summary_txt = final_parsed.get("summary") or ""
                if has_file and total_saved == 0:
                    logger.warning(
                        "Omni-Log upload %s (%s) produced 0 saved items (used_ai=%s)",
                        batch_id,
                        file_name,
                        used_ai,
                    )
                    summary_txt = "No structured items could be extracted from that file."
                result_obj = {
                    "ok": True,
                    "batch_id": batch_id,
                    "used_ai": used_ai,
                    "ai_fallback_reason": ai_error if not used_ai and should_call_ai else "",
                    "screenshot_purged": bool(has_file and not saved_lab_file),
                    "summary": summary_txt,
                    "created": committed,
                }
                if client_id:
                    db.save_omni_receipt(uid, client_id, result_obj)
        except Exception:
            if saved_lab_file:
                (cfg.user_labs_dir(uid) / saved_lab_file).unlink(missing_ok=True)
            raise

        if not is_sample_user(user):
            for v in committed.get("vitals") or []:
                vt = v.get("vital_type")
                vdate = str(v.get("local_date") or eff_date)[:10]
                if vt in {"bp", "weight"} and (
                    v.get("time_of_day") == "am" or str(v.get("recorded_at") or "")[11:13] < "12"
                ):
                    fire_push_mark_done(push, uid, "morning", vdate)
            if total_saved > 0:
                fire_push_daily_summary(db, push, uid, tz)
        return result_obj

    return await asyncio.to_thread(_commit_and_notify)


@router.post("/api/omni-log")
async def omni_log(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    fields, raw_bytes, _mime, raw_filename = await parse_form_or_json_request(request)
    text = str(fields.get("text") or "")
    local_date = str(fields.get("local_date") or "")
    occurred_at = str(fields.get("occurred_at") or "")
    keep_lab_file = parse_bool_flag(fields.get("keep_lab_file"), default=False)
    allow_raw_image = parse_bool_flag(
        fields.get("allow_raw_image"),
        default=parse_bool_flag(request.query_params.get("allow_raw_image"), default=False),
    )
    use_ai = parse_bool_flag(fields.get("use_ai"), default=True)
    file_bytes: bytes | None = raw_bytes if (raw_bytes and raw_filename) else (raw_bytes or None)
    file_name = raw_filename
    if not text.strip() and not file_bytes:
        raise HTTPException(status_code=400, detail="Enter some text or attach/paste a screenshot.")
    return await process_omni_submission(
        request=request,
        user=user,
        client_id=str(fields.get("client_id") or ""),
        text=text,
        local_date=local_date,
        occurred_at=occurred_at,
        file_bytes=file_bytes,
        file_name=file_name,
        keep_lab_file=keep_lab_file,
        allow_raw_image=allow_raw_image,
        use_ai=use_ai,
    )


@router.post("/api/omni-log/batch-sync")
async def omni_log_batch_sync(
    request: Request,
    req: BatchSyncRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    for item in req.items:
        file_bytes: bytes | None = None
        file_name = item.image_name or ""
        if item.image_data_url and "," in item.image_data_url:
            header, b64 = item.image_data_url.split(",", 1)
            try:
                file_bytes = await asyncio.to_thread(base64.b64decode, b64)
                if not file_name:
                    m = re.search(r"image/(\w+)", header)
                    file_name = f"queued.{m.group(1) if m else 'png'}"
            except Exception:
                file_bytes = None
        try:
            res = await process_omni_submission(
                request=request,
                user=user,
                client_id=item.client_id,
                text=item.text,
                local_date=item.local_date,
                occurred_at=item.occurred_at,
                file_bytes=file_bytes,
                file_name=file_name,
                keep_lab_file=item.keep_lab_file,
                allow_raw_image=item.allow_raw_image,
                use_ai=True,
            )
            results.append({"client_id": item.client_id, "ok": True, **res})
        except HTTPException as exc:
            results.append({"client_id": item.client_id, "ok": False, "error": str(exc.detail)})
        except Exception as exc:
            logger.warning("Batch sync failed for client_id=%s: %s", item.client_id, exc)
            results.append({"client_id": item.client_id, "ok": False, "error": "Could not sync queued entry."})
    return {"ok": True, "results": results}
