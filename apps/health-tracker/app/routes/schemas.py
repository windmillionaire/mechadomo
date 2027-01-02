"""Pydantic request schemas for Health Tracker HTTP endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class GoogleAuthRequest(BaseModel):
    credential: str


class DevLoginRequest(BaseModel):
    email: str = ""


class ProfileUpdateRequest(BaseModel):
    age: int | None = Field(default=None, ge=1, le=120)
    sex: str | None = Field(default=None, max_length=24)
    height_in: float | None = Field(default=None, ge=30, le=96)
    units: str | None = None
    timezone: str | None = Field(default=None, max_length=64)
    target_weight_lb: float | None = Field(default=None, ge=50, le=600)
    target_bp_sys: int | None = Field(default=None, ge=80, le=200)
    target_bp_dia: int | None = Field(default=None, ge=40, le=130)
    target_sleep_hours: float | None = Field(default=None, ge=3.0, le=14.0)
    goals_text: str | None = Field(default=None, max_length=2000)
    health_notes: str | None = Field(default=None, max_length=16000)
    doctor_questions: list[str] | None = None


class EntryCreateRequest(BaseModel):
    entry_type: str = "meal"
    local_date: str = ""
    occurred_at: str = ""
    title: str = Field(..., min_length=1, max_length=200)
    meal_slot: str = ""
    tags: list[str] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)
    confidence: str = "high"
    needs_review: bool = False
    notes: str = ""


class EntryUpdateRequest(BaseModel):
    entry_type: str | None = None
    local_date: str | None = None
    occurred_at: str | None = None
    title: str | None = None
    meal_slot: str | None = None
    tags: list[str] | None = None
    metrics: dict[str, Any] | None = None
    confidence: str | None = None
    needs_review: bool | None = None
    notes: str | None = None


class VitalCreateRequest(BaseModel):
    vital_type: str
    local_date: str = ""
    recorded_at: str = ""
    time_of_day: str = ""
    weight_lb: float | None = None
    body_fat_pct: float | None = None
    systolic: int | None = None
    diastolic: int | None = None
    pulse: int | None = None
    sleep_hours: float | None = None
    sleep_quality: int | None = Field(default=None, ge=1, le=5)
    bedtime: str = Field(default="", max_length=10)
    wake_time: str = Field(default="", max_length=10)
    awakenings: int | None = None
    hrv_ms: float | None = None
    resting_hr: int | None = None
    needs_review: bool = False
    notes: str = ""


class VitalUpdateRequest(BaseModel):
    local_date: str | None = None
    recorded_at: str | None = None
    time_of_day: str | None = None
    weight_lb: float | None = None
    body_fat_pct: float | None = None
    systolic: int | None = None
    diastolic: int | None = None
    pulse: int | None = None
    sleep_hours: float | None = None
    sleep_quality: int | None = Field(default=None, ge=1, le=5)
    bedtime: str | None = Field(default=None, max_length=10)
    wake_time: str | None = Field(default=None, max_length=10)
    awakenings: int | None = None
    hrv_ms: float | None = None
    resting_hr: int | None = None
    needs_review: bool | None = None
    notes: str | None = None


class MedCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    kind: str = "medication"
    dose: str = ""
    schedule_slot: str = "morning"
    schedule_day: str = ""
    active: bool = True
    started_on: str = ""
    ended_on: str = ""
    intended_effect: str = ""
    change_note: str = ""
    notes: str = ""


class MedUpdateRequest(BaseModel):
    name: str | None = None
    kind: str | None = None
    dose: str | None = None
    schedule_slot: str | None = None
    schedule_day: str | None = None
    active: bool | None = None
    started_on: str | None = None
    ended_on: str | None = None
    intended_effect: str | None = None
    change_note: str | None = None
    notes: str | None = None
    dose_effective_on: str | None = None


class MedDoseChangeRequest(BaseModel):
    dose: str = Field(..., min_length=1, max_length=80)
    effective_on: str = ""
    change_reason: str = Field(default="", max_length=300)


class MedStackLogRequest(BaseModel):
    schedule_slot: str = "morning"
    schedule_day: str = ""
    local_date: str = ""
    taken_at: str = ""


class MedEventCreateRequest(BaseModel):
    regimen_id: str | None = None
    med_name: str = Field(..., min_length=1, max_length=120)
    dose: str = ""
    schedule_slot: str = "prn"
    local_date: str = ""
    taken_at: str = ""
    status: str = "taken"
    notes: str = ""


class MedEventUpdateRequest(BaseModel):
    med_name: str | None = Field(default=None, min_length=1, max_length=120)
    dose: str | None = Field(default=None, max_length=80)
    schedule_slot: str | None = Field(default=None, max_length=20)
    local_date: str | None = Field(default=None, max_length=10)
    taken_at: str | None = Field(default=None, max_length=32)
    status: str | None = Field(default=None, max_length=20)
    notes: str | None = Field(default=None, max_length=500)


class TrackerCreateRequest(BaseModel):
    label: str = Field(..., min_length=1, max_length=64)
    key: str = Field(default="", max_length=40)
    description: str = Field(default="", max_length=240)
    input_type: str = "scale"
    scale_max: int = Field(default=5, ge=2, le=5)
    scale_labels: dict[str, str] | list[str] | None = None
    unit: str = Field(default="", max_length=20)
    cadence: str = "daily"
    aggregation: str = ""
    good_dir: str = "higher"
    prompt_in_checkin: bool | None = None
    active: bool = True
    sort_order: int = 100


class TrackerUpdateRequest(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=240)
    input_type: str | None = None
    scale_max: int | None = Field(default=None, ge=2, le=5)
    scale_labels: dict[str, str] | list[str] | None = None
    unit: str | None = Field(default=None, max_length=20)
    cadence: str | None = None
    aggregation: str | None = None
    good_dir: str | None = None
    prompt_in_checkin: bool | None = None
    active: bool | None = None
    sort_order: int | None = None


class TrackerLogCreateRequest(BaseModel):
    value_num: float
    local_date: str = ""
    occurred_at: str = ""
    note: str = Field(default="", max_length=500)
    source: str = "tap"
    replace_daily: bool = False


class TrackerLogUpdateRequest(BaseModel):
    value_num: float | None = None
    local_date: str | None = None
    occurred_at: str | None = None
    note: str | None = Field(default=None, max_length=500)


class DailyCheckinSkipRequest(BaseModel):
    key: str = Field(..., min_length=1, max_length=64)
    local_date: str = ""
    skipped: bool = True


class LabCreateRequest(BaseModel):
    test_date: str = ""
    panel_name: str = "General"
    biomarker: str = Field(..., min_length=1, max_length=120)
    value_num: float | None = None
    value_text: str = ""
    unit: str = ""
    ref_low: float | None = None
    ref_high: float | None = None
    flag: str = "normal"
    notes: str = ""


class LabUpdateRequest(BaseModel):
    test_date: str | None = None
    panel_name: str | None = None
    biomarker: str | None = None
    value_num: float | None = None
    value_text: str | None = None
    unit: str | None = None
    ref_low: float | None = None
    ref_high: float | None = None
    flag: str | None = None
    notes: str | None = None


class InterventionCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=140)
    rule_text: str = ""
    hypothesis: str = ""
    status: str = "testing"
    target_metric: str = "sleep_hours"
    target_direction: str = "higher"
    auto_detect_rule: str = ""
    outcome_lag_days: int | None = Field(default=None, ge=0, le=3)
    start_date: str = ""
    planned_end_date: str = ""
    duration_days: int = Field(default=14, ge=3, le=180)
    baseline_days: int = Field(default=14, ge=5, le=60)
    proven_effect_summary: str = ""
    outcome_notes: str = ""
    regimen_id: str | None = None
    target_biomarker: str = ""


class InterventionUpdateRequest(BaseModel):
    title: str | None = None
    rule_text: str | None = None
    hypothesis: str | None = None
    status: str | None = None
    target_metric: str | None = None
    target_direction: str | None = None
    outcome_lag_days: int | None = Field(default=None, ge=0, le=3)
    start_date: str | None = None
    planned_end_date: str | None = None
    duration_days: int | None = Field(default=None, ge=3, le=180)
    baseline_days: int | None = Field(default=None, ge=5, le=60)
    proven_effect_summary: str | None = None
    outcome_notes: str | None = None
    regimen_id: str | None = None
    target_biomarker: str | None = None


class InterventionGraduateRequest(BaseModel):
    proven_effect_summary: str = ""
    outcome_notes: str = ""


class OfflineQueueItem(BaseModel):
    client_id: str = Field(default="", max_length=200)
    text: str = ""
    local_date: str = ""
    occurred_at: str = ""
    image_data_url: str = ""
    image_name: str = ""
    keep_lab_file: bool = False
    allow_raw_image: bool = False


class BatchSyncRequest(BaseModel):
    items: list[OfflineQueueItem] = Field(default_factory=list, max_length=25)


class ThreadCreateRequest(BaseModel):
    title: str = "Health Advisor"


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=8000)
    model: str = "auto"
    active_tab: str = ""


class DailyCheckinRequest(BaseModel):
    force_new: bool = False
    model: str = "auto"


class PushSubscribeRequest(BaseModel):
    endpoint: str = Field(..., min_length=10, max_length=2048)
    p256dh: str = Field(..., min_length=10, max_length=256)
    auth: str = Field(..., min_length=8, max_length=128)
    device_label: str = Field(default="", max_length=80)


class PushPreferencesRequest(BaseModel):
    enabled: bool | None = None
    evening_enabled: bool | None = None
    evening_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):([0-5]\d)$")
    morning_enabled: bool | None = None
    morning_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):([0-5]\d)$")
    skip_if_done: bool | None = None


class PushUnsubscribeRequest(BaseModel):
    endpoint: str = ""
    sub_id: str = ""


class PushTestRequest(BaseModel):
    sub_id: str = ""


class ApplyProposalRequest(BaseModel):
    proposal_id: str = ""
    id: str = ""
    title: str = ""
    action: str = ""
    summary: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


class BatchApplyProposalsRequest(BaseModel):
    proposal_ids: list[str] = Field(default_factory=list)
    proposals: list[dict[str, Any]] = Field(default_factory=list)


class DismissProposalsRequest(BaseModel):
    proposal_id: str = ""
    proposal_ids: list[str] = Field(default_factory=list)
    reason: str = ""
