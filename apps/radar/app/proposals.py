"""Canonical Proposal Envelope v1 registry, post-stream Google Places enrichment & 10s Undo for Radar."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field
from toolbox_core.proposals import ProposalApplyResult, ProposalError, ProposalRegistry

from app.db import (
    EVENT_STATUSES,
    PLACE_STATUSES,
    RadarDB,
    clean_rating,
    today_iso_utc,
)
from app.places_verify import verify_place_candidates_parallel

PROPOSAL_FENCE_TAG = "radar-proposal"


@dataclass
class RadarProposalContext:
    user_email: str
    db: RadarDB
    google_places_api_key: str = ""


class SavePlacePayload(BaseModel):
    name: str = Field(min_length=1, max_length=180, description="Place name")
    category: str = Field(default="Restaurant", description="Place category")
    tags: list[str] | str = Field(default_factory=list, description="Cuisine, vibe, or occasion tags")
    city: str = Field(default="", description="City name")
    area: str = Field(default="", description="Optional borough or district (e.g. Brooklyn)")
    neighborhood: str = Field(default="", description="Neighborhood (e.g. Crown Heights)")
    address: str = Field(default="", description="Street address if known")
    lat: float | None = Field(default=None, description="Latitude if known")
    lng: float | None = Field(default=None, description="Longitude if known")
    google_place_id: str = Field(default="", description="Google Place ID if known")
    google_maps_url: str = Field(default="", description="Google Maps URL if known")
    website_url: str = Field(default="", description="Website URL if known")
    price_level: str = Field(default="", description="$, $$, $$$, or $$$$")
    business_status: str = Field(default="unknown", description="open, temporarily_closed, permanently_closed, or unknown")
    status: str = Field(default="want", description="want, visited, or passed")
    rating: str = Field(default="", description="Optional Picks rating: Great, Good, Meh, or Bad")
    recommended_by: str = Field(default="", description="Who or what recommended this place")
    notes: str = Field(default="", description="Short notes or tips (what to order, vibe, etc.)")


class LogPlaceVisitPayload(BaseModel):
    place_id: str = Field(default="", description="Existing place ID if known")
    name: str = Field(min_length=1, max_length=180, description="Place name")
    city: str = Field(default="", description="City name if creating or disambiguating")
    area: str = Field(default="", description="Optional borough or district")
    neighborhood: str = Field(default="", description="Neighborhood")
    category: str = Field(default="Restaurant", description="Place category if creating")
    rating: str = Field(default="", description="Optional Picks rating: Great, Good, Meh, or Bad")
    visited_on: str = Field(default="", description="YYYY-MM-DD visit date (defaults to today)")
    visit_notes: str = Field(default="", description="Notes for this visit")


class SaveEventPayload(BaseModel):
    title: str = Field(min_length=1, max_length=200, description="Event title")
    category: str = Field(default="Exhibit & Art", description="Event category")
    tags: list[str] | str = Field(default_factory=list, description="Topic or vibe tags")
    place_id: str = Field(default="", description="Existing saved place ID for the venue if known")
    venue_name: str = Field(default="", description="Venue name")
    city: str = Field(default="", description="City name")
    area: str = Field(default="", description="Optional borough or district")
    neighborhood: str = Field(default="", description="Neighborhood")
    address: str = Field(default="", description="Street address if known")
    lat: float | None = Field(default=None, description="Latitude if known")
    lng: float | None = Field(default=None, description="Longitude if known")
    start_date: str = Field(default="", description="YYYY-MM-DD start date")
    end_date: str = Field(default="", description="YYYY-MM-DD end date for multi-day runs")
    start_time: str = Field(default="", description="HH:MM 24h start time if known")
    end_time: str = Field(default="", description="HH:MM 24h end time if known")
    recurrence_note: str = Field(default="", description="Lightweight recurrence note e.g. Sundays Apr-Oct")
    ticket_deadline: str = Field(default="", description="YYYY-MM-DD RSVP or ticket deadline")
    ticket_url: str = Field(default="", description="Tickets URL if known")
    info_url: str = Field(default="", description="Event info URL if known")
    cost_note: str = Field(default="", description="Free, $25, Members free, etc.")
    status: str = Field(default="want", description="want, ticketed, attended, missed, or passed")
    rating: str = Field(default="", description="Optional Picks rating: Great, Good, Meh, or Bad")
    recommended_by: str = Field(default="", description="Who or what recommended this event")
    notes: str = Field(default="", description="Notes")
    also_save_venue: bool = Field(default=False, description="Also save the venue as a Place")


class UpdateEventStatusPayload(BaseModel):
    event_id: str = Field(default="", description="Existing event ID if known")
    title: str = Field(default="", description="Event title if event_id is omitted")
    status: str = Field(default="attended", description="want, ticketed, attended, missed, or passed")
    rating: str = Field(default="", description="Optional Picks rating: Great, Good, Meh, or Bad")
    notes: str = Field(default="", description="Optional updated notes")


class RunDiscoverPayload(BaseModel):
    kind: str = Field(default="place", description="'place' or 'event'")
    query: str = Field(default="", description="Discovery prompt or vibe")
    city: str = Field(default="", description="Optional city")
    area: str = Field(default="", description="Optional borough or district")
    neighborhood: str = Field(default="", description="Optional neighborhood")
    category: str = Field(default="", description="Optional category")
    live_web: bool = Field(default=False, description="For events, trigger live web-grounded discovery")


def _apply_save_place(payload: SavePlacePayload, ctx: RadarProposalContext) -> ProposalApplyResult:
    status = str(payload.status or "want").strip().lower()
    if status not in PLACE_STATUSES:
        status = "want"

    existing = ctx.db.find_matching_place(
        ctx.user_email,
        name=payload.name,
        city=payload.city,
        area=payload.area,
        neighborhood=payload.neighborhood,
        google_place_id=payload.google_place_id,
    )
    try:
        place, created = ctx.db.upsert_place(
            ctx.user_email,
            name=payload.name,
            category=payload.category,
            tags=payload.tags,
            city=payload.city,
            area=payload.area,
            neighborhood=payload.neighborhood,
            address=payload.address,
            lat=payload.lat,
            lng=payload.lng,
            google_place_id=payload.google_place_id,
            google_maps_url=payload.google_maps_url,
            website_url=payload.website_url,
            price_level=payload.price_level,
            business_status=payload.business_status,
            status=status,
            rating=payload.rating,
            recommended_by=payload.recommended_by,
            source="advisor",
            notes=payload.notes,
        )
    except ValueError as exc:
        raise ProposalError(str(exc), status_code=400) from exc

    undo_payload = (
        {"mode": "delete_place", "place_id": place["id"], "name": place["name"]}
        if (created or existing is None)
        else {"mode": "restore_place", "place_id": existing["id"], "previous": existing}
    )
    dest = "Want to Go" if status == "want" else ("Visited" if status == "visited" else "Passed")
    return ProposalApplyResult(
        summary=f'Saved "{place["name"]}" to Places ({dest}).',
        undo_payload=undo_payload,
        data={"action": "save_place", "place": place, "created": created},
        refresh_hints=["now", "places", "facets", "taste"],
    )


def _apply_log_place_visit(payload: LogPlaceVisitPayload, ctx: RadarProposalContext) -> ProposalApplyResult:
    existing = None
    if payload.place_id:
        existing = ctx.db.get_place(ctx.user_email, payload.place_id, include_visits=True)
    if existing is None:
        existing = ctx.db.find_matching_place(
            ctx.user_email,
            name=payload.name,
            city=payload.city,
            area=payload.area,
            neighborhood=payload.neighborhood,
        )

    visit_date = payload.visited_on or today_iso_utc()
    rating = clean_rating(payload.rating)

    if existing is None:
        place, _ = ctx.db.upsert_place(
            ctx.user_email,
            name=payload.name,
            category=payload.category,
            city=payload.city,
            area=payload.area,
            neighborhood=payload.neighborhood,
            status="visited",
            rating=rating,
            source="advisor",
            log_visit_date=visit_date,
            log_visit_note=payload.visit_notes,
        )
        undo_payload: dict[str, Any] = {
            "mode": "delete_place",
            "place_id": place["id"],
            "name": place["name"],
        }
    else:
        res = ctx.db.add_place_visit(
            ctx.user_email,
            existing["id"],
            visited_on=visit_date,
            notes=payload.visit_notes,
            rating=rating or None,
        )
        assert res is not None
        place, visit_obj = res
        undo_payload = {
            "mode": "undo_visit",
            "place_id": existing["id"],
            "visit_id": visit_obj["id"],
            "previous": existing,
        }

    rate_txt = f" ({place['rating']})" if place["rating"] else ""
    return ProposalApplyResult(
        summary=f'Logged visit to "{place["name"]}"{rate_txt}.',
        undo_payload=undo_payload,
        data={"action": "log_place_visit", "place": place},
        refresh_hints=["now", "places", "facets", "taste"],
    )


def _apply_save_event(payload: SaveEventPayload, ctx: RadarProposalContext) -> ProposalApplyResult:
    status = str(payload.status or "want").strip().lower()
    if status not in EVENT_STATUSES:
        status = "want"

    created_venue_id = ""
    linked_place_id = payload.place_id or ""
    if payload.also_save_venue and payload.venue_name and not linked_place_id:
        existing_v = ctx.db.find_matching_place(
            ctx.user_email,
            name=payload.venue_name,
            city=payload.city,
            area=payload.area,
            neighborhood=payload.neighborhood,
        )
        if existing_v is not None:
            linked_place_id = existing_v["id"]
        else:
            saved_v, v_created = ctx.db.upsert_place(
                ctx.user_email,
                name=payload.venue_name,
                category="Venue & Theater",
                city=payload.city,
                area=payload.area,
                neighborhood=payload.neighborhood,
                address=payload.address,
                lat=payload.lat,
                lng=payload.lng,
                status="want",
                source="advisor",
            )
            linked_place_id = saved_v["id"]
            if v_created:
                created_venue_id = saved_v["id"]

    existing = ctx.db.find_matching_event(
        ctx.user_email,
        title=payload.title,
        start_date=payload.start_date,
        venue_name=payload.venue_name,
    )
    try:
        event, created = ctx.db.upsert_event(
            ctx.user_email,
            title=payload.title,
            category=payload.category,
            tags=payload.tags,
            place_id=linked_place_id or None,
            venue_name=payload.venue_name,
            city=payload.city,
            area=payload.area,
            neighborhood=payload.neighborhood,
            address=payload.address,
            lat=payload.lat,
            lng=payload.lng,
            start_date=payload.start_date,
            end_date=payload.end_date,
            start_time=payload.start_time,
            end_time=payload.end_time,
            recurrence_note=payload.recurrence_note,
            ticket_deadline=payload.ticket_deadline,
            ticket_url=payload.ticket_url,
            info_url=payload.info_url,
            cost_note=payload.cost_note,
            status=status,
            rating=payload.rating,
            recommended_by=payload.recommended_by,
            source="advisor",
            notes=payload.notes,
        )
    except ValueError as exc:
        raise ProposalError(str(exc), status_code=400) from exc

    if created or existing is None:
        undo_payload: dict[str, Any] = {
            "mode": "delete_event",
            "event_id": event["id"],
            "title": event["title"],
            "created_venue_id": created_venue_id,
        }
    else:
        undo_payload = {
            "mode": "restore_event",
            "event_id": existing["id"],
            "previous": existing,
            "created_venue_id": created_venue_id,
        }
    return ProposalApplyResult(
        summary=f'Saved event "{event["title"]}" ({status}).',
        undo_payload=undo_payload,
        data={"action": "save_event", "event": event, "created": created},
        refresh_hints=["now", "events", "places", "facets", "taste"],
    )


def _apply_update_event_status(payload: UpdateEventStatusPayload, ctx: RadarProposalContext) -> ProposalApplyResult:
    existing = None
    if payload.event_id:
        existing = ctx.db.get_event(ctx.user_email, payload.event_id)
    if existing is None and payload.title:
        existing = ctx.db.find_matching_event(ctx.user_email, title=payload.title)
    if existing is None:
        raise ProposalError("Could not find that saved event to update.", status_code=404)

    status = str(payload.status or existing["status"]).strip().lower()
    if status not in EVENT_STATUSES:
        raise ProposalError(f"Invalid event status: {status!r}", status_code=400)

    patch: dict[str, Any] = {"status": status}
    if payload.rating:
        patch["rating"] = payload.rating
    if payload.notes:
        patch["notes"] = payload.notes
    if status in {"attended", "missed", "passed"}:
        patch["wrapup_dismissed"] = True

    updated = ctx.db.update_event(ctx.user_email, existing["id"], patch)
    assert updated is not None
    rate_txt = f" ({updated['rating']})" if updated["rating"] else ""
    return ProposalApplyResult(
        summary=f'Updated "{updated["title"]}" to {status}{rate_txt}.',
        undo_payload={"mode": "restore_event", "event_id": existing["id"], "previous": existing},
        data={"action": "update_event_status", "event": updated},
        refresh_hints=["now", "events", "taste"],
    )


def _apply_run_discover(payload: RunDiscoverPayload, _ctx: RadarProposalContext | None = None) -> ProposalApplyResult:
    kind = "event" if str(payload.kind or "place").strip().lower() == "event" else "place"
    clean = {
        "kind": kind,
        "query": str(payload.query or "").strip(),
        "city": str(payload.city or "").strip(),
        "area": str(payload.area or "").strip(),
        "neighborhood": str(payload.neighborhood or "").strip(),
        "category": str(payload.category or "").strip(),
        "live_web": bool(payload.live_web),
    }
    label = clean["query"] or clean["neighborhood"] or clean["area"] or clean["category"] or f"{kind} discovery"
    return ProposalApplyResult(
        summary=f"Run Discover ({kind}s): {label}",
        undo_payload=None,
        data={"action": "run_discover", "payload": clean},
        refresh_hints=["discover"],
    )


def _undo_radar_mutation(undo_payload: dict[str, Any], ctx: RadarProposalContext) -> ProposalApplyResult:
    mode = str(undo_payload.get("mode") or "").strip().lower()

    if mode == "delete_place":
        pid = str(undo_payload.get("place_id") or "").strip()
        deleted = ctx.db.delete_place(ctx.user_email, pid) if pid else False
        name = str(undo_payload.get("name") or "place")
        return ProposalApplyResult(
            summary=f'Removed "{name}" from Places.' if deleted else f'"{name}" was already removed.',
            data={"deleted": deleted, "place_id": pid},
            refresh_hints=["now", "places", "facets", "taste"],
        )

    if mode == "restore_place":
        pid = str(undo_payload.get("place_id") or "").strip()
        prev = undo_payload.get("previous")
        if not pid or not isinstance(prev, dict):
            raise ProposalError("Undo snapshot missing place data.", status_code=400)
        restored = ctx.db.restore_place_snapshot(ctx.user_email, pid, prev)
        if restored is None:
            raise ProposalError("Could not restore place.", status_code=404)
        return ProposalApplyResult(
            summary=f'Restored "{restored["name"]}" to previous state.',
            data={"place": restored},
            refresh_hints=["now", "places", "facets", "taste"],
        )

    if mode == "undo_visit":
        pid = str(undo_payload.get("place_id") or "").strip()
        vid = str(undo_payload.get("visit_id") or "").strip()
        prev = undo_payload.get("previous")
        if pid and vid:
            ctx.db.delete_place_visit(ctx.user_email, pid, vid)
        if pid and isinstance(prev, dict):
            restored = ctx.db.restore_place_snapshot(ctx.user_email, pid, prev)
            if restored is not None:
                return ProposalApplyResult(
                    summary=f'Undid visit log on "{restored["name"]}".',
                    data={"place": restored},
                    refresh_hints=["now", "places", "taste"],
                )
        raise ProposalError("Could not undo visit.", status_code=404)

    if mode == "delete_event":
        eid = str(undo_payload.get("event_id") or "").strip()
        deleted = ctx.db.delete_event(ctx.user_email, eid) if eid else False
        created_vid = str(undo_payload.get("created_venue_id") or "").strip()
        if created_vid:
            ctx.db.delete_place(ctx.user_email, created_vid)
        title = str(undo_payload.get("title") or "event")
        return ProposalApplyResult(
            summary=f'Removed "{title}" from Events.' if deleted else f'"{title}" was already removed.',
            data={"deleted": deleted, "event_id": eid},
            refresh_hints=["now", "events", "places", "facets", "taste"],
        )

    if mode == "restore_event":
        eid = str(undo_payload.get("event_id") or "").strip()
        prev = undo_payload.get("previous")
        created_vid = str(undo_payload.get("created_venue_id") or "").strip()
        if created_vid:
            ctx.db.delete_place(ctx.user_email, created_vid)
        if not eid or not isinstance(prev, dict):
            raise ProposalError("Undo snapshot missing event data.", status_code=400)
        restored = ctx.db.restore_event_snapshot(ctx.user_email, eid, prev)
        if restored is None:
            raise ProposalError("Could not restore event.", status_code=404)
        return ProposalApplyResult(
            summary=f'Restored "{restored["title"]}" to previous state.',
            data={"event": restored},
            refresh_hints=["now", "events", "places", "taste"],
        )

    raise ProposalError(f"Unsupported undo mode: {mode!r}", status_code=400)


def enrich_chat_proposals(
    proposals: list[dict[str, Any]],
    *,
    api_key: str,
    db: RadarDB,
    user_email: str,
) -> list[dict[str, Any]]:
    """Post-stream auto-verification: verify `save_place` proposals against Google Places before user clicks Apply."""
    if not proposals:
        return []

    out = [dict(p) for p in proposals]
    place_indices: list[int] = []
    candidates: list[dict[str, Any]] = []
    prefs = db.get_preferences(user_email)

    for idx, prop in enumerate(out):
        if prop.get("action") == "save_place" and isinstance(prop.get("payload"), dict):
            pl = dict(prop["payload"])
            if not pl.get("city") and prefs.get("home_city"):
                pl["city"] = prefs["home_city"]
            place_indices.append(idx)
            candidates.append(pl)

    if not candidates:
        return out

    verified_list = verify_place_candidates_parallel(candidates, api_key=api_key)
    for idx, enriched in zip(place_indices, verified_list, strict=True):
        prop = out[idx]
        pl = dict(prop["payload"])
        for field_name in (
            "name",
            "address",
            "city",
            "area",
            "neighborhood",
            "lat",
            "lng",
            "google_place_id",
            "google_maps_url",
            "website_url",
            "price_level",
            "business_status",
        ):
            val = enriched.get(field_name)
            if val is not None and val != "" and val != "unknown":
                pl[field_name] = val

        existing = db.find_matching_place(
            user_email,
            name=str(pl.get("name") or ""),
            city=str(pl.get("city") or ""),
            area=str(pl.get("area") or ""),
            neighborhood=str(pl.get("neighborhood") or ""),
            google_place_id=str(pl.get("google_place_id") or ""),
        )
        warning = str(enriched.get("verification_warning") or "").strip()
        prop["payload"] = pl
        prop["verification"] = {
            "verified": bool(enriched.get("verified")),
            "source": str(enriched.get("verification_source") or "unverified"),
            "business_status": str(pl.get("business_status") or "unknown"),
            "warning": warning,
            "already_saved": existing is not None,
            "existing_status": existing["status"] if existing else "",
            "google_maps_url": str(pl.get("google_maps_url") or ""),
        }
        loc_bits = [b for b in (pl.get("neighborhood"), pl.get("area"), pl.get("city")) if b]
        loc_str = ", ".join(loc_bits)
        summary = str(prop.get("summary") or "").strip()
        if loc_str and loc_str.lower() not in summary.lower():
            summary = f"{summary} ({loc_str})".strip() if summary else loc_str
        if warning:
            summary = f"{summary} — Warning: {warning}".strip(" —")
        elif existing is not None:
            summary = f"{summary} (Already in your Places as {existing['status']})".strip()
        prop["summary"] = summary

    return out


def build_proposal_registry(*, undo_window_seconds: float = 10.0) -> ProposalRegistry:
    registry = ProposalRegistry(
        app_key="radar",
        fence_tag=PROPOSAL_FENCE_TAG,
        undo_window_seconds=undo_window_seconds,
    )

    registry.register(
        "save_place",
        schema=SavePlacePayload,
        description="Save a place to the user's Places list (Want to Go, Visited, or Passed).",
        apply_fn=_apply_save_place,
        undo_fn=_undo_radar_mutation,
        risk="low",
        example={
            "name": "Peppa's Jerk Chicken",
            "category": "Restaurant",
            "tags": ["Jamaican", "Casual", "Takeout"],
            "city": "New York",
            "area": "Brooklyn",
            "neighborhood": "Flatbush",
            "price_level": "$",
            "status": "want",
            "notes": "Known for smoky jerk chicken and rice & peas.",
        },
        refresh_hints=("now", "places", "facets", "taste"),
    )

    registry.register(
        "log_place_visit",
        schema=LogPlaceVisitPayload,
        description="Log a visit to a place, mark it Visited, set/update its Picks rating, and record a dated visit note.",
        apply_fn=_apply_log_place_visit,
        undo_fn=_undo_radar_mutation,
        risk="low",
        example={
            "name": "Peppa's Jerk Chicken",
            "city": "New York",
            "area": "Brooklyn",
            "neighborhood": "Flatbush",
            "rating": "Great",
            "visited_on": "2026-05-12",
            "visit_notes": "Amazing jerk chicken; get the oxtail next time.",
        },
        refresh_hints=("now", "places", "facets", "taste"),
    )

    registry.register(
        "save_event",
        schema=SaveEventPayload,
        description="Save an upcoming event, concert, exhibit run, or pop-up to the user's Events timeline.",
        apply_fn=_apply_save_event,
        undo_fn=_undo_radar_mutation,
        risk="low",
        example={
            "title": "Caribbean Modernism Retrospective",
            "category": "Exhibit & Art",
            "tags": ["Art", "Museum"],
            "venue_name": "Brooklyn Museum",
            "city": "New York",
            "area": "Brooklyn",
            "neighborhood": "Prospect Heights",
            "start_date": "2026-04-10",
            "end_date": "2026-06-28",
            "cost_note": "$20 suggested",
            "status": "want",
        },
        refresh_hints=("now", "events", "places", "facets", "taste"),
    )

    registry.register(
        "update_event_status",
        schema=UpdateEventStatusPayload,
        description="Update a saved event's status (ticketed, attended, missed, passed) and/or Picks rating.",
        apply_fn=_apply_update_event_status,
        undo_fn=_undo_radar_mutation,
        risk="low",
        example={
            "event_id": "evt_123456789abc",
            "status": "attended",
            "rating": "Great",
            "notes": "Worth every minute; go early on Sunday.",
        },
        refresh_hints=("now", "events", "taste"),
    )

    registry.register(
        "run_discover",
        schema=RunDiscoverPayload,
        description="Launch a structured Discover search for Places or Events in the main workspace.",
        apply_fn=_apply_run_discover,
        undo_fn=None,
        risk="low",
        example={
            "kind": "place",
            "query": "No-frills Jamaican restaurants in Brooklyn",
            "city": "New York",
            "area": "Brooklyn",
            "category": "Restaurant",
        },
        refresh_hints=("discover",),
    )

    return registry
