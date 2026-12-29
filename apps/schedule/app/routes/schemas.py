"""Pydantic request schemas for Schedule API routes."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ProfilePatchRequest(BaseModel):
    timezone: str | None = None
    buffer_pct: int | None = None
    default_daily_mins: int | None = None
    active_preset_id: str | None = None
    tags: list[str] | None = None
    notes: str | None = None


class PresetCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: str = "custom"
    weekday_mins: dict[str, int] = Field(default_factory=dict)
    anchors: list[dict[str, Any]] = Field(default_factory=list)
    buffer_pct: int = 20
    activate: bool = False


class PresetPatchRequest(BaseModel):
    name: str | None = None
    kind: str | None = None
    weekday_mins: dict[str, int] | None = None
    anchors: list[dict[str, Any]] | None = None
    buffer_pct: int | None = None


class DaySettingPutRequest(BaseModel):
    available_mins: int | None = None
    clear_available_mins: bool = False
    energy: str | None = None
    anchors: list[str] | None = None
    note: str | None = None


class TaskCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    notes: str = ""
    tier: str = "should"
    tag: str = ""
    effort: str = "medium"
    est_minutes: int = 30
    due_date: str = ""
    scheduled_date: str = ""
    time_slot: str = "anytime"
    status: str = "todo"
    parent_id: str | None = None
    client_id: str = ""


class TaskPatchRequest(BaseModel):
    title: str | None = None
    notes: str | None = None
    tier: str | None = None
    tag: str | None = None
    effort: str | None = None
    est_minutes: int | None = None
    due_date: str | None = None
    scheduled_date: str | None = None
    time_slot: str | None = None
    status: str | None = None
    sort_order: int | None = None


class TaskReorderRequest(BaseModel):
    scheduled_date: str = ""
    ordered_ids: list[str] = Field(default_factory=list)
    time_slot: str | None = None


class TaskRolloverRequest(BaseModel):
    action: str = Field(pattern="^(today|tomorrow|date|backlog|drop|done)$")
    task_ids: list[str] = Field(min_length=1)
    target_date: str = ""


class TaskSplitRequest(BaseModel):
    chunks: list[dict[str, Any]] = Field(min_length=1)
    replace_original: bool = True


class PlanSessionCreateRequest(BaseModel):
    horizon_start: str = ""
    horizon_days: int = Field(default=3, ge=1, le=7)
    brain_dump: str = ""
    day_overrides: dict[str, dict[str, Any]] = Field(default_factory=dict)


class PlanSessionPatchRequest(BaseModel):
    horizon_start: str | None = None
    horizon_days: int | None = None
    current_step: int | None = None
    status: str | None = Field(default=None, pattern="^(draft|discarded)$")
    brain_dump: str | None = None
    state: dict[str, Any] | None = None


class PlanParseRequest(BaseModel):
    brain_dump: str = ""
    include_backlog_ids: list[str] = Field(default_factory=list)


class PlanRealityCheckRequest(BaseModel):
    tasks: list[dict[str, Any]] = Field(default_factory=list)
    day_overrides: dict[str, dict[str, Any]] = Field(default_factory=dict)


class PlanDraftRequest(BaseModel):
    tasks: list[dict[str, Any]] = Field(default_factory=list)
    day_overrides: dict[str, dict[str, Any]] = Field(default_factory=dict)


class PlanApplyRequest(BaseModel):
    tasks: list[dict[str, Any]] = Field(default_factory=list)
    day_overrides: dict[str, dict[str, Any]] = Field(default_factory=dict)


class AdvisorThreadCreateRequest(BaseModel):
    title: str = "New planning chat"


class AdvisorMessageRequest(BaseModel):
    message: str = Field(min_length=1, max_length=6000)
    active_tab: str = ""


class BatchApplyProposalsRequest(BaseModel):
    proposal_ids: list[str] = Field(default_factory=list)
    proposals: list[dict[str, Any]] = Field(default_factory=list)


class DismissProposalsRequest(BaseModel):
    proposal_id: str = ""
    proposal_ids: list[str] = Field(default_factory=list)
    reason: str = ""
