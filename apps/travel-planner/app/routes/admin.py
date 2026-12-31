"""Admin allowlist inspection routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request

from app.db.sample_data import SAMPLE_COTRAVELERS
from app.routes.deps import get_db, get_settings, require_admin
from toolbox_core.sample_workspace import is_sample_user

router = APIRouter()


@router.get("/api/allowlist")
def get_allowlist(
    request: Request,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    if is_sample_user(admin):
        entries = [
            {
                "email": str(admin["email"]).strip().lower(),
                "role": "admin",
                "name": str(admin.get("name") or ""),
                "picture": str(admin.get("picture") or ""),
                "signed_in": True,
            }
        ]
        for spec in SAMPLE_COTRAVELERS:
            entries.append({
                "email": spec["email"],
                "role": "member",
                "name": spec["name"],
                "picture": "",
                "signed_in": True,
            })
        return {"entries": entries}

    admins, members = cfg.effective_allowlists()
    known = db.list_users_by_email()
    entries = []
    for email in sorted(admins):
        prof = known.get(email) or {}
        entries.append({
            "email": email,
            "role": "admin",
            "name": prof.get("name", ""),
            "picture": prof.get("picture", ""),
            "signed_in": bool(prof),
        })
    for email in sorted(members):
        prof = known.get(email) or {}
        entries.append({
            "email": email,
            "role": "member",
            "name": prof.get("name", ""),
            "picture": prof.get("picture", ""),
            "signed_in": bool(prof),
        })
    return {"entries": entries}
