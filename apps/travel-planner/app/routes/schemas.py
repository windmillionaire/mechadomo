"""Pydantic request schemas for Travel Planner API routes."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class LegInput(BaseModel):
    name: str
    region: str = ""
    country: str = ""
    start_date: str = ""
    end_date: str = ""
    nights: int = 0
    lat: float | None = None
    lng: float | None = None
    timezone: str = ""
    notes: str = ""


class LegUpdateRequest(BaseModel):
    position: int | None = None
    name: str | None = None
    region: str | None = None
    country: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    nights: int | None = None
    lat: float | None = None
    lng: float | None = None
    timezone: str | None = None
    notes: str | None = None


class ShiftDatesRequest(BaseModel):
    start_date: str
    shift_schedule_items: bool = False


class LegReorderRequest(BaseModel):
    leg_ids: list[str]


class ScheduleReorderRequest(BaseModel):
    item_ids: list[str]


class ChecklistToggleRequest(BaseModel):
    group_id: str
    item_id: str
    checked: bool


class TripCreateRequest(BaseModel):
    title: str
    description: str = ""
    home_origin: str = ""
    budget_notes: str = ""
    current_stage: str = "destinations"
    model: str = ""
    effort: str = ""
    member_emails: list[str] = []
    legs: list[LegInput] = []


class TripUpdateRequest(BaseModel):
    title: str | None = None
    description: str | None = None
    home_origin: str | None = None
    budget_notes: str | None = None
    current_stage: str | None = None
    model: str | None = None
    effort: str | None = None
    member_emails: list[str] | None = None


class TurnCreateRequest(BaseModel):
    prompt: str
    attachments: list[str] = []
    stage_context: str = ""
    viewing_context: str = ""
    model: str | None = None
    effort: str | None = None


class ArtifactGenerateRequest(BaseModel):
    template_type: str = "destination_comparison"
    stage: str = ""
    leg_id: str = ""
    artifact_id: str = ""  # When set, refines existing artifact in place
    option_count: int = 4
    focus: str = ""
    model: str | None = None
    effort: str | None = None


class ArtifactManualCreateRequest(BaseModel):
    template_type: str = "destination_comparison"
    stage: str = ""
    title: str
    summary: str = ""
    leg_id: str = ""
    data: dict[str, Any] = {}


class ArtifactUpdateRequest(BaseModel):
    title: str | None = None
    summary: str | None = None
    leg_id: str | None = None
    data: dict[str, Any] | None = None


class CommentCreateRequest(BaseModel):
    option_id: str = ""
    body: str


class ApprovalToggleRequest(BaseModel):
    option_id: str = ""
    vote: str = "yes"


class DecisionCreateRequest(BaseModel):
    stage: str
    leg_id: str = ""
    artifact_id: str = ""
    option_id: str = ""
    title: str = ""
    summary: str = ""
    details: dict[str, Any] = {}
    booking_status: str = "decided"
    booking_url: str = ""
    confirmation_code: str = ""
    estimated_cost: float | None = None
    currency: str = "USD"
    attachment_filename: str = ""
    replace_existing: bool = True
    apply_legs: bool = False
    trip_start_date: str = ""


class DecisionUpdateRequest(BaseModel):
    leg_id: str | None = None
    title: str | None = None
    summary: str | None = None
    details: dict[str, Any] | None = None
    booking_status: str | None = None
    booking_url: str | None = None
    confirmation_code: str | None = None
    estimated_cost: float | None = None
    currency: str | None = None
    attachment_filename: str | None = None


class DecisionPrefillRequest(BaseModel):
    stage: str = "destinations"
    artifact_id: str = ""
    option_id: str = ""
    decision_id: str = ""
    title_hint: str = ""
    summary_hint: str = ""


class ScheduleItemCreateRequest(BaseModel):
    title: str
    leg_id: str = ""
    day_date: str = ""
    day_index: int | None = None
    time_slot: str = "anytime"
    start_time: str = ""
    end_time: str = ""
    category: str = "sight"
    location_name: str = ""
    address: str = ""
    local_address: str = ""
    lat: float | None = None
    lng: float | None = None
    notes: str = ""
    booking_status: str = "idea"
    booking_url: str = ""
    confirmation_code: str = ""
    estimated_cost: float | None = None
    currency: str = "USD"
    attachment_filename: str = ""
    source_artifact_id: str = ""
    source_option_id: str = ""


class ScheduleItemUpdateRequest(BaseModel):
    leg_id: str | None = None
    day_date: str | None = None
    day_index: int | None = None
    clear_day: bool = False
    time_slot: str | None = None
    start_time: str | None = None
    end_time: str | None = None
    title: str | None = None
    category: str | None = None
    location_name: str | None = None
    address: str | None = None
    local_address: str | None = None
    lat: float | None = None
    lng: float | None = None
    notes: str | None = None
    booking_status: str | None = None
    booking_url: str | None = None
    confirmation_code: str | None = None
    estimated_cost: float | None = None
    currency: str | None = None
    attachment_filename: str | None = None
    position: int | None = None


class ApplyProposalRequest(BaseModel):
    artifact_id: str
    day_id: str = ""
    replace_unbooked: bool = False


class UploadOfflineToggleRequest(BaseModel):
    offline_include: bool
