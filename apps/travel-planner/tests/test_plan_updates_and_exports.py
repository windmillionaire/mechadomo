"""Plan updates, offline /plan PWA, checklists, destination timezones, and .ics export tests."""

from __future__ import annotations

import base64
import re
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app.db import Database
from app.main import create_travel_app


def test_plan_updates_admin_auto_apply_and_member_approval(
    make_settings, sign_in_client, fake_runner, csrf_headers
) -> None:
    cfg = make_settings()
    app = create_travel_app(cfg, runner=fake_runner)

    admin = sign_in_client(app, cfg, "admin@example.com", "Alex", "admin")
    alice = sign_in_client(app, cfg, "alice@example.com", "Alice", "member")

    trip = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={"title": "Lisbon Autumn 2027", "member_emails": ["alice@example.com"]},
    ).json()["trip"]
    tid = trip["id"]

    # Upload a flight confirmation image so attachment resolution is exercised
    tiny_png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    up = admin.post(
        f"/api/trips/{tid}/uploads",
        headers=csrf_headers,
        files=[("files", ("flight_receipt.png", tiny_png, "image/png"))],
    )
    assert up.status_code == 200
    uploaded_name = up.json()["uploads"][0]["filename"]

    # 1. Admin turn writes plan_updates.json -> auto-applies immediately with zero boards needed
    fake_runner.next_plan_update = {
        "summary": "Lisbon Oct 10–14: TAP flights + Bairro Alto hotel",
        "current_stage": "schedule",
        "legs": [
            {
                "name": "Lisbon",
                "region": "Bairro Alto",
                "country": "Portugal",
                "start_date": "2027-10-10",
                "end_date": "2027-10-14",
                "lat": 38.7117,
                "lng": -9.1456,
                "notes": "Walkable center",
            }
        ],
        "decisions": [
            {"stage": "destinations", "title": "Lisbon (Oct 10–14, 2027)", "summary": "4 nights in Bairro Alto"},
            {
                "stage": "flights",
                "title": "TP 236 EWR → LIS",
                "summary": "Nonstop 19:25 → 07:35",
                "booking_status": "booked",
                "confirmation_code": "CONF123",
                "attachment_filename": f"uploads/{uploaded_name}",
            },
            {
                "stage": "flights",
                "title": "TP 235 LIS → EWR",
                "summary": "Nonstop 11:30 → 14:40",
                "booking_status": "booked",
                "confirmation_code": "CONF123",
            },
            {
                "stage": "accommodations",
                "title": "Bairro Alto Boutique Hotel",
                "summary": "Central Lisbon stay",
                "booking_status": "booked",
            },
        ],
        "schedule_items": [
            {
                "title": "Dinner at Taberna da Rua das Flores",
                "day_date": "2027-10-11",
                "time_slot": "dinner",
                "start_time": "19:30",
                "category": "food",
                "booking_status": "booked",
            }
        ],
    }
    resp = admin.post(
        f"/api/trips/{tid}/turns",
        headers=csrf_headers,
        json={"prompt": "Set up our booked Lisbon flights and hotel", "attachments": [uploaded_name]},
    )
    assert resp.status_code == 200
    assert not (cfg.trips_dir / tid / "plan_updates.json").exists()

    detail = admin.get(f"/api/trips/{tid}").json()
    assert detail["trip"]["current_stage"] == "schedule"
    assert detail["artifacts"] == []
    assert len(detail["legs"]) == 1
    assert detail["legs"][0]["nights"] == 4
    assert len(detail["decisions"]) == 4
    flight_dec = next(d for d in detail["decisions"] if d["title"] == "TP 236 EWR → LIS")
    assert flight_dec["booking_status"] == "booked"
    assert flight_dec["confirmation_code"] == "CONF123"
    assert flight_dec["attachment_filename"] == uploaded_name
    stay_dec = next(d for d in detail["decisions"] if d["stage"] == "accommodations")
    assert stay_dec["leg_id"] == detail["legs"][0]["id"]
    assert len(detail["schedule_items"]) == 1
    assert detail["schedule_items"][0]["leg_id"] == detail["legs"][0]["id"]
    assert detail["pending_plan_updates"] == []

    # Re-running the same flight update updates in place rather than duplicating
    fake_runner.next_plan_update = {
        "decisions": [
            {
                "stage": "flights",
                "title": "TP 236 EWR → LIS",
                "summary": "Updated seat 12A",
                "booking_status": "booked",
                "confirmation_code": "CONF123",
            }
        ]
    }
    assert admin.post(f"/api/trips/{tid}/turns", headers=csrf_headers, json={"prompt": "Update seat"}).status_code == 200
    detail2 = admin.get(f"/api/trips/{tid}").json()
    assert len(detail2["decisions"]) == 4
    assert next(d for d in detail2["decisions"] if d["title"] == "TP 236 EWR → LIS")["summary"] == "Updated seat 12A"

    # 2. Member turn writes plan_updates.json -> queued for admin approval, not auto-applied
    fake_runner.next_plan_update = {
        "summary": "Alice's booked flight + Fado show",
        "decisions": [
            {
                "stage": "flights",
                "title": "DL 412 BOS → LIS",
                "summary": "Alice outbound",
                "booking_status": "booked",
                "confirmation_code": "DL777",
            }
        ],
        "schedule_items": [
            {
                "title": "Evening Fado Show",
                "day_date": "2027-10-12",
                "time_slot": "evening",
                "start_time": "20:00",
                "category": "experience",
                "booking_status": "booked",
            }
        ],
    }
    m_resp = alice.post(f"/api/trips/{tid}/turns", headers=csrf_headers, json={"prompt": "Add my Delta flight"})
    assert m_resp.status_code == 200
    assert not (cfg.trips_dir / tid / "plan_updates.json").exists()

    detail3 = alice.get(f"/api/trips/{tid}").json()
    assert len(detail3["decisions"]) == 4  # Not applied yet
    assert len(detail3["pending_plan_updates"]) == 1
    pending_id = detail3["pending_plan_updates"][0]["id"]

    # Member cannot self-approve or dismiss
    assert alice.post(f"/api/trips/{tid}/pending-updates/{pending_id}/approve", headers=csrf_headers).status_code == 403
    assert alice.post(f"/api/trips/{tid}/pending-updates/{pending_id}/dismiss", headers=csrf_headers).status_code == 403

    # Admin approves -> applied to decisions & schedule and cleared from pending queue
    appr = admin.post(f"/api/trips/{tid}/pending-updates/{pending_id}/approve", headers=csrf_headers)
    assert appr.status_code == 200
    appr_data = appr.json()
    assert appr_data["pending_plan_updates"] == []
    assert any(d["title"] == "DL 412 BOS → LIS" for d in appr_data["decisions"])
    assert any(it["title"] == "Evening Fado Show" for it in appr_data["schedule_items"])

    # Admin can also dismiss a member proposal without applying it
    fake_runner.next_plan_update = {
        "decisions": [{"stage": "flights", "title": "Wrong Flight", "booking_status": "booked"}]
    }
    assert alice.post(f"/api/trips/{tid}/turns", headers=csrf_headers, json={"prompt": "Wrong one"}).status_code == 200
    pid2 = admin.get(f"/api/trips/{tid}").json()["pending_plan_updates"][0]["id"]
    dism = admin.post(f"/api/trips/{tid}/pending-updates/{pid2}/dismiss", headers=csrf_headers)
    assert dism.status_code == 200
    assert dism.json()["pending_plan_updates"] == []
    final_detail = admin.get(f"/api/trips/{tid}").json()
    assert not any(d["title"] == "Wrong Flight" for d in final_detail["decisions"])


def test_plan_updates_keep_same_title_on_distinct_days_and_replay(tmp_path: Path) -> None:
    from app.templates import apply_plan_updates_to_db, normalize_plan_updates_payload

    db = Database(tmp_path / "travel.db")
    owner = "owner@example.com"
    trip_id = db.create_trip(title="Breakfast tour", created_by_email=owner)["id"]

    def apply(items: list[dict]) -> list[dict]:
        payload = normalize_plan_updates_payload({"schedule_items": items})
        assert payload
        apply_plan_updates_to_db(db, trip_id, payload, actor_email=owner, actor_name="Owner")
        return db.list_schedule_items(trip_id)

    items = [
        {"title": "Breakfast", "booking_status": "idea"},
        {"title": "Breakfast", "day_index": 1, "confirmation_code": "A"},
        {"title": "Breakfast", "day_index": 2, "confirmation_code": "B"},
        {"title": "Breakfast", "day_date": "2027-10-05", "confirmation_code": "C"},
    ]
    first = apply(items)
    assert len(first) == 4
    assert {(it["day_date"], it["day_index"], it["confirmation_code"]) for it in first} == {
        ("", None, ""),
        ("", 1, "A"),
        ("", 2, "B"),
        ("2027-10-05", None, "C"),
    }
    ids = {it["confirmation_code"]: it["id"] for it in first}
    assert {it["confirmation_code"]: it["id"] for it in apply(items)} == ids
    moved = apply([{"title": "Breakfast", "id": ids["A"], "day_index": 3}])
    assert len(moved) == 4
    assert next(it for it in moved if it["id"] == ids["A"])["day_index"] == 3


def test_t7_ics_export_includes_locked_flights_and_transit(
    make_settings, sign_in_client, fake_runner, csrf_headers
) -> None:
    cfg = make_settings()
    app = create_travel_app(cfg, runner=fake_runner)
    admin = sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")
    alice = sign_in_client(app, cfg, "alice@example.com", "Alice", "member")

    trip = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={
            "title": "Japan Express",
            "member_emails": ["alice@example.com"],
            "legs": [
                {"name": "Tokyo", "country": "Japan", "start_date": "2026-11-10", "end_date": "2026-11-13", "nights": 3},
                {"name": "Kyoto", "country": "Japan", "start_date": "2026-11-13", "end_date": "2026-11-15", "nights": 2},
            ],
        },
    ).json()["trip"]
    tid = trip["id"]
    legs = admin.get(f"/api/trips/{tid}").json()["legs"]
    tokyo_id, kyoto_id = legs[0]["id"], legs[1]["id"]

    # 1. Overnight outbound flight with (+1) arrival on Day 1
    out_dec = admin.post(
        f"/api/trips/{tid}/decisions",
        headers=csrf_headers,
        json={
            "stage": "flights",
            "title": "ANA NH 109 JFK -> HND",
            "summary": "Window seats 14A/14B",
            "booking_status": "booked",
            "confirmation_code": "ANA99X",
            "booking_url": "https://ana.example.com/booking",
            "replace_existing": False,
            "details": {
                "mode": "flight",
                "direction_or_leg": "Outbound NYC -> Tokyo",
                "carrier": "ANA",
                "route_label": "JFK -> HND",
                "date": "2026-11-10",
                "depart_time": "11:45",
                "arrive_time": "15:10 (+1)",
                "duration": "14h 25m",
                "stops": "Nonstop",
            },
        },
    ).json()["decision"]

    # 2. Inter-city train on transition day (same-day depart -> arrive)
    train_dec = admin.post(
        f"/api/trips/{tid}/decisions",
        headers=csrf_headers,
        json={
            "stage": "flights",
            "leg_id": kyoto_id,
            "title": "Nozomi Shinkansen Tokyo -> Kyoto",
            "booking_status": "booked",
            "confirmation_code": "JR-772",
            "replace_existing": False,
            "details": {
                "mode": "train",
                "direction_or_leg": "Tokyo -> Kyoto",
                "carrier": "JR Central",
                "route_label": "Tokyo Station -> Kyoto Station",
                "date": "2026-11-13",
                "depart_time": "09:30",
                "arrive_time": "11:45",
            },
        },
    ).json()["decision"]

    # 3. Return flight without explicit depart_time -> all-day event on final day
    ret_dec = admin.post(
        f"/api/trips/{tid}/decisions",
        headers=csrf_headers,
        json={
            "stage": "flights",
            "title": "Return HND -> JFK",
            "booking_status": "to_book",
            "replace_existing": False,
            "details": {
                "direction_or_leg": "Return home",
                "route_label": "HND -> JFK",
            },
        },
    ).json()["decision"]

    # 4. Pre-trip red-eye explicitly dated 1 day BEFORE Day 1 (not in leg dates)
    redeye_dec = admin.post(
        f"/api/trips/{tid}/decisions",
        headers=csrf_headers,
        json={
            "stage": "flights",
            "title": "Positioning BOS -> JFK",
            "booking_status": "booked",
            "confirmation_code": "POS42",
            "replace_existing": False,
            "details": {
                "mode": "flight",
                "date": "2026-11-09",
                "depart_time": "22:30",
                "arrive_time": "00:15",
                "route_label": "BOS -> JFK",
            },
        },
    ).json()["decision"]

    # 5. Connecting flight where both depart_time (+1) and arrive_time (+2) carry day offsets
    conn_dec = admin.post(
        f"/api/trips/{tid}/decisions",
        headers=csrf_headers,
        json={
            "stage": "flights",
            "title": "Late Connection HND -> KIX",
            "booking_status": "booked",
            "confirmation_code": "CONN9",
            "replace_existing": False,
            "details": {
                "mode": "flight",
                "date": "2026-11-10",
                "depart_time": "23:15 (+1)",
                "arrive_time": "01:40 (+2)",
                "route_label": "HND -> KIX",
            },
        },
    ).json()["decision"]

    # Stay & schedule item to ensure existing exports stay intact
    admin.post(
        f"/api/trips/{tid}/decisions",
        headers=csrf_headers,
        json={
            "stage": "accommodations",
            "leg_id": tokyo_id,
            "title": "Hotel Aoyama",
            "booking_status": "booked",
            "confirmation_code": "STAY88",
            "details": {"address": "3-1-1 Minami-Aoyama, Tokyo"},
        },
    )
    alice.post(
        f"/api/trips/{tid}/schedule/items",
        headers=csrf_headers,
        json={"title": "Ramen Lunch", "day_date": "2026-11-11", "start_time": "12:30", "end_time": "13:30"},
    )

    ics_resp = alice.get(f"/api/trips/{tid}/export.ics")
    assert ics_resp.status_code == 200
    body = ics_resp.text

    # Outbound flight exported with (+1) next-day DTEND and confirmation code
    assert f"UID:transit-{out_dec['id']}@travel-planner" in body
    assert "DTSTART:20261110T114500" in body
    assert "DTEND:20261111T151000" in body
    assert "SUMMARY:Flight: ANA NH 109 JFK -> HND" in body
    assert "Confirmation: ANA99X" in body
    assert "https://ana.example.com/booking" in body

    # Train exported with mode-aware Train: summary and destination TZID times (Asia/Tokyo)
    assert f"UID:transit-{train_dec['id']}@travel-planner" in body
    assert "DTSTART;TZID=Asia/Tokyo:20261113T093000" in body
    assert "DTEND;TZID=Asia/Tokyo:20261113T114500" in body
    assert "SUMMARY:Train: Nozomi Shinkansen Tokyo -> Kyoto" in body
    assert "LOCATION:Tokyo Station -> Kyoto Station" in body
    assert "Confirmation: JR-772" in body

    # Undated return flight falls back to final day all-day event
    assert f"UID:transit-{ret_dec['id']}@travel-planner" in body
    assert "DTSTART;VALUE=DATE:20261115" in body
    assert "DTEND;VALUE=DATE:20261116" in body
    assert "SUMMARY:Flight: Return HND -> JFK" in body

    # Explicitly dated pre-trip red-eye crosses midnight cleanly and is emitted exactly once
    assert body.count(f"UID:transit-{redeye_dec['id']}@travel-planner") == 1
    assert "DTSTART:20261109T223000" in body
    assert "DTEND:20261110T001500" in body
    assert "Confirmation: POS42" in body

    # Both depart (+1) and arrive (+2) anchored to ev_date without double-applying d_off
    assert f"UID:transit-{conn_dec['id']}@travel-planner" in body
    assert "DTSTART:20261111T231500" in body
    assert "DTEND:20261112T014000" in body
    assert "Confirmation: CONN9" in body

    # Existing stay and schedule item still present
    assert "SUMMARY:Stay: Hotel Aoyama" in body
    assert "SUMMARY:Ramen Lunch" in body


def test_t6_manual_starter_prep_checklist_creation_and_offline_plan(
    make_settings, sign_in_client, fake_runner, csrf_headers
) -> None:
    cfg = make_settings()
    app = create_travel_app(cfg, runner=fake_runner)
    admin = sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")
    alice = sign_in_client(app, cfg, "alice@example.com", "Alice", "member")

    trip = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={"title": "Lisbon Long Weekend", "member_emails": ["alice@example.com"]},
    ).json()["trip"]
    tid = trip["id"]

    # Member creates two starter checklists manually (zero AI turns spent)
    c1_resp = alice.post(
        f"/api/trips/{tid}/artifacts",
        headers=csrf_headers,
        json={
            "template_type": "prep_checklist",
            "stage": "schedule",
            "title": "International Flight Prep & Packing",
            "summary": "Passport, eSIM, and carry-on essentials.",
            "data": {
                "groups": [
                    {
                        "id": "grp-docs",
                        "name": "Documents & Entry",
                        "items": [
                            {"id": "if-1", "text": "Check passport validity", "due_timing": "30+ days before", "checked": False},
                            {"id": "if-2", "text": "Install international eSIM", "due_timing": "2 days before", "checked": False},
                        ],
                    },
                    {
                        "id": "grp-tech",
                        "name": "Tech & Connectivity",
                        "items": [
                            {"id": "if-3", "text": "Universal travel adapter", "due_timing": "Packing", "checked": False},
                        ],
                    },
                ]
            },
        },
    )
    assert c1_resp.status_code == 200
    c1 = c1_resp.json()["artifact"]
    assert c1["template_type"] == "prep_checklist"
    assert c1["stage"] == "schedule"
    assert len(c1["data"]["groups"]) == 2
    assert len(c1["data"]["groups"][0]["items"]) == 2

    c2_resp = alice.post(
        f"/api/trips/{tid}/artifacts",
        headers=csrf_headers,
        json={
            "template_type": "prep_checklist",
            "stage": "schedule",
            "title": "City Weekend Packing & Prep",
            "summary": "Walking shoes and dining reservations.",
            "data": {
                "groups": [
                    {
                        "id": "grp-walk",
                        "name": "Walking Gear",
                        "items": [
                            {"id": "cw-1", "text": "Comfortable walking shoes", "due_timing": "Packing", "checked": False},
                        ],
                    }
                ]
            },
        },
    )
    assert c2_resp.status_code == 200
    c2 = c2_resp.json()["artifact"]
    assert c2["id"] != c1["id"]
    assert c2["slug"] != c1["slug"]

    # Toggle one item checked and verify persisted in trip detail, workspace disk JSON, and /plan payload
    patch_resp = alice.patch(
        f"/api/trips/{tid}/artifacts/{c1['id']}/checklist-item",
        headers=csrf_headers,
        json={"group_id": "grp-docs", "item_id": "if-1", "checked": True},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["artifact"]["data"]["groups"][0]["items"][0]["checked"] is True

    plan = alice.get(f"/api/trips/{tid}/plan").json()
    assert len(plan["checklists"]) == 2
    c1_in_plan = next(cl for cl in plan["checklists"] if cl["id"] == c1["id"])
    assert c1_in_plan["groups"][0]["items"][0]["checked"] is True
    assert c1_in_plan["groups"][0]["items"][1]["checked"] is False

    # Verify Makita Battery content-hashed assets & generated /sw.js (zero ?v= strings)
    sw_text = alice.get("/sw.js").text
    assert "travel-shell-" in sw_text
    assert "/_toolbox/ui/v/" in sw_text
    assert "sw-runtime.js" in sw_text
    assert "CACHE_TRIP_PLAN" in sw_text
    assert "X-Travel-Offline-Cache" in sw_text
    assert not re.search(r"\?v=\d+", sw_text)
    sw_runtime_m = re.search(r"/_toolbox/ui/v/[0-9a-f]+/sw-runtime\.js", sw_text)
    assert sw_runtime_m, "Expected versioned sw-runtime.js import in /sw.js"
    sw_runtime_text = alice.get(sw_runtime_m.group(0)).text
    assert "530" in sw_runtime_text and "opaqueredirect" in sw_runtime_text

    index_html = alice.get("/").text
    assert "/_toolbox/ui/v/" in index_html
    assert "/static/v/" in index_html
    assert not re.search(r"\?v=\d+", index_html)
    assert '<header class="topbar no-print">' in index_html
    assert '<tb-suite-menu id="suite-menu">' in index_html
    assert '<tb-toast-host id="toast-host">' in index_html
    assert 'id="user-badge"' not in index_html
    assert 'id="logout-btn"' not in index_html
    assert 'id="shortcuts-btn"' not in index_html
    assert 'id="shortcuts-popover"' not in index_html
    assert '<tb-icon name="robot">' in index_html
    assert "btn-ai" in index_html

    plan_html = alice.get("/plan").text
    assert "/_toolbox/ui/v/" in plan_html
    assert "/static/v/" in plan_html
    assert not re.search(r"\?v=\d+", plan_html)


def test_destination_timezones_ics_tzid_and_viewer_prompt(
    make_settings, sign_in_client, fake_runner, csrf_headers, monkeypatch
) -> None:
    """Leg destination timezone auto-inference, .ics TZID & dual-TZID flight blocks, and viewer date in chat."""
    import app.tz as tz_mod

    fixed_utc = datetime(2026, 12, 25, 1, 30, 0, tzinfo=UTC)
    monkeypatch.setattr(
        tz_mod,
        "now_in_tz",
        lambda tz_name: fixed_utc.astimezone(ZoneInfo(tz_mod.validate_tz(tz_name) or "UTC")),
    )

    cfg = make_settings()
    app = create_travel_app(cfg, runner=fake_runner)
    admin = sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")

    trip = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={"title": "Barcelona 2027", "home_origin": "SFO"},
    ).json()["trip"]
    tid = trip["id"]

    # Creating a Barcelona leg auto-infers Europe/Madrid; invalid IANA timezone is rejected with 400
    bad_leg = admin.post(
        f"/api/trips/{tid}/legs",
        headers=csrf_headers,
        json={"name": "Barcelona", "country": "Spain", "timezone": "Not/A_Zone"},
    )
    assert bad_leg.status_code == 400

    leg_res = admin.post(
        f"/api/trips/{tid}/legs",
        headers=csrf_headers,
        json={
            "name": "Barcelona",
            "country": "Spain",
            "start_date": "2027-07-10",
            "end_date": "2027-07-12",
            "nights": 2,
        },
    )
    assert leg_res.status_code == 200
    leg = leg_res.json()["leg"]
    assert leg["timezone"] == "Europe/Madrid"

    # Add a timed dinner in Barcelona and a cross-timezone flight SFO -> BCN
    item_res = admin.post(
        f"/api/trips/{tid}/schedule/items",
        headers=csrf_headers,
        json={
            "title": "Dinner at El Nacional",
            "day_date": "2027-07-11",
            "time_slot": "dinner",
            "start_time": "20:00",
            "end_time": "22:00",
            "leg_id": leg["id"],
        },
    )
    assert item_res.status_code == 200

    flt_res = admin.post(
        f"/api/trips/{tid}/decisions",
        headers=csrf_headers,
        json={
            "stage": "flights",
            "title": "IB 2622 SFO → BCN",
            "summary": "Nonstop overnight",
            "booking_status": "booked",
            "details": {
                "mode": "flight",
                "date": "2027-07-09",
                "depart_time": "17:00",
                "arrive_time": "13:15 (+1)",
                "depart_tz": "America/Los_Angeles",
                "arrive_tz": "Europe/Madrid",
                "duration": "11h 15m",
            },
        },
    )
    assert flt_res.status_code == 200

    # Plan payload includes leg_timezone on expanded days
    plan = admin.get(f"/api/trips/{tid}/plan").json()
    day2 = next(d for d in plan["days"] if d["day_date"] == "2027-07-11")
    assert day2["leg_timezone"] == "Europe/Madrid"

    # .ics export emits TZID=Europe/Madrid for destination dinner AND dual-TZID for SFO -> BCN flight
    ics_resp = admin.get(f"/api/trips/{tid}/export.ics")
    assert ics_resp.status_code == 200
    ics_text = ics_resp.text
    assert "DTSTART;TZID=Europe/Madrid:20270711T200000" in ics_text
    assert "DTEND;TZID=Europe/Madrid:20270711T220000" in ics_text
    assert "DTSTART;TZID=America/Los_Angeles:20270709T170000" in ics_text
    assert "DTEND;TZID=Europe/Madrid:20270710T131500" in ics_text

    # Chat turn carries viewer's local date (Dec 24 PST, not Dec 25 UTC) into AI prompt
    turn_resp = admin.post(
        f"/api/trips/{tid}/turns",
        headers={**csrf_headers, "X-Timezone": "America/Los_Angeles"},
        json={"prompt": "When should we book Sagrada Familia tickets?"},
    )
    assert turn_resp.status_code == 200
    assert "Current Date: 2026-12-24 (America/Los_Angeles)" in fake_runner.calls[-1]["prompt"]


def test_unified_settings_suite_prefs_export_acl_and_model_labels(
    make_settings, sign_in_client, fake_runner, csrf_headers, monkeypatch
) -> None:
    """Unified Settings modal backend, per-trip ACL JSON export, suite_prefs wiring, and clean model labels."""
    import app.tz as tz_mod
    from app.routes.deps import ADMIN_MODELS, MEMBER_MODELS

    # 1. Model display labels contain zero leaked internal codenames while keeping model IDs intact
    for table in (ADMIN_MODELS, MEMBER_MODELS):
        assert len(table) == 8
        for model_id, label in table:
            assert model_id.startswith(("gemini-4-neon-", "gemini-helium-"))
            assert "neon" not in label.lower()
            assert "helium" not in label.lower()

    fixed_utc = datetime(2026, 12, 25, 1, 30, 0, tzinfo=UTC)
    monkeypatch.setattr(
        tz_mod,
        "now_in_tz",
        lambda tz_name: fixed_utc.astimezone(ZoneInfo(tz_mod.validate_tz(tz_name) or "UTC")),
    )

    cfg = make_settings()
    app = create_travel_app(cfg, runner=fake_runner)
    admin = sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")
    alice = sign_in_client(app, cfg, "alice@example.com", "Alice", "member")
    bob = sign_in_client(app, cfg, "bob@example.com", "Bob", "member")

    # Before any trips exist, admin has no trip deep_link
    initial_settings = admin.get("/api/suite/settings")
    assert initial_settings.status_code == 200
    s_data = initial_settings.json()
    assert s_data["app"]["deep_links"] == []
    assert s_data["data_actions"]["print"] is True
    assert s_data["data_actions"]["exports"] == [{"label": "Export JSON", "url": "/api/export?format=json"}]
    assert s_data["admin"] is not None
    assert s_data["admin"]["custom_prompt"]["editable"] is True

    # Member has no admin section
    alice_settings = alice.get("/api/suite/settings").json()
    assert alice_settings["admin"] is None
    assert alice_settings["app"]["deep_links"] == []

    # Create Trip A (shared with Alice) and Trip B (admin-only)
    trip_a = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={
            "title": "Lisbon Escape",
            "home_origin": "Seattle",
            "member_emails": ["alice@example.com"],
            "legs": [{"name": "Lisbon", "country": "Portugal", "nights": 4}],
        },
    ).json()["trip"]
    tid_a = trip_a["id"]
    admin.post(
        f"/api/trips/{tid_a}/artifacts",
        headers=csrf_headers,
        json={
            "template_type": "stay_comparison",
            "title": "Lisbon Stays",
            "data": {"options": [{"id": "s1", "name": "AlmaLusa", "nightly_rate": 250, "currency": "EUR"}]},
        },
    )
    admin.post(
        f"/api/trips/{tid_a}/decisions",
        headers=csrf_headers,
        json={"stage": "destinations", "title": "Lisbon"},
    )
    admin.post(
        f"/api/trips/{tid_a}/schedule/items",
        headers=csrf_headers,
        json={"title": "Pastel de Nata", "day_index": 1, "currency": "EUR", "estimated_cost": 12},
    )

    trip_b = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={"title": "Admin Solo Kyoto", "member_emails": []},
    ).json()["trip"]

    # Now admin gets deep link to Trip Settings & Access; member still does not
    assert admin.get("/api/suite/settings").json()["app"]["deep_links"][0]["action"] == "open-trip-settings"
    assert alice.get("/api/suite/settings").json()["app"]["deep_links"] == []

    # Full JSON export enforces per-trip ACL
    assert admin.get("/api/export?format=csv").status_code == 400

    admin_exp = admin.get("/api/export?format=json")
    assert admin_exp.status_code == 200
    assert admin_exp.json()["app"] == "travel"
    assert {t["trip"]["id"] for t in admin_exp.json()["trips"]} == {tid_a, trip_b["id"]}

    alice_exp = alice.get("/api/export?format=json")
    assert alice_exp.status_code == 200
    alice_trips = alice_exp.json()["trips"]
    assert [t["trip"]["id"] for t in alice_trips] == [tid_a]
    assert len(alice_trips[0]["legs"]) == 1
    assert len(alice_trips[0]["options"]) == 1
    assert alice_trips[0]["options"][0]["name"] == "AlmaLusa"
    assert len(alice_trips[0]["decisions"]) == 1
    assert len(alice_trips[0]["schedule_items"]) == 1

    bob_exp = bob.get("/api/export?format=json")
    assert bob_exp.status_code == 200
    assert bob_exp.json()["trips"] == []

    # Patch Tier-1 suite prefs (pinned TZ, home_city, default_currency, ai_tier, suite_ai_notes)
    # and per-app travel AI notes
    patch_suite = admin.patch(
        "/api/suite/settings",
        headers=csrf_headers,
        json={
            "timezone_mode": "pinned",
            "timezone": "Asia/Tokyo",
            "home_city": "Seattle",
            "default_currency": "EUR",
            "ai_tier": "fast",
            "suite_ai_notes": "Prefer direct flights and metric units.",
        },
    )
    assert patch_suite.status_code == 200
    boot = admin.get("/api/bootstrap").json()
    assert boot["suite_prefs"]["home_city"] == "Seattle"
    assert boot["suite_prefs"]["default_currency"] == "EUR"
    assert boot["suite_prefs"]["timezone_mode"] == "pinned"
    assert boot["suite_prefs"]["timezone"] == "Asia/Tokyo"

    patch_app = admin.patch(
        "/api/suite/app-settings",
        headers=csrf_headers,
        json={"ai_notes": "Always highlight walkable neighborhoods."},
    )
    assert patch_app.status_code == 200
    assert patch_app.json()["ai_notes"] == "Always highlight walkable neighborhoods."

    # Admin custom prompt edit succeeds; member gets 403
    assert (
        alice.put("/api/suite/admin/custom-prompt", headers=csrf_headers, json={"content": "nope"}).status_code
        == 403
    )
    cp_res = admin.put(
        "/api/suite/admin/custom-prompt",
        headers=csrf_headers,
        json={"content": "Focus on boutique hotels."},
    )
    assert cp_res.status_code == 200
    assert cp_res.json()["exists"] is True

    # Turn honors pinned suite TZ (overrides X-Timezone), ai_tier="fast" -> gemini-helium-low,
    # and forwards suite_ai_notes + per-app travel notes to runner
    turn_res = admin.post(
        f"/api/trips/{tid_a}/turns",
        headers={**csrf_headers, "X-Timezone": "America/Los_Angeles"},
        json={"prompt": "Suggest evening food spots"},
    )
    assert turn_res.status_code == 200
    last_call = fake_runner.calls[-1]
    assert last_call["model"] == "gemini-helium-low"
    assert "Current Date: 2026-12-25 (Asia/Tokyo)" in last_call["prompt"]
    assert "Prefer direct flights and metric units." in last_call["user_suite_notes"]
    assert "Always highlight walkable neighborhoods." in last_call["user_suite_notes"]
