"""Export and PWA Web Share Target fallback routes for Memory."""

from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from toolbox_core.csv_safe import sanitize_csv_row

from app.routes.deps import get_db, require_user

router = APIRouter()


@router.get("/api/export")
def api_export(
    request: Request,
    format: str = Query(default="json"),
    user: dict[str, Any] = Depends(require_user),
) -> Any:
    db = get_db(request)
    data = db.export_user_data(user["id"])
    if format.strip().lower() == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "id",
                "deck",
                "card_type",
                "front",
                "back",
                "hint",
                "notes",
                "tags",
                "source_app",
                "source_label",
                "state",
                "reps",
                "lapses",
                "due_at",
                "suspended",
            ]
        )
        for c in data["cards"]:
            writer.writerow(
                sanitize_csv_row(
                    [
                        c["id"],
                        c["deck"],
                        c["card_type"],
                        c["front"],
                        c["back"],
                        c["hint"],
                        c["notes"],
                        ", ".join(c.get("tags") or []),
                        c["source_app"],
                        c["source_label"],
                        c["state"],
                        c["reps"],
                        c["lapses"],
                        c["due_at"],
                        "1" if c["suspended"] else "0",
                    ]
                )
            )
        buf.seek(0)
        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="memory-cards.csv"'},
        )
    return JSONResponse(
        content=data,
        headers={"Content-Disposition": 'attachment; filename="memory-export.json"'},
    )


@router.get("/share-target")
def share_target_get() -> RedirectResponse:
    return RedirectResponse(url="/", status_code=303)


@router.post("/share-target")
def share_target_post() -> RedirectResponse:
    return RedirectResponse(url="/?share_error=sw_not_ready", status_code=303)
