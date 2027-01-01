from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.routes.deps import get_current_user, get_runtime

router = APIRouter()


class TagCreateRequest(BaseModel):
    label: str = Field(min_length=1, max_length=40)
    slug: str = ""
    category: str = "context"


@router.post("/api/tags")
def create_tag(
    request: Request,
    req: TagCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    try:
        tag = rt.db.add_user_tag(
            user["id"],
            label=req.label,
            slug=req.slug,
            category=req.category,
            source="user",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"tag": tag}


@router.delete("/api/tags/{slug}")
def delete_tag(
    request: Request,
    slug: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    rt = get_runtime(request)
    if not rt.db.remove_user_tag(user["id"], slug):
        raise HTTPException(status_code=404, detail="Tag not found.")
    return {"ok": True}
