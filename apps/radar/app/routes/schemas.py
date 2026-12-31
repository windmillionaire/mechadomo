"""Pydantic request schemas for Radar API endpoints."""

from __future__ import annotations

from pydantic import BaseModel, Field


class PlaceCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=180)
    category: str = "Restaurant"
    tags: list[str] | str = Field(default_factory=list)
    city: str = ""
    area: str = ""
    neighborhood: str = ""
    address: str = ""
    lat: float | None = None
    lng: float | None = None
    google_place_id: str = ""
    google_maps_url: str = ""
    website_url: str = ""
    price_level: str = ""
    business_status: str = "unknown"
    status: str = "want"
    rating: str = ""
    pass_reason: str = ""
    last_visited_at: str = ""
    recommended_by: str = ""
    source: str = "manual"
    description: str = ""
    notes: str = ""
    verify: bool = False
    log_visit_date: str = ""
    log_visit_note: str = ""


class PlaceUpdateRequest(BaseModel):
    name: str | None = None
    category: str | None = None
    tags: list[str] | str | None = None
    city: str | None = None
    area: str | None = None
    neighborhood: str | None = None
    address: str | None = None
    lat: float | None = None
    lng: float | None = None
    google_place_id: str | None = None
    google_maps_url: str | None = None
    website_url: str | None = None
    price_level: str | None = None
    business_status: str | None = None
    status: str | None = None
    rating: str | None = None
    pass_reason: str | None = None
    visit_count: int | None = None
    last_visited_at: str | None = None
    recommended_by: str | None = None
    description: str | None = None
    notes: str | None = None


class PlaceVisitCreateRequest(BaseModel):
    visited_on: str = ""
    notes: str = ""
    rating: str | None = None


class EventCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    category: str = "Exhibit & Art"
    tags: list[str] | str = Field(default_factory=list)
    place_id: str = ""
    venue_name: str = ""
    city: str = ""
    area: str = ""
    neighborhood: str = ""
    address: str = ""
    lat: float | None = None
    lng: float | None = None
    start_date: str = ""
    end_date: str = ""
    start_time: str = ""
    end_time: str = ""
    recurrence_note: str = ""
    ticket_deadline: str = ""
    ticket_url: str = ""
    info_url: str = ""
    cost_note: str = ""
    status: str = "want"
    rating: str = ""
    recommended_by: str = ""
    source: str = "manual"
    description: str = ""
    notes: str = ""
    also_save_venue: bool = False


class EventUpdateRequest(BaseModel):
    title: str | None = None
    category: str | None = None
    tags: list[str] | str | None = None
    place_id: str | None = None
    venue_name: str | None = None
    city: str | None = None
    area: str | None = None
    neighborhood: str | None = None
    address: str | None = None
    lat: float | None = None
    lng: float | None = None
    start_date: str | None = None
    end_date: str | None = None
    start_time: str | None = None
    end_time: str | None = None
    recurrence_note: str | None = None
    ticket_deadline: str | None = None
    ticket_url: str | None = None
    info_url: str | None = None
    cost_note: str | None = None
    status: str | None = None
    rating: str | None = None
    wrapup_dismissed: bool | None = None
    recommended_by: str | None = None
    description: str | None = None
    notes: str | None = None


class PreferencesUpdateRequest(BaseModel):
    home_city: str | None = None
    home_area: str | None = None
    favorite_areas: list[str] | str | None = None
    taste_notes: str | None = None


class DiscoverRequest(BaseModel):
    kind: str = "place"
    query: str = ""
    location: str = ""
    city: str = ""
    area: str = ""
    neighborhood: str = ""
    category: str = ""
    window: str = "active"
    month: str = ""
    surprise: bool = False
    include_saved: bool = False
    live_web: bool = True
    exclude_names: list[str] = Field(default_factory=list)
    today: str = ""
