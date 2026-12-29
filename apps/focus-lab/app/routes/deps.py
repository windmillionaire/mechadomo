from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from email.parser import BytesParser
from email.policy import default as email_default_policy
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import HTTPException, Request, Response
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.analytics import build_analytics_bundle, suggest_tags_from_history
from app.catalog import EXPERIMENT_CATALOG
from app.config import Settings
from app.db import FocusDB
from app.extractor import MAX_EXTRACT_BYTES
from toolbox_core.auth import TokenSigner
from toolbox_core.config import check_usage_budget
from toolbox_core.gemini_extract import resolve_media_mime
from toolbox_core.proposals import ProposalRegistry
from toolbox_core.tz import resolve_request_tz

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass
class AppRuntime:
    """Per-app runtime state attached to ``app.state.runtime``."""

    cfg: Settings
    db: FocusDB
    signer: TokenSigner
    proposal_registry: ProposalRegistry
    coach: Any
    extractor: Any


def get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


def get_current_user(request: Request, response: Response) -> dict[str, Any]:
    return request.app.state.current_user(request, response)


def validate_date(raw: str | None, fallback: str | None = None) -> str:
    val = (raw or "").strip()[:10]
    if val and DATE_RE.match(val):
        try:
            date.fromisoformat(val)
            return val
        except ValueError:
            pass
    return fallback or date.today().isoformat()


def user_tz(
    rt: AppRuntime,
    request: Request,
    uid: str,
    profile: dict[str, Any] | None = None,
) -> str:
    prof = profile if profile is not None else rt.db.get_profile(uid)
    return resolve_request_tz(request, pinned_tz=prof.get("timezone"))


def check_usage_limits(rt: AppRuntime, user: dict[str, Any], auth_mode: str) -> None:
    if auth_mode != "api_key":
        return

    def _get_monthly_usage(email: str | None) -> dict[str, Any]:
        usage = rt.db.monthly_usage(user["id"] if email is not None else None)
        return {
            "total_tokens": usage["total_tokens"],
            "cost_usd": usage["total_usd"],
        }

    check_usage_budget(rt.cfg, user, _get_monthly_usage)


async def parse_extract_request(
    request: Request,
    *,
    empty_detail: str,
) -> tuple[bytes, str, str, str, str]:
    """Parse JSON, form-urlencoded, or multipart extract requests (stdlib fallback if python-multipart absent)."""
    content_type = (request.headers.get("content-type") or "").lower()
    text = ""
    mode = "experiment"
    file_bytes = b""
    mime_type = ""
    filename = ""

    if "application/json" in content_type or not content_type:
        try:
            body = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON request body.") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Request body must be a JSON object.")
        text = str(body.get("text") or "")
        mode = str(body.get("mode") or "experiment")
    elif "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        try:
            form = await request.form()
            text = str(form.get("text") or "")
            mode = str(form.get("mode") or "experiment")
            upload = form.get("file") or form.get("image") or form.get("media")
            if isinstance(upload, StarletteUploadFile):
                filename = str(upload.filename or "")
                raw_ct = str(upload.content_type or "")
                raw_data = await upload.read()
                if raw_data:
                    if len(raw_data) > MAX_EXTRACT_BYTES:
                        raise HTTPException(status_code=413, detail="File exceeds 12 MB limit.")
                    file_bytes = bytes(raw_data)
                    mime_type = resolve_media_mime(raw_ct, filename)
        except (RuntimeError, AssertionError):
            raw_body = await request.body()
            if "application/x-www-form-urlencoded" in content_type:
                parsed_qs = parse_qs(raw_body.decode("utf-8", errors="replace"), keep_blank_values=True)
                text = (parsed_qs.get("text") or [""])[0]
                mode = (parsed_qs.get("mode") or ["experiment"])[0]
            else:
                raw_ct_hdr = request.headers.get("content-type") or ""
                msg = BytesParser(policy=email_default_policy).parsebytes(
                    f"Content-Type: {raw_ct_hdr}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1")
                    + raw_body
                )
                for part in msg.iter_parts():
                    field_name = part.get_param("name", header="content-disposition")
                    if not field_name:
                        continue
                    part_filename = part.get_filename()
                    raw_payload = part.get_payload(decode=True)
                    part_bytes = raw_payload if isinstance(raw_payload, bytes) else b""
                    if part_filename or field_name in {"file", "image", "media"}:
                        if part_bytes:
                            if len(part_bytes) > MAX_EXTRACT_BYTES:
                                raise HTTPException(status_code=413, detail="File exceeds 12 MB limit.") from None
                            file_bytes = part_bytes
                            filename = str(part_filename or "")
                            mime_type = resolve_media_mime(part.get_content_type() or "", filename)
                    elif field_name == "text":
                        text = part_bytes.decode("utf-8", errors="replace")
                    elif field_name == "mode":
                        mode = part_bytes.decode("utf-8", errors="replace")
    else:
        raise HTTPException(status_code=415, detail="Unsupported content type for extraction.")

    if not file_bytes and not text.strip():
        raise HTTPException(status_code=400, detail=empty_detail)
    return file_bytes, mime_type, filename, text, mode


def export_user_workspace(
    rt: AppRuntime,
    user_id: str,
    today_str: str,
    window_days: int = 30,
    tz_name: str = "UTC",
) -> tuple[Path, dict[str, Any]]:
    ws = rt.cfg.user_workspace_dir(user_id)
    since = (date.fromisoformat(today_str) - timedelta(days=max(60, window_days))).isoformat()
    daily_logs = rt.db.list_daily_logs(user_id, since_date=since, limit=120)
    pulses = rt.db.list_pulses(user_id, since_date=since, limit=1000)
    experiments = rt.db.list_experiments(user_id)
    checkins = rt.db.list_experiment_checkins(user_id, since_date=since)
    profile = rt.db.get_profile(user_id)
    facet_config = rt.db.get_facet_config(user_id)
    user_tags = rt.db.list_user_tags(user_id)
    medications = rt.db.list_medications(user_id)
    custom_ideas = rt.db.list_custom_ideas(user_id)
    analytics = build_analytics_bundle(
        daily_logs=daily_logs,
        pulses=pulses,
        experiments=experiments,
        checkins=checkins,
        today_str=today_str,
        window_days=window_days,
        user_tags=user_tags,
        medications=medications,
        facet_config=facet_config,
        tz_name=tz_name,
    )
    dismissed_slugs = rt.db.list_dismissed_tag_suggestions(user_id)
    tag_suggestions = suggest_tags_from_history(
        pulses=pulses,
        existing_tag_slugs={t["slug"] for t in user_tags} | dismissed_slugs,
    )
    snapshot = {
        "exported_today": today_str,
        "effective_timezone": tz_name,
        "profile": {
            "timezone": profile["timezone"] or tz_name,
            "pinned_timezone": profile["timezone"],
            "med_name": profile["med_name"],
            "med_typical_dose": profile["med_typical_dose"],
            "notes": profile["notes"],
        },
        "facet_config": facet_config,
        "medications": medications,
        "user_tags": user_tags,
        "tag_suggestions": tag_suggestions,
        "custom_ideas": custom_ideas,
        "analytics": analytics,
        "entries": pulses[:200],
        "experiment_checkins": checkins[:200],
        "legacy_daily_logs": daily_logs[:60],
        "available_catalog_keys": [item["key"] for item in EXPERIMENT_CATALOG] + [i["key"] for i in custom_ideas],
    }
    (ws / "focus_snapshot.json").write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
    return ws, analytics
