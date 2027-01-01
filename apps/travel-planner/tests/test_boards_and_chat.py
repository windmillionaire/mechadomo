"""Shared multi-speaker AI chat, billing, stage boards, templates, approvals, and schedule tests."""

from __future__ import annotations

import json
import os
from pathlib import Path

from app.main import create_travel_app


def test_shared_chat_dual_billing_artifacts_approvals_decisions_and_schedule(
    make_settings, sign_in_client, fake_runner, csrf_headers
) -> None:
    cfg = make_settings(member_limit=1000)
    app = create_travel_app(cfg, runner=fake_runner)

    admin = sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")
    alice = sign_in_client(app, cfg, "alice@example.com", "Alice", "member")

    trip = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={"title": "Japan Autumn", "home_origin": "JFK", "member_emails": ["alice@example.com"]},
    ).json()["trip"]
    tid = trip["id"]

    # 1. Admin generates a route_options board (billed to subscription)
    fake_runner.next_artifact_writes["route-options"] = {
        "template_type": "route_options",
        "stage": "destinations",
        "title": "Japan Route Ideas",
        "summary": "Two pacing options",
        "options": [
            {
                "id": "route-classic",
                "title": "Tokyo + Kyoto Classic",
                "total_days": 7,
                "pacing": "Balanced",
                "summary": "4 nights Tokyo, 3 nights Kyoto",
                "pros": ["Direct Shinkansen"],
                "cons": ["Skips Osaka"],
                "legs": [
                    {"name": "Tokyo", "country": "Japan", "nights": 4, "lat": 35.6762, "lng": 139.6503},
                    {"name": "Kyoto", "country": "Japan", "nights": 3, "lat": 35.0116, "lng": 135.7681},
                ],
            },
            {
                "id": "route-fast",
                "title": "Tokyo + Hakone + Kyoto",
                "total_days": 7,
                "pacing": "Fast",
                "summary": "Includes hot springs",
                "legs": [
                    {"name": "Tokyo", "country": "Japan", "nights": 3},
                    {"name": "Hakone", "country": "Japan", "nights": 1},
                    {"name": "Kyoto", "country": "Japan", "nights": 3},
                ],
            },
        ],
    }
    resp1 = admin.post(
        f"/api/trips/{tid}/artifacts/generate",
        headers=csrf_headers,
        json={"template_type": "route_options", "stage": "destinations", "focus": "7 days in November"},
    )
    assert resp1.status_code == 200
    assert "event: done" in resp1.text
    assert fake_runner.calls[-1]["user_role"] == "admin"
    assert fake_runner.calls[-1]["has_trip_state"] is True

    detail = alice.get(f"/api/trips/{tid}").json()
    assert len(detail["artifacts"]) == 1
    art = detail["artifacts"][0]
    assert art["slug"] == "route-options"
    assert art["version"] == 1

    # 2. Alice votes Yes on route-classic, switches vote on route-fast (Maybe -> No -> toggle off), and comments
    ap = alice.post(
        f"/api/trips/{tid}/artifacts/{art['id']}/approvals/toggle",
        headers=csrf_headers,
        json={"option_id": "route-classic", "vote": "yes"},
    ).json()
    assert ap["approved"] is True
    assert ap["vote"] == "yes"
    assert len(ap["approvals"]) == 1

    ap_maybe = alice.post(
        f"/api/trips/{tid}/artifacts/{art['id']}/approvals/toggle",
        headers=csrf_headers,
        json={"option_id": "route-fast", "vote": "maybe"},
    ).json()
    assert ap_maybe["vote"] == "maybe"
    ap_no = alice.post(
        f"/api/trips/{tid}/artifacts/{art['id']}/approvals/toggle",
        headers=csrf_headers,
        json={"option_id": "route-fast", "vote": "no"},
    ).json()
    assert ap_no["vote"] == "no"
    ap_clear = alice.post(
        f"/api/trips/{tid}/artifacts/{art['id']}/approvals/toggle",
        headers=csrf_headers,
        json={"option_id": "route-fast", "vote": "no"},
    ).json()
    assert ap_clear["vote"] == ""
    assert ap_clear["approved"] is False

    cm = alice.post(
        f"/api/trips/{tid}/artifacts/{art['id']}/comments",
        headers=csrf_headers,
        json={"option_id": "route-classic", "body": "Love the 4+3 split!"},
    ).json()["comment"]
    assert cm["user_name"] == "Alice"

    # 3. Alice chats to refine the board IN PLACE (billed to API tokens; receives Admin's turn in catch-up!)
    fake_runner.next_artifact_writes["route-options"] = {
        "template_type": "route_options",
        "stage": "destinations",
        "title": "Japan Route Ideas (Refined)",
        "summary": "Updated with food notes",
        "options": [
            {
                "id": "route-classic",
                "title": "Tokyo + Kyoto Classic (Foodie)",
                "total_days": 7,
                "pacing": "Balanced",
                "summary": "4 nights Tokyo, 3 nights Kyoto with ramen spots",
                "legs": [
                    {"name": "Tokyo", "country": "Japan", "nights": 4, "lat": 35.6762, "lng": 139.6503},
                    {"name": "Kyoto", "country": "Japan", "nights": 3, "lat": 35.0116, "lng": 135.7681},
                ],
            },
        ],
    }
    resp2 = alice.post(
        f"/api/trips/{tid}/artifacts/generate",
        headers=csrf_headers,
        json={"artifact_id": art["id"], "focus": "Focus on food and drop Hakone"},
    )
    assert resp2.status_code == 200
    assert "Shared trip messages since your last turn" in fake_runner.calls[-1]["prompt"]
    assert fake_runner.calls[-1]["user_role"] == "member"

    # Verify version incremented AND Alice's approval + comment survived intact on route-classic!
    updated_art = alice.get(f"/api/trips/{tid}").json()["artifacts"][0]
    assert updated_art["version"] == 2
    assert len(updated_art["approvals"]) == 1
    assert len(updated_art["comments"]) == 1
    assert updated_art["comments"][0]["body"] == "Love the 4+3 split!"

    # 4. Member monthly token quota (limit=1000; Alice used 700, 1 more turn pushes her to 1400 -> next turn blocked 429)
    assert (
        alice.post(
            f"/api/trips/{tid}/turns",
            headers=csrf_headers,
            json={"prompt": "Second question from Alice"},
        ).status_code
        == 200
    )
    assert (
        alice.post(
            f"/api/trips/{tid}/turns",
            headers=csrf_headers,
            json={"prompt": "Over quota question"},
        ).status_code
        == 429
    )

    # Admin usage summary bills API key turns for Alice and $0 API cost for Admin subscription turns
    usage_payload = admin.get("/api/usage").json()
    usage_rows = {u["email"]: u for u in usage_payload["app"]["by_user"]}
    assert usage_rows["admin@example.com"]["cost_usd"] == 0.0
    assert usage_rows["alice@example.com"]["calls"] == 2
    assert usage_rows["alice@example.com"]["total_tokens"] == 1400
    assert usage_rows["alice@example.com"]["cost_usd"] > 0.0
    # Legacy usage aliases are removed
    assert admin.get("/api/usage/summary").status_code == 404
    assert admin.get("/api/admin/usage").status_code == 404
    # Member gets personal usage only (app=None) and 403 on CSV export
    alice_usage = alice.get("/api/usage")
    assert alice_usage.status_code == 200
    assert alice_usage.json()["app"] is None
    assert alice_usage.json()["me"]["total_tokens"] == 1400
    assert alice.get("/api/usage?format=csv").status_code == 403
    admin_csv = admin.get("/api/usage?format=csv")
    assert admin_csv.status_code == 200
    assert "alice@example.com" in admin_csv.text

    # 5. Admin locks route-classic with apply_legs=True & start date 2026-11-10 -> auto-populates Tokyo & Kyoto legs
    lock_res = admin.post(
        f"/api/trips/{tid}/decisions",
        headers=csrf_headers,
        json={
            "stage": "destinations",
            "artifact_id": updated_art["id"],
            "option_id": "route-classic",
            "apply_legs": True,
            "trip_start_date": "2026-11-10",
        },
    ).json()
    legs = lock_res["legs"]
    assert len(legs) == 2
    assert legs[0]["name"] == "Tokyo"
    assert legs[0]["start_date"] == "2026-11-10"
    assert legs[0]["end_date"] == "2026-11-14"
    assert legs[1]["name"] == "Kyoto"
    assert legs[1]["start_date"] == "2026-11-14"
    assert legs[1]["end_date"] == "2026-11-17"

    # Admin locks a Tokyo hotel + outbound flight
    admin.post(
        f"/api/trips/{tid}/decisions",
        headers=csrf_headers,
        json={
            "stage": "accommodations",
            "leg_id": legs[0]["id"],
            "title": "Hotel Aoyama",
            "booking_status": "booked",
            "confirmation_code": "HTL999",
            "estimated_cost": 1200,
            "details": {"address": "Minami-Aoyama, Tokyo", "lat": 35.665, "lng": 139.712},
        },
    )
    admin.post(
        f"/api/trips/{tid}/decisions",
        headers=csrf_headers,
        json={
            "stage": "flights",
            "title": "ANA JFK -> HND",
            "booking_status": "booked",
            "confirmation_code": "FLT123",
            "estimated_cost": 1100,
            "details": {"direction_or_leg": "Outbound", "date": "2026-11-10"},
        },
    )

    # 6. Schedule items: Alice adds a booked dinner on Day 1 + an unscheduled idea in Ideas Pool
    booked_item = alice.post(
        f"/api/trips/{tid}/schedule/items",
        headers=csrf_headers,
        json={
            "title": "Sushi Counter Dinner",
            "leg_id": legs[0]["id"],
            "day_date": "2026-11-10",
            "time_slot": "dinner",
            "start_time": "19:30",
            "booking_status": "booked",
            "confirmation_code": "SUSHI8",
            "estimated_cost": 180,
        },
    ).json()["item"]
    assert booked_item["booking_status"] == "booked"

    alice.post(
        f"/api/trips/{tid}/schedule/items",
        headers=csrf_headers,
        json={"title": "TeamLab Borderless", "notes": "Flexible afternoon idea"},
    )

    # Create a day_plan_proposal and apply with replace_unbooked=True -> preserves booked Sushi Dinner!
    prop = alice.post(
        f"/api/trips/{tid}/artifacts",
        headers=csrf_headers,
        json={
            "template_type": "day_plan_proposal",
            "stage": "schedule",
            "title": "Day 1 Draft",
            "data": {
                "days": [{
                    "id": "day-1",
                    "day_date": "2026-11-10",
                    "day_index": 1,
                    "leg_name": "Tokyo",
                    "blocks": [
                        {"id": "b1", "time_slot": "afternoon", "title": "Shinjuku Walk", "category": "sight"}
                    ],
                }],
            },
        },
    ).json()["artifact"]
    applied = alice.post(
        f"/api/trips/{tid}/schedule/apply-proposal",
        headers=csrf_headers,
        json={"artifact_id": prop["id"], "replace_unbooked": True},
    ).json()
    assert applied["added_count"] == 1

    # 7. Upload a confirmation PDF (automatically flagged offline_include=True)
    up_res = alice.post(
        f"/api/trips/{tid}/uploads",
        headers=csrf_headers,
        files={"files": ("hotel-conf.pdf", b"%PDF-1.4 sample", "application/pdf")},
    )
    assert up_res.status_code == 200
    uploaded = up_res.json()["uploads"][0]
    assert uploaded["offline_include"] is True

    # 8. Verify Offline /plan JSON dossier
    plan = alice.get(f"/api/trips/{tid}/plan").json()
    assert plan["trip"]["title"] == "Japan Autumn"
    assert len(plan["days"]) == 8  # Nov 10..17 inclusive
    day1 = plan["days"][0]
    assert day1["day_date"] == "2026-11-10"
    assert day1["leg_name"] == "Tokyo"
    assert day1["stays"][0]["title"] == "Hotel Aoyama"
    assert day1["transit"][0]["title"] == "ANA JFK -> HND"
    titles_d1 = {it["title"] for it in day1["items"]}
    assert {"Sushi Counter Dinner", "Shinjuku Walk"} <= titles_d1
    assert len(plan["ideas_pool"]) == 1
    assert plan["cost_rollup"]["USD"]["total"] == 2480.0
    assert any(u["filename"] == uploaded["filename"] for u in plan["offline_uploads"])


def test_all_seven_templates_manual_edits_and_schedule_interactions(
    make_settings, sign_in_client, fake_runner, csrf_headers
) -> None:
    cfg = make_settings()
    app = create_travel_app(cfg, runner=fake_runner)
    admin = sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")
    alice = sign_in_client(app, cfg, "alice@example.com", "Alice", "member")

    trip = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={"title": "Portugal Explorer", "member_emails": ["alice@example.com"]},
    ).json()["trip"]
    tid = trip["id"]

    # Create boards across multiple templates manually
    dest_art = alice.post(
        f"/api/trips/{tid}/artifacts",
        headers=csrf_headers,
        json={
            "template_type": "destination_comparison",
            "title": "Iberia Ideas",
            "data": {
                "options": [
                    {
                        "id": "opt-lisbon",
                        "name": "Lisbon",
                        "country": "Portugal",
                        "suggested_days": 5,
                        "lat": 38.72,
                        "lng": -9.14,
                    }
                ]
            },
        },
    ).json()["artifact"]
    assert dest_art["data"]["options"][0]["id"] == "opt-lisbon"

    flight_art = alice.post(
        f"/api/trips/{tid}/artifacts",
        headers=csrf_headers,
        json={
            "template_type": "flight_transit_matrix",
            "title": "Transatlantic Flights",
            "data": {"options": [{"id": "flt-1", "route_label": "EWR -> LIS", "carrier": "TAP", "estimated_price": 720}]},
        },
    ).json()["artifact"]
    assert flight_art["stage"] == "flights"

    stay_art = alice.post(
        f"/api/trips/{tid}/artifacts",
        headers=csrf_headers,
        json={
            "template_type": "stay_comparison",
            "title": "Lisbon Boutique Stays",
            "data": {"options": [{"id": "stay-1", "name": "AlmaLusa", "neighborhood": "Baixa", "nightly_rate": 290}]},
        },
    ).json()["artifact"]
    assert stay_art["stage"] == "accommodations"

    act_art = alice.post(
        f"/api/trips/{tid}/artifacts",
        headers=csrf_headers,
        json={
            "template_type": "activity_food_shortlist",
            "title": "Lisbon Food",
            "data": {"options": [{"id": "food-1", "name": "Cervejaria Ramiro", "category": "food", "reservation_needed": True}]},
        },
    ).json()["artifact"]
    assert act_art["stage"] == "schedule"

    chk_art = alice.post(
        f"/api/trips/{tid}/artifacts",
        headers=csrf_headers,
        json={
            "template_type": "prep_checklist",
            "title": "Packing & Prep",
            "data": {
                "groups": [
                    {
                        "id": "g1",
                        "name": "Documents",
                        "items": [{"id": "c1", "text": "Passport check", "checked": False}],
                    }
                ]
            },
        },
    ).json()["artifact"]
    # Toggle checklist item via PATCH
    chk_data = chk_art["data"]
    chk_data["groups"][0]["items"][0]["checked"] = True
    patched = alice.patch(
        f"/api/trips/{tid}/artifacts/{chk_art['id']}",
        headers=csrf_headers,
        json={"data": chk_data},
    ).json()["artifact"]
    assert patched["data"]["groups"][0]["items"][0]["checked"] is True

    # Board-level approval & comment
    alice.post(
        f"/api/trips/{tid}/artifacts/{dest_art['id']}/approvals/toggle",
        headers=csrf_headers,
        json={"option_id": ""},
    )
    c_res = alice.post(
        f"/api/trips/{tid}/artifacts/{dest_art['id']}/comments",
        headers=csrf_headers,
        json={"option_id": "", "body": "October looks ideal!"},
    ).json()["comment"]
    assert (
        alice.delete(
            f"/api/trips/{tid}/artifacts/{dest_art['id']}/comments/{c_res['id']}",
            headers=csrf_headers,
        ).status_code
        == 200
    )

    # Schedule item comments, approvals, and move back to Ideas Pool
    item = alice.post(
        f"/api/trips/{tid}/schedule/items",
        headers=csrf_headers,
        json={"title": "Ramiro Seafood", "day_date": "2026-10-12", "time_slot": "dinner"},
    ).json()["item"]
    assert (
        alice.post(
            f"/api/trips/{tid}/schedule/items/{item['id']}/approvals/toggle",
            headers=csrf_headers,
        ).json()["approved"]
        is True
    )
    alice.post(
        f"/api/trips/{tid}/schedule/items/{item['id']}/comments",
        headers=csrf_headers,
        json={"body": "Get the garlic shrimp!"},
    )
    moved = alice.patch(
        f"/api/trips/{tid}/schedule/items/{item['id']}",
        headers=csrf_headers,
        json={"clear_day": True},
    ).json()
    assert len(moved["ideas_pool"]) == 1
    assert len(moved["ideas_pool"][0]["comments"]) == 1


def test_auto_workflow_models_and_live_wake_hub_usd_limits(
    tmp_path: Path, make_settings, sign_in_client, fake_runner, csrf_headers
) -> None:
    allow_file = tmp_path / "travel.json"
    allow_file.write_text(
        json.dumps({
            "admins": ["admin@example.com"],
            "members": ["alice@example.com", "bob@example.com"],
            "limits": {"member_monthly_usd_limit": 0.02, "app_monthly_usd_limit": 0.05},
            "model_defaults": {"member_chat": "gemini-helium-medium"},
        }),
        encoding="utf-8",
    )
    cfg = make_settings(allowlist_path=allow_file)
    fake_runner.next_usage = {"input_tokens": 5000, "output_tokens": 3000, "thinking_tokens": 0, "cache_read_tokens": 0}
    app = create_travel_app(cfg, runner=fake_runner)

    admin = sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")
    alice = sign_in_client(app, cfg, "alice@example.com", "Alice", "member")
    trip = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={"title": "Auto Routing Test", "member_emails": ["alice@example.com", "bob@example.com"]},
    ).json()["trip"]
    tid = trip["id"]

    # Admin Auto chat -> gemini-4-neon-medium; Admin Auto day_plan -> gemini-4-neon-xhigh
    assert admin.post(f"/api/trips/{tid}/turns", headers=csrf_headers, json={"prompt": "Quick question"}).status_code == 200
    assert fake_runner.calls[-1]["model"] == "gemini-4-neon-medium"

    assert (
        admin.post(
            f"/api/trips/{tid}/artifacts/generate",
            headers=csrf_headers,
            json={"template_type": "day_plan_proposal"},
        ).status_code
        == 200
    )
    assert fake_runner.calls[-1]["model"] == "gemini-4-neon-xhigh"

    # Explicit manual override still wins
    assert (
        admin.post(
            f"/api/trips/{tid}/turns",
            headers=csrf_headers,
            json={"prompt": "Explicit model", "model": "gemini-helium-xhigh"},
        ).status_code
        == 200
    )
    assert fake_runner.calls[-1]["model"] == "gemini-helium-xhigh"

    # Member Auto chat picks live Wake Hub override (gemini-helium-medium)
    assert alice.post(f"/api/trips/{tid}/turns", headers=csrf_headers, json={"prompt": "Hi"}).status_code == 200
    assert fake_runner.calls[-1]["model"] == "gemini-helium-medium"

    # Alice's turn cost 5k*1.5/1M + 3k*7.5/1M = $0.03 >= $0.02 member_monthly_usd_limit -> blocked 429!
    blocked = alice.post(f"/api/trips/{tid}/turns", headers=csrf_headers, json={"prompt": "Over budget"})
    assert blocked.status_code == 429
    assert any(tok in blocked.json()["detail"].lower() for tok in ("spend", "budget", "limit"))

    # Raising limit in synced allowlist file immediately unblocks Alice with zero restart!
    allow_file.write_text(
        json.dumps({
            "admins": ["admin@example.com"],
            "members": ["alice@example.com", "bob@example.com"],
            "limits": {"member_monthly_usd_limit": 5.0, "app_monthly_usd_limit": 20.0},
        }),
        encoding="utf-8",
    )
    st = allow_file.stat()
    os.utime(allow_file, ns=(st.st_atime_ns + 5_000_000, st.st_mtime_ns + 5_000_000))
    assert alice.post(f"/api/trips/{tid}/turns", headers=csrf_headers, json={"prompt": "Unblocked"}).status_code == 200
    # Default built-in member_chat is gemini-helium-high when override cleared
    assert fake_runner.calls[-1]["model"] == "gemini-helium-high"


def test_stage2_reorders_date_shift_checklist_sync_and_comment_delete(
    make_settings, sign_in_client, fake_runner, csrf_headers
) -> None:
    cfg = make_settings()
    app = create_travel_app(cfg, runner=fake_runner)
    admin = sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")
    alice = sign_in_client(app, cfg, "alice@example.com", "Alice", "member")
    bob = sign_in_client(app, cfg, "bob@example.com", "Bob", "member")

    trip = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={"title": "Alpine Loop", "member_emails": ["alice@example.com", "bob@example.com"]},
    ).json()["trip"]
    tid = trip["id"]

    # 1. Create two legs & test leg reorder (admin-only)
    leg1 = admin.post(
        f"/api/trips/{tid}/legs",
        headers=csrf_headers,
        json={"name": "Zurich", "country": "Switzerland", "start_date": "2026-09-01", "end_date": "2026-09-03", "nights": 2},
    ).json()["legs"][0]
    leg2 = admin.post(
        f"/api/trips/{tid}/legs",
        headers=csrf_headers,
        json={"name": "Lucerne", "country": "Switzerland", "start_date": "2026-09-03", "end_date": "2026-09-06", "nights": 3},
    ).json()["legs"][1]

    assert (
        alice.post(
            f"/api/trips/{tid}/legs/reorder",
            headers=csrf_headers,
            json={"leg_ids": [leg2["id"], leg1["id"]]},
        ).status_code
        == 403
    )

    reordered = admin.post(
        f"/api/trips/{tid}/legs/reorder",
        headers=csrf_headers,
        json={"leg_ids": [leg2["id"], leg1["id"]]},
    )
    assert reordered.status_code == 200
    assert [leg["name"] for leg in reordered.json()["legs"]] == ["Lucerne", "Zurich"]

    # Restore original order Zurich -> Lucerne for date shift test
    admin.post(
        f"/api/trips/{tid}/legs/reorder",
        headers=csrf_headers,
        json={"leg_ids": [leg1["id"], leg2["id"]]},
    )

    # 2. Schedule items + non-USD currency + manual reorder across time slots
    it_morning = alice.post(
        f"/api/trips/{tid}/schedule/items",
        headers=csrf_headers,
        json={
            "title": "Old Town Walk",
            "day_date": "2026-09-01",
            "time_slot": "morning",
            "start_time": "09:30",
            "estimated_cost": 40,
            "currency": "CHF",
        },
    ).json()["item"]
    it_dinner = alice.post(
        f"/api/trips/{tid}/schedule/items",
        headers=csrf_headers,
        json={
            "title": "Fondue Dinner",
            "day_date": "2026-09-01",
            "time_slot": "dinner",
            "start_time": "19:30",
            "estimated_cost": 120,
            "currency": "CHF",
        },
    ).json()["item"]
    it_pool = alice.post(
        f"/api/trips/{tid}/schedule/items",
        headers=csrf_headers,
        json={"title": "Lake Boat Idea", "notes": "Flexible"},
    ).json()["item"]

    # Default chronological order puts morning before dinner
    day1_before = [it["id"] for it in alice.get(f"/api/trips/{tid}").json()["days"][0]["items"]]
    assert day1_before == [it_morning["id"], it_dinner["id"]]

    # Manual reorder puts dinner before morning and persists
    reord_sched = alice.post(
        f"/api/trips/{tid}/schedule/reorder",
        headers=csrf_headers,
        json={"item_ids": [it_dinner["id"], it_morning["id"]]},
    )
    assert reord_sched.status_code == 200
    day1_after = [it["id"] for it in reord_sched.json()["days"][0]["items"]]
    assert day1_after == [it_dinner["id"], it_morning["id"]]

    # 3. Shift trip start date: first without shifting items, then with shift_schedule_items=True
    shift_only_legs = admin.post(
        f"/api/trips/{tid}/legs/shift-dates",
        headers=csrf_headers,
        json={"start_date": "2026-09-03", "shift_schedule_items": False},
    ).json()
    assert shift_only_legs["shifted_items_count"] == 0
    assert shift_only_legs["legs"][0]["start_date"] == "2026-09-03"
    by_id = {it["id"]: it for it in shift_only_legs["schedule_items"]}
    assert by_id[it_morning["id"]]["day_date"] == "2026-09-01"

    # Now shift +2 more days (2026-09-03 -> 2026-09-05) WITH shift_schedule_items=True
    shift_with_items = admin.post(
        f"/api/trips/{tid}/legs/shift-dates",
        headers=csrf_headers,
        json={"start_date": "2026-09-05", "shift_schedule_items": True},
    ).json()
    assert shift_with_items["shifted_items_count"] == 2
    assert shift_with_items["legs"][0]["start_date"] == "2026-09-05"
    by_id2 = {it["id"]: it for it in shift_with_items["schedule_items"]}
    assert by_id2[it_morning["id"]]["day_date"] == "2026-09-03"
    assert by_id2[it_dinner["id"]]["day_date"] == "2026-09-03"
    assert by_id2[it_pool["id"]]["day_date"] == ""

    # 4. Schedule comment delete permissions (author, other member 404, admin)
    cm_alice = alice.post(
        f"/api/trips/{tid}/schedule/items/{it_dinner['id']}/comments",
        headers=csrf_headers,
        json={"body": "Reserve window table"},
    ).json()["comment"]
    cm_bob = bob.post(
        f"/api/trips/{tid}/schedule/items/{it_dinner['id']}/comments",
        headers=csrf_headers,
        json={"body": "I am in!"},
    ).json()["comment"]

    # Bob cannot delete Alice's comment
    assert (
        bob.delete(
            f"/api/trips/{tid}/schedule/items/{it_dinner['id']}/comments/{cm_alice['id']}",
            headers=csrf_headers,
        ).status_code
        == 404
    )
    # Alice deletes her own comment
    del_own = alice.delete(
        f"/api/trips/{tid}/schedule/items/{it_dinner['id']}/comments/{cm_alice['id']}",
        headers=csrf_headers,
    )
    assert del_own.status_code == 200
    # Admin deletes Bob's comment
    del_admin = admin.delete(
        f"/api/trips/{tid}/schedule/items/{it_dinner['id']}/comments/{cm_bob['id']}",
        headers=csrf_headers,
    )
    assert del_admin.status_code == 200
    dinner_item = next(it for it in del_admin.json()["schedule_items"] if it["id"] == it_dinner["id"])
    assert dinner_item["comments"] == []

    # 5. Atomic checklist item toggle (for live /plan sync + Stage 4 checklist)
    chk = alice.post(
        f"/api/trips/{tid}/artifacts",
        headers=csrf_headers,
        json={
            "template_type": "prep_checklist",
            "title": "Packing List",
            "data": {
                "groups": [
                    {
                        "id": "g-pack",
                        "name": "Gear",
                        "items": [
                            {"id": "i-1", "text": "Rain jacket", "checked": False},
                            {"id": "i-2", "text": "Adapter", "checked": False},
                        ],
                    }
                ]
            },
        },
    ).json()["artifact"]

    toggled = alice.patch(
        f"/api/trips/{tid}/artifacts/{chk['id']}/checklist-item",
        headers=csrf_headers,
        json={"group_id": "g-pack", "item_id": "i-1", "checked": True},
    )
    assert toggled.status_code == 200
    items_after = toggled.json()["artifact"]["data"]["groups"][0]["items"]
    assert items_after[0]["checked"] is True
    assert items_after[1]["checked"] is False

    # Missing item_id returns 404
    assert (
        alice.patch(
            f"/api/trips/{tid}/artifacts/{chk['id']}/checklist-item",
            headers=csrf_headers,
            json={"group_id": "g-pack", "item_id": "missing", "checked": True},
        ).status_code
        == 404
    )

    # Verify /plan reflects toggled checklist item & CHF currency rollup
    plan = alice.get(f"/api/trips/{tid}/plan").json()
    assert plan["cost_rollup"]["CHF"]["activities"] == 160.0
    assert plan["checklists"][0]["id"] == chk["id"]
    assert plan["checklists"][0]["groups"][0]["items"][0]["checked"] is True


def test_travel1_trip_state_snapshot_includes_day_plan_feedback_and_schedule_comments(
    make_settings, sign_in_client, fake_runner, csrf_headers
) -> None:
    from app.prompts import _build_trip_state_snapshot, ensure_trip_workspace

    cfg = make_settings()
    app = create_travel_app(cfg, runner=fake_runner)
    admin = sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")
    alice = sign_in_client(app, cfg, "alice@example.com", "Alice", "member")

    trip = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={"title": "Kyoto Plan Feedback", "member_emails": ["alice@example.com"]},
    ).json()["trip"]
    tid = trip["id"]

    # Create a day_plan_proposal with block-level votes and 5 comments (capped to latest 4)
    prop = admin.post(
        f"/api/trips/{tid}/artifacts",
        headers=csrf_headers,
        json={
            "template_type": "day_plan_proposal",
            "stage": "schedule",
            "title": "Kyoto Draft Plan",
            "data": {
                "days": [
                    {
                        "id": "day-1",
                        "day_date": "2027-04-10",
                        "day_index": 1,
                        "day_label": "Day 1 · Higashiyama",
                        "leg_name": "Kyoto",
                        "blocks": [
                            {
                                "id": "blk-1",
                                "time_slot": "morning",
                                "start_time": "08:30",
                                "title": "Kiyomizu-dera",
                            },
                            {
                                "id": "blk-2",
                                "time_slot": "dinner",
                                "start_time": "19:00",
                                "title": "Pontocho Alley",
                            },
                        ],
                    }
                ]
            },
        },
    ).json()["artifact"]

    admin.post(
        f"/api/trips/{tid}/artifacts/{prop['id']}/approvals/toggle",
        headers=csrf_headers,
        json={"option_id": "blk-1", "vote": "yes"},
    )
    alice.post(
        f"/api/trips/{tid}/artifacts/{prop['id']}/approvals/toggle",
        headers=csrf_headers,
        json={"option_id": "blk-1", "vote": "no"},
    )
    alice.post(
        f"/api/trips/{tid}/artifacts/{prop['id']}/approvals/toggle",
        headers=csrf_headers,
        json={"option_id": "blk-2", "vote": "maybe"},
    )
    for idx in range(1, 6):
        alice.post(
            f"/api/trips/{tid}/artifacts/{prop['id']}/comments",
            headers=csrf_headers,
            json={"option_id": "blk-1", "body": f"Block comment #{idx}"},
        )

    # Create a schedule item with 5 comments (capped to latest 4)
    sched_item = alice.post(
        f"/api/trips/{tid}/schedule/items",
        headers=csrf_headers,
        json={"title": "Nishiki Market", "day_date": "2027-04-10", "time_slot": "afternoon"},
    ).json()["item"]
    for idx in range(1, 6):
        alice.post(
            f"/api/trips/{tid}/schedule/items/{sched_item['id']}/comments",
            headers=csrf_headers,
            json={"body": f"Schedule note #{idx}"},
        )

    db = app.state.db
    snapshot = _build_trip_state_snapshot(db, tid)
    art_snap = next(a for a in snapshot["artifacts"] if a["slug"] == prop["slug"])
    assert len(art_snap["days"]) == 1
    day1 = art_snap["days"][0]
    assert day1["id"] == "day-1"
    assert day1["day_date"] == "2027-04-10"
    blk1, blk2 = day1["blocks"]
    assert blk1["id"] == "blk-1"
    assert blk1["label"] == "Kiyomizu-dera"
    assert blk1["votes"] == {"yes": ["Chris"], "maybe": [], "no": ["Alice"]}
    assert blk1["comments"] == [
        "Alice: Block comment #2",
        "Alice: Block comment #3",
        "Alice: Block comment #4",
        "Alice: Block comment #5",
    ]
    assert blk2["votes"] == {"yes": [], "maybe": ["Alice"], "no": []}

    sched_snap = next(it for it in snapshot["schedule_items"] if it["id"] == sched_item["id"])
    assert sched_snap["comments"] == [
        "Alice: Schedule note #2",
        "Alice: Schedule note #3",
        "Alice: Schedule note #4",
        "Alice: Schedule note #5",
    ]

    # Workspace trip_state.json stays in sync on disk
    trip_dir = ensure_trip_workspace(cfg.trips_dir, db, tid)
    disk_state = json.loads((trip_dir / "trip_state.json").read_text(encoding="utf-8"))
    assert disk_state["artifacts"][0]["days"][0]["blocks"][0]["votes"]["no"] == ["Alice"]
    assert len(disk_state["schedule_items"][0]["comments"]) == 4


def test_travel2_apply_day_plan_proposal_idempotent_upsert_and_booked_protection(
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
            "title": "Rome 2-Day",
            "member_emails": ["alice@example.com"],
            "legs": [{"name": "Rome", "start_date": "2027-05-01", "end_date": "2027-05-03", "nights": 2}],
        },
    ).json()["trip"]
    tid = trip["id"]

    prop_data = {
        "days": [
            {
                "id": "day-1",
                "day_date": "2027-05-01",
                "day_index": 1,
                "leg_name": "Rome",
                "blocks": [
                    {"id": "b-colosseum", "time_slot": "morning", "start_time": "09:00", "title": "Colosseum Tour", "reservation_needed": True},
                    {"id": "b-trastevere", "time_slot": "dinner", "start_time": "20:00", "title": "Trastevere Walk"},
                ],
            },
            {
                "id": "day-2",
                "day_date": "2027-05-02",
                "day_index": 2,
                "leg_name": "Rome",
                "blocks": [
                    {"id": "b-vatican", "time_slot": "morning", "start_time": "08:30", "title": "Vatican Museums", "reservation_needed": True},
                ],
            },
        ]
    }
    prop = admin.post(
        f"/api/trips/{tid}/artifacts",
        headers=csrf_headers,
        json={"template_type": "day_plan_proposal", "stage": "schedule", "title": "Rome Draft", "data": prop_data},
    ).json()["artifact"]

    # 1. Apply Day 1 only (append)
    r1 = admin.post(
        f"/api/trips/{tid}/schedule/apply-proposal",
        headers=csrf_headers,
        json={"artifact_id": prop["id"], "day_id": "day-1", "replace_unbooked": False},
    ).json()
    assert r1["added_count"] == 2
    assert r1["updated_count"] == 0
    assert len(r1["schedule_items"]) == 2

    # 2. Refine Day 1 block title/time & re-apply Day 1 -> updates in place with ZERO duplicates
    prop_data["days"][0]["blocks"][1]["title"] = "Trastevere Evening Food Crawl"
    prop_data["days"][0]["blocks"][1]["start_time"] = "19:30"
    admin.patch(
        f"/api/trips/{tid}/artifacts/{prop['id']}",
        headers=csrf_headers,
        json={"data": prop_data},
    )
    r2 = admin.post(
        f"/api/trips/{tid}/schedule/apply-proposal",
        headers=csrf_headers,
        json={"artifact_id": prop["id"], "day_id": "day-1", "replace_unbooked": False},
    ).json()
    assert r2["added_count"] == 0
    assert r2["updated_count"] == 2
    assert len(r2["schedule_items"]) == 2
    trast = next(it for it in r2["schedule_items"] if it["source_option_id"] == "b-trastevere")
    assert trast["title"] == "Trastevere Evening Food Crawl"
    assert trast["start_time"] == "19:30"

    # 3. Mark Colosseum Tour as booked with confirmation code; apply ALL days (append) -> skips booked, updates b-trastevere, adds b-vatican
    col = next(it for it in r2["schedule_items"] if it["source_option_id"] == "b-colosseum")
    admin.patch(
        f"/api/trips/{tid}/schedule/items/{col['id']}",
        headers=csrf_headers,
        json={"booking_status": "booked", "confirmation_code": "ROM42", "notes": "Meet guide at Gate B"},
    )
    r3 = admin.post(
        f"/api/trips/{tid}/schedule/apply-proposal",
        headers=csrf_headers,
        json={"artifact_id": prop["id"], "replace_unbooked": False},
    ).json()
    assert r3["added_count"] == 1
    assert r3["updated_count"] == 1
    assert r3["skipped_count"] == 1
    assert len(r3["schedule_items"]) == 3
    col_after = next(it for it in r3["schedule_items"] if it["source_option_id"] == "b-colosseum")
    assert col_after["booking_status"] == "booked"
    assert col_after["confirmation_code"] == "ROM42"
    assert col_after["notes"] == "Meet guide at Gate B"

    # 4. Member re-applying append does not overwrite or duplicate admin's items
    r_member = alice.post(
        f"/api/trips/{tid}/schedule/apply-proposal",
        headers=csrf_headers,
        json={"artifact_id": prop["id"], "replace_unbooked": False},
    ).json()
    assert r_member["added_count"] == 0
    assert r_member["updated_count"] == 0
    assert r_member["skipped_count"] == 3
    assert len(r_member["schedule_items"]) == 3

    # 5. Add a manual unbooked item on Day 1, then Apply All with replace_unbooked=True ->
    #    clears manual unbooked item, preserves booked Colosseum WITHOUT duplicating it!
    admin.post(
        f"/api/trips/{tid}/schedule/items",
        headers=csrf_headers,
        json={"title": "Manual Gelato Stop", "day_date": "2027-05-01", "booking_status": "idea"},
    )
    r4 = admin.post(
        f"/api/trips/{tid}/schedule/apply-proposal",
        headers=csrf_headers,
        json={"artifact_id": prop["id"], "replace_unbooked": True},
    ).json()
    assert r4["skipped_count"] == 1
    assert r4["added_count"] == 2
    assert len(r4["schedule_items"]) == 3
    titles = {it["title"] for it in r4["schedule_items"]}
    assert "Manual Gelato Stop" not in titles
    assert titles == {"Colosseum Tour", "Trastevere Evening Food Crawl", "Vatican Museums"}


def test_travel6_route_options_timezone_and_flight_schema_alignment(
    make_settings, sign_in_client, fake_runner, csrf_headers
) -> None:
    from app.templates import TEMPLATE_CATALOG, normalize_artifact_payload

    # 1. route_options normalization preserves valid IANA timezone and clears malformed ones
    _, _, _, _, norm = normalize_artifact_payload({
        "template_type": "route_options",
        "stage": "destinations",
        "title": "South Pacific Route",
        "options": [
            {
                "id": "route-tahiti",
                "title": "Tahiti + Bora Bora + Mystery Isle",
                "total_days": 8,
                "legs": [
                    {"name": "Papeete", "country": "French Polynesia", "nights": 3, "timezone": "Pacific/Tahiti"},
                    {"name": "Bora Bora", "country": "French Polynesia", "nights": 3, "timezone": "Not/A_Zone"},
                    {"name": "Ponta Delgada", "country": "Portugal", "nights": 2, "timezone": "Atlantic/Azores"},
                ],
            }
        ],
    })
    norm_legs = norm["options"][0]["legs"]
    assert norm_legs[0]["timezone"] == "Pacific/Tahiti"
    assert norm_legs[1]["timezone"] == ""
    assert norm_legs[2]["timezone"] == "Atlantic/Azores"

    # 2. Locking route_options with apply_legs=True carries timezone into trip_legs & /plan
    cfg = make_settings()
    app = create_travel_app(cfg, runner=fake_runner)
    admin = sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")
    trip = admin.post("/api/trips", headers=csrf_headers, json={"title": "Polynesia"}).json()["trip"]
    tid = trip["id"]

    art = admin.post(
        f"/api/trips/{tid}/artifacts",
        headers=csrf_headers,
        json={"template_type": "route_options", "stage": "destinations", "title": "Pacific Routes", "data": norm},
    ).json()["artifact"]
    locked = admin.post(
        f"/api/trips/{tid}/decisions",
        headers=csrf_headers,
        json={
            "stage": "destinations",
            "artifact_id": art["id"],
            "option_id": "route-tahiti",
            "apply_legs": True,
            "trip_start_date": "2027-08-01",
        },
    ).json()
    assert locked["legs"][0]["timezone"] == "Pacific/Tahiti"
    assert locked["legs"][2]["timezone"] == "Atlantic/Azores"

    plan = admin.get(f"/api/trips/{tid}/plan").json()
    assert plan["days"][0]["leg_timezone"] == "Pacific/Tahiti"

    # 3. flight_transit_matrix schema_hint no longer requests unused depart_tz / arrive_tz
    flight_hint = TEMPLATE_CATALOG["flight_transit_matrix"]["schema_hint"]
    assert "depart_tz" not in flight_hint
    assert "arrive_tz" not in flight_hint


def test_studio_parity_ai_tier_overrides_legacy_trip_model_and_drops_dead_effort_fields(
    make_settings, sign_in_client, fake_runner, csrf_headers
) -> None:
    cfg = make_settings()
    app = create_travel_app(cfg, runner=fake_runner)
    admin = sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")

    # Bootstrap & HTML boot omit dead default_effort / default_model fields
    boot = admin.get("/api/bootstrap").json()
    assert "default_effort" not in boot
    assert "default_model" not in boot
    idx_html = admin.get("/").text
    assert "memberDefaultEffort" not in idx_html
    assert "adminDefaultEffort" not in idx_html

    # Legacy SQLite trip with stale trips.model does NOT override Settings -> AI Quality (suite_prefs.ai_tier)
    legacy_trip = app.state.db.create_trip(
        title="Legacy Model Trip",
        model="gemini-4-neon-xhigh",
        effort="low",
        created_by_email="admin@example.com",
    )
    assert (
        admin.patch(
            "/api/suite/settings",
            headers=csrf_headers,
            json={"ai_tier": "fast"},
        ).status_code
        == 200
    )
    turn_resp = admin.post(
        f"/api/trips/{legacy_trip['id']}/turns",
        headers=csrf_headers,
        json={"prompt": "Suggest cafes"},
    )
    assert turn_resp.status_code == 200
    assert fake_runner.calls[-1]["model"] == "gemini-helium-low"
