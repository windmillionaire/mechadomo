"""Overview analytics, user settings, sample data, export, and cause bucket routes."""

from __future__ import annotations

import csv
import io
import json
import shutil
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse

from app.routes.deps import (
    build_user_overview,
    get_current_user,
    get_db,
    get_settings,
)
from app.routes.schemas import CauseCreateRequest, CauseUpdateRequest, SettingsUpdateRequest
from toolbox_core.csv_safe import sanitize_csv_row
from toolbox_core.uploads import read_request_body_capped

router = APIRouter()


@router.get("/api/overview")
def api_overview(
    request: Request,
    timeframe: str = Query(default="12m"),
    year: int | None = Query(default=None),
    channel: str = Query(default="all"),
    custom_from: str = Query(default=""),
    custom_to: str = Query(default=""),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    ov, _ = build_user_overview(
        cfg,
        db,
        user,
        timeframe=timeframe,
        year=year,
        channel=channel,
        custom_from=custom_from,
        custom_to=custom_to,
    )
    ov["settings"] = db.get_user_settings(user["id"])
    ov["causes"] = db.list_causes(user["id"])
    ov["checkpoints"] = db.list_daf_checkpoints(user["id"])[:10]
    ov["slates"] = db.list_slates(user["id"])
    ov["can_seed_sample"] = not db.has_user_data(user["id"])
    ov["import_batches"] = db.list_import_batches(user["id"], limit=15)
    return ov


@router.patch("/api/settings")
def api_update_settings(
    request: Request,
    body: SettingsUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return get_db(request).update_user_settings(user["id"], body.model_dump(exclude_none=True))


@router.post("/api/sample/seed")
def api_seed_sample(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    try:
        return get_db(request).seed_sample_data(user["id"])
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/api/sample/clear")
async def api_clear_sample(
    request: Request,
    force: bool = Query(default=False),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    eff_force = bool(force)
    if not eff_force:
        ctype = (request.headers.get("content-type") or "").lower()
        if "application/json" in ctype:
            raw_body = await read_request_body_capped(request, 64 * 1024)
            if raw_body:
                try:
                    parsed = json.loads(raw_body.decode("utf-8"))
                    if isinstance(parsed, dict) and parsed.get("force") is True:
                        eff_force = True
                except (ValueError, UnicodeDecodeError):
                    pass

    if not eff_force:
        try:
            db.clear_sample_data(user["id"])
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"cleared": True}

    db.clear_all_user_data(user["id"])
    docs_dir = cfg.user_org_docs_dir(user["id"])
    if docs_dir.is_dir():
        for entry in docs_dir.iterdir():
            try:
                if entry.is_dir() and not entry.is_symlink():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink(missing_ok=True)
            except OSError:
                pass
    return {"cleared": True}


@router.get("/api/export")
def api_export(
    request: Request,
    format: str = Query(default="json"),
    user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    db = get_db(request)
    fmt = format.strip().lower()
    base_headers = {
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    }
    if fmt == "csv":
        grants = db.list_grants(user["id"])
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(
            ["grant_date", "org_name", "ein", "cause", "amount_usd", "channel", "status", "designation", "memo"]
        )
        for g in grants:
            w.writerow(
                sanitize_csv_row(
                    [
                        g["grant_date"],
                        g["org_name"],
                        g.get("org_ein_formatted", ""),
                        g.get("cause_name") or "",
                        f"{float(g['amount_usd']):.2f}",
                        g["channel"],
                        g["status"],
                        g.get("designation", ""),
                        g.get("memo", ""),
                    ]
                )
            )
        return Response(
            content=buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={
                **base_headers,
                "Content-Disposition": 'attachment; filename="giving-grants-export.csv"',
            },
        )
    payload = db.export_all_user_data(user["id"])
    return JSONResponse(
        content=payload,
        headers={
            **base_headers,
            "Content-Disposition": 'attachment; filename="giving-planner-export.json"',
        },
    )


# ── Causes ───────────────────────────────────────────────────────────────────


@router.get("/api/causes")
def api_list_causes(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    return get_db(request).list_causes(user["id"])


@router.post("/api/causes", status_code=201)
def api_create_cause(
    request: Request,
    body: CauseCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return get_db(request).create_cause(user["id"], **body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/api/causes/{cause_id}")
def api_update_cause(
    request: Request,
    cause_id: str,
    body: CauseUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    updated = get_db(request).update_cause(user["id"], cause_id, body.model_dump(exclude_none=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Cause bucket not found.")
    return updated


@router.delete("/api/causes/{cause_id}")
def api_delete_cause(
    request: Request,
    cause_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    if not get_db(request).delete_cause(user["id"], cause_id):
        raise HTTPException(status_code=404, detail="Cause bucket not found.")
    return {"deleted": True}
