from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.db import Database, utc_now
from app.tz import infer_destination_tz, validate_tz


def _leg_tz(leg: dict[str, Any] | None) -> str:
    if not leg:
        return ""
    return validate_tz(leg.get("timezone")) or infer_destination_tz(
        str(leg.get("name") or ""),
        str(leg.get("region") or ""),
        str(leg.get("country") or ""),
    )


def _parse_iso_date(raw: str) -> date | None:
    s = (raw or "").strip()
    if len(s) != 10:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def resolve_trip_days(
    legs: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    schedule_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Expand trip legs & scheduled items into an ordered day-by-day calendar.

    Every day knows its calendar date (if known), day number, base leg/city,
    locked accommodation for that leg, locked flights/transit, and scheduled items.
    """
    stays_by_leg: dict[str, list[dict[str, Any]]] = {}
    flights: list[dict[str, Any]] = []
    for dec in decisions:
        if dec["stage"] == "accommodations":
            stays_by_leg.setdefault(dec.get("leg_id") or "", []).append(dec)
        elif dec["stage"] == "flights":
            flights.append(dec)

    days: list[dict[str, Any]] = []
    seen_dates: set[str] = set()

    # Check if legs have exact calendar dates
    dated_legs = [
        (leg, _parse_iso_date(leg.get("start_date") or ""), _parse_iso_date(leg.get("end_date") or ""))
        for leg in legs
    ]
    has_any_dates = any(sd is not None for _, sd, _ in dated_legs)

    day_counter = 0
    if has_any_dates:
        for leg, sd, ed in dated_legs:
            if sd is None:
                continue
            nights = int(leg.get("nights") or 0)
            if ed is None:
                ed = sd + timedelta(days=max(0, nights))
            if ed < sd:
                ed = sd
            cur = sd
            leg_day_num = 0
            while cur <= ed:
                iso = cur.isoformat()
                if iso not in seen_dates:
                    seen_dates.add(iso)
                    day_counter += 1
                    leg_day_num += 1
                    days.append({
                        "day_index": day_counter,
                        "day_date": iso,
                        "leg_id": leg["id"],
                        "leg_name": leg["name"],
                        "leg_country": leg.get("country", ""),
                        "leg_timezone": _leg_tz(leg),
                        "leg_day_num": leg_day_num,
                        "stays": stays_by_leg.get(leg["id"], []),
                        "transit": [],
                        "items": [],
                    })
                else:
                    # Transition day (leaving previous leg, arriving this leg)
                    for d in days:
                        if d["day_date"] == iso:
                            d["arrival_leg_id"] = leg["id"]
                            d["arrival_leg_name"] = leg["name"]
                            d["arrival_leg_timezone"] = _leg_tz(leg)
                            if not d["stays"]:
                                d["stays"] = stays_by_leg.get(leg["id"], [])
                            else:
                                d["stays"] = stays_by_leg.get(leg["id"], d["stays"])
                cur += timedelta(days=1)
    elif legs:
        # Undated legs with relative nights
        for leg in legs:
            span = max(1, int(leg.get("nights") or 1))
            for idx in range(1, span + 1):
                day_counter += 1
                days.append({
                    "day_index": day_counter,
                    "day_date": "",
                    "leg_id": leg["id"],
                    "leg_name": leg["name"],
                    "leg_country": leg.get("country", ""),
                    "leg_timezone": _leg_tz(leg),
                    "leg_day_num": idx,
                    "stays": stays_by_leg.get(leg["id"], []),
                    "transit": [],
                    "items": [],
                })

    # Attach any extra dates present on schedule items not covered by legs
    days_by_date = {d["day_date"]: d for d in days if d["day_date"]}
    days_by_index = {d["day_index"]: d for d in days}

    for item in schedule_items:
        dd = (item.get("day_date") or "").strip()
        di = item.get("day_index")
        target: dict[str, Any] | None
        if dd:
            target = days_by_date.get(dd)
            if target is None:
                day_counter += 1
                target = {
                    "day_index": day_counter,
                    "day_date": dd,
                    "leg_id": item.get("leg_id") or "",
                    "leg_name": "",
                    "leg_country": "",
                    "leg_day_num": 1,
                    "stays": stays_by_leg.get(item.get("leg_id") or "", []),
                    "transit": [],
                    "items": [],
                }
                days.append(target)
                days_by_date[dd] = target
            target["items"].append(item)
        elif di is not None:
            target = days_by_index.get(int(di))
            if target is None:
                target = {
                    "day_index": int(di),
                    "day_date": "",
                    "leg_id": item.get("leg_id") or "",
                    "leg_name": "",
                    "leg_country": "",
                    "leg_day_num": 1,
                    "stays": stays_by_leg.get(item.get("leg_id") or "", []),
                    "transit": [],
                    "items": [],
                }
                days.append(target)
                days_by_index[int(di)] = target
            target["items"].append(item)

    # Sort days chronologically if dated, else by day_index
    if any(d["day_date"] for d in days):
        days.sort(key=lambda d: (d["day_date"] or "9999-99-99", d["day_index"]))
        for idx, d in enumerate(days, start=1):
            d["day_index"] = idx
    else:
        days.sort(key=lambda d: d["day_index"])

    # Attach locked transit/flights matching day_date or leg transitions
    for fl in flights:
        details = fl.get("details") or {}
        fl_date = str(details.get("date") or details.get("depart_date") or "").strip()
        attached = False
        if fl_date and fl_date in days_by_date:
            days_by_date[fl_date]["transit"].append(fl)
            attached = True
        elif not attached and days:
            dir_hint = (str(details.get("direction_or_leg") or fl.get("title") or "")).lower()
            if "return" in dir_hint or "home" in dir_hint:
                days[-1]["transit"].append(fl)
            elif "outbound" in dir_hint or "depart" in dir_hint:
                days[0]["transit"].append(fl)
            elif fl.get("leg_id"):
                for d in days:
                    if d.get("leg_id") == fl["leg_id"] or d.get("arrival_leg_id") == fl["leg_id"]:
                        d["transit"].append(fl)
                        break

    return days


def compute_cost_rollup(
    decisions: list[dict[str, Any]],
    schedule_items: list[dict[str, Any]],
) -> dict[str, dict[str, float]]:
    """Aggregate estimated costs by currency and category."""
    totals: dict[str, dict[str, float]] = {}

    def _add(currency: str, bucket: str, amount: float | None) -> None:
        if amount is None or amount <= 0:
            return
        cur = (currency or "USD").strip().upper() or "USD"
        entry = totals.setdefault(cur, {"flights": 0.0, "accommodations": 0.0, "activities": 0.0, "total": 0.0})
        entry[bucket] = round(entry[bucket] + float(amount), 2)
        entry["total"] = round(entry["total"] + float(amount), 2)

    for dec in decisions:
        bucket = "flights" if dec["stage"] == "flights" else ("accommodations" if dec["stage"] == "accommodations" else "activities")
        _add(dec.get("currency") or "USD", bucket, dec.get("estimated_cost"))

    for item in schedule_items:
        # Count scheduled items (exclude unscheduled ideas pool unless booked)
        if item.get("day_date") or item.get("day_index") is not None or item.get("booking_status") == "booked":
            _add(item.get("currency") or "USD", "activities", item.get("estimated_cost"))

    return totals


def build_offline_plan_payload(db: Database, trip_id: str) -> dict[str, Any] | None:
    trip = db.get_trip(trip_id)
    if not trip:
        return None
    legs = db.list_legs(trip_id)
    decisions = db.list_decisions(trip_id)
    schedule_items = db.list_schedule_items(trip_id)
    artifacts = db.list_artifacts(trip_id)
    uploads = db.list_uploads(trip_id)

    days = resolve_trip_days(legs, decisions, schedule_items)
    ideas_pool = [it for it in schedule_items if not it.get("day_date") and it.get("day_index") is None]
    checklists = [
        {"id": a["id"], "title": a["title"], "summary": a["summary"], "groups": (a.get("data") or {}).get("groups", [])}
        for a in artifacts
        if a["template_type"] == "prep_checklist"
    ]

    # Collect uploads explicitly flagged offline OR referenced by a decision/schedule item
    referenced_files: set[str] = set()
    for dec in decisions:
        if dec.get("attachment_filename"):
            referenced_files.add(dec["attachment_filename"])
    for it in schedule_items:
        if it.get("attachment_filename"):
            referenced_files.add(it["attachment_filename"])

    offline_uploads = [
        {
            "id": u["id"],
            "filename": u["filename"],
            "original_name": u["original_name"],
            "mime_type": u["mime_type"],
            "size_bytes": u["size_bytes"],
            "url": f"/api/trips/{trip_id}/uploads/{u['filename']}",
        }
        for u in uploads
        if u.get("offline_include") or u["filename"] in referenced_files
    ]

    return {
        "generated_at": utc_now(),
        "trip": {
            "id": trip["id"],
            "title": trip["title"],
            "description": trip["description"],
            "home_origin": trip["home_origin"],
            "budget_notes": trip["budget_notes"],
            "current_stage": trip["current_stage"],
            "updated_at": trip["updated_at"],
            "members": trip.get("members", []),
        },
        "legs": legs,
        "decisions": {
            "destinations": [d for d in decisions if d["stage"] == "destinations"],
            "flights": [d for d in decisions if d["stage"] == "flights"],
            "accommodations": [d for d in decisions if d["stage"] == "accommodations"],
        },
        "days": days,
        "ideas_pool": ideas_pool,
        "checklists": checklists,
        "cost_rollup": compute_cost_rollup(decisions, schedule_items),
        "offline_uploads": offline_uploads,
    }


def build_user_export_payload(db: Database, user: dict[str, Any]) -> dict[str, Any]:
    """Build a full JSON export of all trips accessible to ``user`` (enforcing per-trip ACL)."""
    accessible_trips = db.list_trips_for_user(email=user["email"], role=user["role"])
    exported_trips: list[dict[str, Any]] = []
    for trip in accessible_trips:
        tid = trip["id"]
        legs = db.list_legs(tid)
        artifacts = db.list_artifacts(tid)
        decisions = db.list_decisions(tid)
        schedule_items = db.list_schedule_items(tid)

        options: list[dict[str, Any]] = []
        for art in artifacts:
            art_data = art.get("data") or {}
            for opt in art_data.get("options") or []:
                if not isinstance(opt, dict):
                    continue
                options.append({
                    "artifact_id": art["id"],
                    "artifact_slug": art["slug"],
                    "artifact_title": art["title"],
                    "stage": art["stage"],
                    "template_type": art["template_type"],
                    **opt,
                })

        exported_trips.append({
            "trip": trip,
            "legs": legs,
            "options": options,
            "artifacts": artifacts,
            "decisions": decisions,
            "schedule_items": schedule_items,
            "cost_rollup": compute_cost_rollup(decisions, schedule_items),
        })

    return {
        "app": "travel",
        "exported_at": utc_now(),
        "user": {
            "email": user["email"],
            "name": user["name"],
            "role": user["role"],
        },
        "trips": exported_trips,
    }
