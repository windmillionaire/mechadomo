"""Language profiles and placement calibration routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from app.audio_coach import AudioCoachError
from app.db.schema import utc_now
from app.routes.deps import (
    AppRuntime,
    enforce_usage_caps,
    get_current_user,
    get_runtime,
    overlay_profiles_memory_stats,
    push_starter_cards_to_memory,
    resolve_user_profile,
    resolve_user_tz,
)
from app.starter_decks import PRESET_CATALOG, get_placement_items

router = APIRouter()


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
    activate: bool = True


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
    profile_id: str = ""


def _enriched_profiles_bundle(
    request: Request,
    rt: AppRuntime,
    user: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    tz = resolve_user_tz(request, rt, user)
    profiles = rt.db.list_profiles_with_stats(user["id"], tz_name=tz)
    active = next((p for p in profiles if p.get("is_active")), None)
    if active is None:
        raw_active = rt.db.get_active_profile(user["id"])
        profiles = rt.db.list_profiles_with_stats(user["id"], tz_name=tz)
        active = next((p for p in profiles if p["id"] == raw_active["id"]), raw_active)
    overlay_profiles_memory_stats(rt, user, profiles)
    active = next((p for p in profiles if p["id"] == active["id"]), active)
    return active, profiles


@router.get("/api/profiles")
def list_profiles(
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    active, profiles = _enriched_profiles_bundle(request, rt, user)
    return {
        "active_profile": active,
        "profiles": profiles,
        "presets": list(PRESET_CATALOG.values()),
    }


@router.post("/api/profiles")
def create_profile(
    body: CreateProfilePayload,
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    overrides = body.model_dump(exclude={"preset_key", "activate"}, exclude_none=True)
    prof = rt.db.create_profile_from_preset(
        user["id"],
        body.preset_key,
        overrides=overrides,
        activate=body.activate,
    )
    push_starter_cards_to_memory(rt, user, prof, body.preset_key)
    active, profiles = _enriched_profiles_bundle(request, rt, user)
    enriched_prof = next((p for p in profiles if p["id"] == prof["id"]), prof)
    return {"ok": True, "profile": enriched_prof, "active_profile": active, "profiles": profiles}


@router.patch("/api/profiles/{profile_id}")
def update_profile(
    profile_id: str,
    body: UpdateProfilePayload,
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    prof = rt.db.update_profile(user["id"], profile_id, body.model_dump(exclude_none=True))
    if not prof:
        raise HTTPException(status_code=404, detail="Profile not found.")
    if rt.memory_client.is_configured and (
        body.daily_new_limit is not None or body.spoken_dialect is not None
    ):
        rt.memory_client.update_deck(
            str(user["email"]),
            str(prof["name"]),
            daily_new_limit=int(prof["daily_new_limit"]) if body.daily_new_limit is not None else None,
            tts_dialect=str(prof["spoken_dialect"]) if body.spoken_dialect is not None else None,
        )
    active, profiles = _enriched_profiles_bundle(request, rt, user)
    enriched_prof = next((p for p in profiles if p["id"] == prof["id"]), prof)
    return {"ok": True, "profile": enriched_prof, "active_profile": active, "profiles": profiles}


@router.post("/api/profiles/{profile_id}/activate")
def activate_profile(
    profile_id: str,
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    prof = rt.db.get_profile(user["id"], profile_id)
    if not prof:
        raise HTTPException(status_code=404, detail="Profile not found.")
    rt.db.set_active_profile(user["id"], profile_id)
    active, profiles = _enriched_profiles_bundle(request, rt, user)
    return {"ok": True, "profile": active, "active_profile": active, "profiles": profiles}


@router.delete("/api/profiles/{profile_id}")
def delete_profile(
    profile_id: str,
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if not rt.db.delete_profile(user["id"], profile_id):
        raise HTTPException(
            status_code=400, detail="Cannot delete your only language profile."
        )
    active, profiles = _enriched_profiles_bundle(request, rt, user)
    return {
        "ok": True,
        "active_profile": active,
        "profiles": profiles,
    }


@router.get("/api/placement/items")
def placement_items(
    profile_id: str = Query(default=""),
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    prof = resolve_user_profile(rt, user["id"], profile_id)
    return {"profile_id": prof["id"], "profile_name": prof["name"], "items": get_placement_items(prof["target_lang"])}


@router.post("/api/placement/evaluate")
def placement_evaluate(
    body: PlacementEvalPayload,
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    enforce_usage_caps(rt, user)
    prof = resolve_user_profile(rt, user["id"], body.profile_id)
    if not body.responses:
        raise HTTPException(status_code=400, detail="Submit at least one diagnostic answer.")
    try:
        result = rt.coach.evaluate_placement(profile=prof, responses=body.responses)
    except AudioCoachError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    usage = result.pop("usage", {})
    result["evaluated_at"] = utc_now()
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
    if rt.memory_client.is_configured and updated is not None:
        rt.memory_client.update_deck(
            str(user["email"]),
            str(updated["name"]),
            daily_new_limit=int(result["recommended_daily_new"]),
        )
    active, profiles = _enriched_profiles_bundle(request, rt, user)
    enriched_updated = next((p for p in profiles if p["id"] == prof["id"]), updated)
    return {
        "ok": True,
        "placement": result,
        "profile": enriched_updated,
        "active_profile": active,
        "profiles": profiles,
    }
