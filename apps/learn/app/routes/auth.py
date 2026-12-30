"""Usage and JSON export routes for Learn."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.routes.deps import get_db, require_user

router = APIRouter()


@router.get("/api/usage")
def api_usage(request: Request, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    db = get_db(request)
    out: dict[str, Any] = {"me": db.get_monthly_usage(user["id"])}
    if user["role"] == "admin":
        out["app"] = db.get_monthly_usage(None)
    return out


@router.get("/api/export")
def api_export(request: Request, user: dict[str, Any] = Depends(require_user)) -> JSONResponse:
    db = get_db(request)
    data = db.export_user_data(user["id"])
    return JSONResponse(
        content=data,
        headers={"Content-Disposition": 'attachment; filename="learn-export.json"'},
    )
