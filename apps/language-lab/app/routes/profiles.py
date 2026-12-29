"""User preferences, language profiles, and placement calibration routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.audio_coach import AudioCoachError
from app.routes.deps import AppRuntime, enforce_usage_caps, get_current_user, get_runtime
from app.starter_decks import PRESET_CATALOG, get_placement_items

router = APIRouter()


class PreferencesPayload(BaseModel):
    accent_mode: str


class CreateProfilePayload(BaseModel):
    preset_key: str = "spanish_travel"
    name: str | None = None
    target_lang: str | None = None
    spoken_dialect: str | None = None
    listening_dialect: str | None = None
    secondary_lang: str | None = None
    cefr_level: str | None = None
    goal_title: str | None = None
    goal_date: str | None = None
    interests: list[str] | None = None
    notes: str | None = None
    daily_new_limit: int | None = None


class UpdateProfilePayload(BaseModel):
    name: str | None = None
    target_lang: str | None = None
    spoken_dialect: str | None = None
    listening_dialect: str | None = None
    secondary_lang: str | None = None
    cefr_level: str | None = None
    goal_title: str | None = None
    goal_date: str | None = None
    interests: list[str] | None = None
    notes: str | None = None
    daily_new_limit: int | None = None


class PlacementEvalPayload(BaseModel):
    responses: list[dict[str, Any]]


@router.patch("/api/preferences")
def update_preferences(
    body: PreferencesPayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    mode = rt.db.set_user_accent_mode(user["id"], body.accent_mode)
    return {"ok": True, "accent_mode": mode}


@router.get("/api/profiles")
def list_profiles(
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return {
        "active_profile": rt.db.get_active_profile(user["id"]),
        "profiles": rt.db.list_profiles(user["id"]),
        "presets": list(PRESET_CATALOG.values()),
    }


@router.post("/api/profiles")
def create_profile(
    body: CreateProfilePayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    overrides = body.model_dump(exclude={"preset_key"}, exclude_none=True)
    prof = rt.db.create_profile_from_preset(user["id"], body.preset_key, overrides=overrides)
    return {"ok": True, "profile": prof, "profiles": rt.db.list_profiles(user["id"])}


@router.patch("/api/profiles/{profile_id}")
def update_profile(
    profile_id: str,
    body: UpdateProfilePayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    prof = rt.db.update_profile(user["id"], profile_id, body.model_dump(exclude_none=True))
    if not prof:
        raise HTTPException(status_code=404, detail="Profile not found.")
    return {"ok": True, "profile": prof}


@router.post("/api/profiles/{profile_id}/activate")
def activate_profile(
    profile_id: str,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    prof = rt.db.get_profile(user["id"], profile_id)
    if not prof:
        raise HTTPException(status_code=404, detail="Profile not found.")
    rt.db.set_active_profile(user["id"], profile_id)
    return {"ok": True, "profile": prof}


@router.delete("/api/profiles/{profile_id}")
def delete_profile(
    profile_id: str,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if not rt.db.delete_profile(user["id"], profile_id):
        raise HTTPException(
            status_code=400, detail="Cannot delete your only language profile."
        )
    return {
        "ok": True,
        "active_profile": rt.db.get_active_profile(user["id"]),
        "profiles": rt.db.list_profiles(user["id"]),
    }


@router.get("/api/placement/items")
def placement_items(
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    prof = rt.db.get_active_profile(user["id"])
    return {"profile_id": prof["id"], "items": get_placement_items(prof["target_lang"])}


@router.post("/api/placement/evaluate")
def placement_evaluate(
    body: PlacementEvalPayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    enforce_usage_caps(rt, user)
    prof = rt.db.get_active_profile(user["id"])
    if not body.responses:
        raise HTTPException(status_code=400, detail="Submit at least one diagnostic answer.")
    try:
        result = rt.coach.evaluate_placement(profile=prof, responses=body.responses)
    except AudioCoachError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    usage = result.pop("usage", {})
    rt.db.log_usage(
        user_id=user["id"],
        workflow="placement",
        model=str(result.get("model_used") or rt.cfg.accent_model),
        input_tokens=usage.get("input_tokens", 0),
        output_tokens=usage.get("output_tokens", 0),
        cached_tokens=usage.get("cached_tokens", 0),
    )
    updated = rt.db.update_profile(
        user["id"],
        prof["id"],
        {
            "cefr_level": result["cefr_level"],
            "daily_new_limit": result["recommended_daily_new"],
            "placement": result,
        },
    )
    return {"ok": True, "placement": result, "profile": updated}
