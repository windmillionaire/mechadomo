"""Gemini Helium screenshot/PDF/snippet extraction and decision prefill tests."""

from __future__ import annotations

import base64
import dataclasses

from app.main import create_travel_app


def test_screenshot_booking_extraction_and_pool_promotion(
    make_settings, sign_in_client, fake_runner, fake_extractor, csrf_headers
) -> None:
    from app.extractor import normalize_extracted_decision, normalize_extracted_schedule

    # Unit-test normalization helpers (12h/24h times, slot inference, invalid dates, URL filtering)
    norm_sched = normalize_extracted_schedule({
        "title": "Dune: Part Three IMAX",
        "day_date": "2027-01-07",
        "start_time": "7:15 PM",
        "end_time": "10:05 pm",
        "time_slot": "anytime",
        "category": "experience",
        "booking_status": "booked",
        "confirmation_code": "AMC-9988",
        "estimated_cost": "$56.48",
        "currency": "usd",
        "booking_url": "javascript:alert(1)",
        "notes": "Row H, Seats 14-15",
    })
    assert norm_sched["start_time"] == "19:15"
    assert norm_sched["end_time"] == "22:05"
    assert norm_sched["time_slot"] == "evening"
    assert norm_sched["estimated_cost"] == 56.48
    assert norm_sched["currency"] == "USD"
    assert norm_sched["booking_url"] == ""

    bad_date_sched = normalize_extracted_schedule({
        "title": "Dinner",
        "day_date": "not-a-date",
        "start_time": "19:30",
        "time_slot": "anytime",
        "category": "food",
        "booking_status": "unknown",
        "confirmation_code": "RES42",
    })
    assert bad_date_sched["day_date"] == ""
    assert bad_date_sched["time_slot"] == "dinner"
    assert bad_date_sched["booking_status"] == "booked"

    norm_dec = normalize_extracted_decision({
        "title": "UA 649 SFO -> EWR",
        "summary": "Nonstop 21:55 -> 06:22",
        "booking_status": "booked",
        "confirmation_code": "UA777",
        "estimated_cost": 420.5,
        "date": "2027-01-04",
    })
    assert norm_dec["confirmation_code"] == "UA777"
    assert norm_dec["date"] == "2027-01-04"

    # Integration test: screenshot upload + Helium extraction + pool promotion
    cfg = make_settings()
    app = create_travel_app(cfg, runner=fake_runner, extractor=fake_extractor)

    admin = sign_in_client(app, cfg, "admin@example.com", "Caleb", "admin")
    alice = sign_in_client(app, cfg, "alice@example.com", "Alice", "member")
    bob = sign_in_client(app, cfg, "bob@example.com", "Bob", "member")

    trip = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={
            "title": "NYC 2027",
            "current_stage": "schedule",
            "member_emails": ["alice@example.com"],
            "legs": [{"name": "New York City", "start_date": "2027-01-05", "end_date": "2027-01-09", "nights": 4}],
        },
    ).json()["trip"]
    tid = trip["id"]

    tiny_png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )

    # Bob (not invited to trip) gets 404
    assert (
        bob.post(
            f"/api/trips/{tid}/extract-booking",
            headers=csrf_headers,
            files={"file": ("ticket.png", tiny_png, "image/png")},
            data={"target": "schedule"},
        ).status_code
        == 404
    )

    # Alice pastes a screenshot into the Schedule Item form
    fake_extractor.next_result = {
        "title": "The Frick Collection",
        "day_date": "2027-01-06",
        "start_time": "10:30",
        "end_time": "12:00",
        "time_slot": "morning",
        "category": "sight",
        "booking_status": "booked",
        "location_name": "The Frick Collection",
        "address": "1 E 70th St, New York, NY 10021",
        "confirmation_code": "102869303",
        "estimated_cost": 60,
        "currency": "USD",
        "notes": "2 Adults timed entry",
    }
    ext_resp = alice.post(
        f"/api/trips/{tid}/extract-booking",
        headers=csrf_headers,
        files={"file": ("frick-conf.png", tiny_png, "image/png")},
        data={"target": "schedule", "existing_title": "The Frick Collection"},
    )
    assert ext_resp.status_code == 200
    ext_data = ext_resp.json()
    assert ext_data["model"] == "gemini-helium"
    assert ext_data["extracted"]["confirmation_code"] == "102869303"
    assert ext_data["extracted"]["day_date"] == "2027-01-06"
    assert ext_data["upload"]["offline_include"] is True
    saved_filename = ext_data["upload"]["filename"]
    assert any(u["filename"] == saved_filename for u in ext_data["uploads"])
    assert fake_extractor.calls[-1]["trip_context"]["trip_title"] == "NYC 2027"
    assert len(fake_extractor.calls[-1]["trip_context"]["days"]) == 5

    # Re-extracting from existing_filename for a decision works and blocks path traversal
    fake_extractor.next_result = {
        "title": "The Beekman",
        "summary": "King Room Jan 5-9",
        "booking_status": "booked",
        "confirmation_code": "BK555",
    }
    ext_existing = admin.post(
        f"/api/trips/{tid}/extract-booking",
        headers=csrf_headers,
        data={"existing_filename": saved_filename, "target": "decision", "stage": "accommodations"},
    )
    assert ext_existing.status_code == 200
    assert ext_existing.json()["extracted"]["confirmation_code"] == "BK555"

    bad_path = admin.post(
        f"/api/trips/{tid}/extract-booking",
        headers=csrf_headers,
        data={"existing_filename": "../travel.db", "target": "schedule"},
    )
    assert bad_path.status_code == 400

    # Pool promotion via POST /schedule/items when same shortlist option was sitting in Ideas Pool
    pool_item = admin.post(
        f"/api/trips/{tid}/schedule/items",
        headers=csrf_headers,
        json={
            "title": "The Frick Collection",
            "source_artifact_id": "art-nyc",
            "source_option_id": "act-frick",
            "booking_status": "to_book",
        },
    ).json()
    assert len(pool_item["ideas_pool"]) == 1

    promoted = admin.post(
        f"/api/trips/{tid}/schedule/items",
        headers=csrf_headers,
        json={
            "title": "The Frick Collection",
            "day_date": "2027-01-06",
            "start_time": "10:30",
            "end_time": "12:00",
            "time_slot": "morning",
            "booking_status": "booked",
            "confirmation_code": "102869303",
            "attachment_filename": saved_filename,
            "source_artifact_id": "art-nyc",
            "source_option_id": "act-frick",
        },
    ).json()
    assert promoted["ideas_pool"] == []
    assert len(promoted["schedule_items"]) == 1
    assert promoted["schedule_items"][0]["confirmation_code"] == "102869303"
    assert promoted["schedule_items"][0]["end_time"] == "12:00"

    # Pool promotion via plan_updates.json promotes matching Ideas Pool item instead of duplicating
    admin.post(
        f"/api/trips/{tid}/schedule/items",
        headers=csrf_headers,
        json={"title": "Dune 3 IMAX", "booking_status": "idea"},
    )
    assert len(admin.get(f"/api/trips/{tid}").json()["ideas_pool"]) == 1

    fake_runner.next_plan_update = {
        "schedule_items": [
            {
                "title": "Dune 3 IMAX",
                "day_date": "2027-01-07",
                "start_time": "19:15",
                "time_slot": "evening",
                "booking_status": "booked",
                "confirmation_code": "AMC42",
            }
        ]
    }
    assert admin.post(f"/api/trips/{tid}/turns", headers=csrf_headers, json={"prompt": "Booked Dune 3"}).status_code == 200
    after = admin.get(f"/api/trips/{tid}").json()
    assert after["ideas_pool"] == []
    dune_items = [it for it in after["schedule_items"] if it["title"] == "Dune 3 IMAX"]
    assert len(dune_items) == 1
    assert dune_items[0]["day_date"] == "2027-01-07"
    assert dune_items[0]["booking_status"] == "booked"


def test_stage3_option_extraction_screenshot_and_text_snippet(
    make_settings, sign_in_client, fake_runner, fake_extractor, csrf_headers
) -> None:
    from app.extractor import normalize_extracted_option

    norm_opt = normalize_extracted_option({
        "title": "Hoshinoya Kyoto",
        "subtitle": "",
        "location": "Arashiyama, Kyoto",
        "estimated_cost": "€480.50",
        "currency": "eur",
        "booking_url": "https://hoshinoya.example.com/kyoto",
        "notes": "Riverside ryokan accessible by boat",
    })
    assert norm_opt["title"] == "Hoshinoya Kyoto"
    assert norm_opt["subtitle"] == "Arashiyama, Kyoto"
    assert norm_opt["estimated_cost"] == 480.5
    assert norm_opt["currency"] == "EUR"
    assert norm_opt["booking_url"] == "https://hoshinoya.example.com/kyoto"

    # Reject javascript: URL
    bad_url_opt = normalize_extracted_option({"title": "Test", "booking_url": "javascript:alert(1)"})
    assert bad_url_opt["booking_url"] == ""

    cfg = make_settings()
    app = create_travel_app(cfg, runner=fake_runner, extractor=fake_extractor)
    admin = sign_in_client(app, cfg, "admin@example.com", "Chris", "admin")
    alice = sign_in_client(app, cfg, "alice@example.com", "Alice", "member")

    trip = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={"title": "Kyoto Fall", "member_emails": ["alice@example.com"]},
    ).json()["trip"]
    tid = trip["id"]

    # 1. Text snippet extraction for target=option (no file upload required)
    fake_extractor.next_result = {
        "title": "Hotel The Mitsui Kyoto",
        "subtitle": "Nakagyo Ward",
        "location": "Nijo Castle front, Kyoto",
        "estimated_cost": 520,
        "currency": "USD",
        "booking_url": "https://mitsui.example.com",
        "notes": "Thermal spring spa, free cancellation",
    }
    res_txt = alice.post(
        f"/api/trips/{tid}/extract-booking",
        headers=csrf_headers,
        data={
            "target": "option",
            "stage": "accommodations",
            "template_type": "stay_comparison",
            "snippet_text": "Hotel The Mitsui Kyoto — Nakagyo Ward, $520/night, thermal spring spa",
        },
    )
    assert res_txt.status_code == 200
    data_txt = res_txt.json()
    assert data_txt["upload"] is None
    assert data_txt["extracted"]["title"] == "Hotel The Mitsui Kyoto"
    assert data_txt["extracted"]["estimated_cost"] == 520.0
    assert fake_extractor.calls[-1]["target"] == "option"
    assert fake_extractor.calls[-1]["trip_context"]["template_type"] == "stay_comparison"
    assert "Mitsui" in fake_extractor.calls[-1]["snippet_text"]

    # 2. Screenshot extraction for target=option saves upload and extracts fields
    tiny_png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    fake_extractor.next_result = {
        "title": "Osteria Mozza",
        "subtitle": "Highland Ave",
        "estimated_cost": 120,
        "currency": "USD",
        "notes": "Tasting menu reservation recommended",
    }
    res_img = alice.post(
        f"/api/trips/{tid}/extract-booking",
        headers=csrf_headers,
        files={"file": ("osteria.png", tiny_png, "image/png")},
        data={"target": "option", "stage": "schedule", "template_type": "activity_food_shortlist"},
    )
    assert res_img.status_code == 200
    assert res_img.json()["upload"] is not None
    assert res_img.json()["extracted"]["title"] == "Osteria Mozza"

    # 3. Empty request (no file, existing_filename, or snippet_text) returns 400
    res_empty = alice.post(
        f"/api/trips/{tid}/extract-booking",
        headers=csrf_headers,
        data={"target": "option"},
    )
    assert res_empty.status_code == 400


def test_helium_decision_prefill_endpoint_and_normalization(
    make_settings, sign_in_client, fake_runner, fake_extractor, csrf_headers
) -> None:
    from app.extractor import normalize_prefilled_decision

    # Unit-test leg_id resolution via leg_name fallback, upload allowlist guard, and date/URL cleaning
    sample_legs = [
        {"id": "leg-bcn", "name": "Barcelona", "country": "Spain", "nights": 4},
        {"id": "leg-mad", "name": "Madrid", "country": "Spain", "nights": 3},
    ]
    norm = normalize_prefilled_decision(
        {
            "title": "H10 Casa Mimosa",
            "summary": "4 nights (May 10–14) · Eixample · Boutique stay with rooftop terrace",
            "leg_id": "nonexistent-id",
            "leg_name": "Barcelona",
            "booking_status": "to_book",
            "estimated_cost": "1320.00",
            "currency": "eur",
            "booking_url": "https://h10hotels.example.com/casa-mimosa",
            "attachment_filename": "fake-hallucinated.pdf",
            "trip_start_date": "2027-05-10",
            "date": "2027-05-10",
            "address": "Carrer de Pau Claris, 179, 08037 Barcelona, Spain",
        },
        legs=sample_legs,
        valid_uploads={"real-conf.pdf"},
    )
    assert norm["leg_id"] == "leg-bcn"
    assert norm["leg_name"] == "Barcelona"
    assert norm["booking_status"] == "to_book"
    assert norm["estimated_cost"] == 1320.0
    assert norm["currency"] == "EUR"
    assert norm["attachment_filename"] == ""
    assert norm["trip_start_date"] == "2027-05-10"

    # Integration test: POST /api/trips/{trip_id}/decisions/prefill
    cfg = make_settings()
    app = create_travel_app(cfg, runner=fake_runner, extractor=fake_extractor)
    admin = sign_in_client(app, cfg, "admin@example.com", "Alex", "admin")
    alice = sign_in_client(app, cfg, "alice@example.com", "Alice", "member")

    trip = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={
            "title": "Spain Spring",
            "member_emails": ["alice@example.com"],
            "legs": [
                {"name": "Barcelona", "country": "Spain", "start_date": "2027-05-10", "end_date": "2027-05-14", "nights": 4},
                {"name": "Madrid", "country": "Spain", "start_date": "2027-05-14", "end_date": "2027-05-17", "nights": 3},
            ],
        },
    ).json()["trip"]
    tid = trip["id"]
    legs = admin.get(f"/api/trips/{tid}").json()["legs"]
    bcn_leg_id = legs[0]["id"]

    # Create a stay comparison board WITHOUT leg_id set on the artifact (reproducing Trip-wide default bug)
    stay_art = admin.post(
        f"/api/trips/{tid}/artifacts",
        headers=csrf_headers,
        json={
            "template_type": "stay_comparison",
            "stage": "accommodations",
            "title": "Barcelona Stays",
            "data": {
                "options": [
                    {
                        "id": "stay-mimosa",
                        "name": "H10 Casa Mimosa",
                        "neighborhood": "Eixample (Dreta de l'Eixample)",
                        "address": "Carrer de Pau Claris, 179, 08037 Barcelona, Spain",
                        "nightly_rate": 330,
                        "currency": "EUR",
                        "booking_url": "https://h10hotels.example.com/casa-mimosa",
                    }
                ]
            },
        },
    ).json()["artifact"]
    admin.post(
        f"/api/trips/{tid}/artifacts/{stay_art['id']}/comments",
        headers=csrf_headers,
        json={"option_id": "stay-mimosa", "body": "Let's book this one for Barcelona!"},
    )
    tiny_png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    up_name = admin.post(
        f"/api/trips/{tid}/uploads",
        headers=csrf_headers,
        files={"files": ("mimosa-quote.png", tiny_png, "image/png")},
    ).json()["uploads"][0]["filename"]

    # Non-admin member cannot call decision prefill
    assert (
        alice.post(
            f"/api/trips/{tid}/decisions/prefill",
            headers=csrf_headers,
            json={"stage": "accommodations", "artifact_id": stay_art["id"], "option_id": "stay-mimosa"},
        ).status_code
        == 403
    )

    fake_extractor.next_result = {
        "title": "H10 Casa Mimosa",
        "summary": "4 nights (May 10–14) · Eixample · Quiet boutique hotel with terrace",
        "leg_id": bcn_leg_id,
        "leg_name": "Barcelona",
        "booking_status": "to_book",
        "estimated_cost": 1320,
        "currency": "EUR",
        "booking_url": "https://h10hotels.example.com/casa-mimosa",
        "attachment_filename": up_name,
        "address": "Carrer de Pau Claris, 179, 08037 Barcelona, Spain",
    }
    resp = admin.post(
        f"/api/trips/{tid}/decisions/prefill",
        headers=csrf_headers,
        json={"stage": "accommodations", "artifact_id": stay_art["id"], "option_id": "stay-mimosa"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["model"] == "gemini-helium"
    assert data["prefill"]["leg_id"] == bcn_leg_id
    assert data["prefill"]["estimated_cost"] == 1320.0
    assert data["prefill"]["currency"] == "EUR"
    assert data["prefill"]["attachment_filename"] == up_name
    last_call = fake_extractor.calls[-1]
    assert last_call["kind"] == "prefill_decision"
    assert last_call["option"]["id"] == "stay-mimosa"
    assert last_call["artifact_id"] == stay_art["id"]
    assert len(last_call["trip_context"]["legs"]) == 2


def test_extraction_prefill_usage_budget_parity_and_oversized_upload_413(
    make_settings, sign_in_client, fake_runner, fake_extractor, csrf_headers, monkeypatch
) -> None:
    import app.routes.uploads as travel_uploads_route

    cfg = dataclasses.replace(
        make_settings(),
        app_monthly_token_limit=2200,
        member_monthly_token_limit=1000,
    )
    app = create_travel_app(cfg, runner=fake_runner, extractor=fake_extractor)
    db = app.state.db
    admin = sign_in_client(app, cfg, "admin@example.com", "Alex", "admin")
    alice = sign_in_client(app, cfg, "alice@example.com", "Alice", "member")

    trip = admin.post(
        "/api/trips",
        headers=csrf_headers,
        json={"title": "Budget Trip", "member_emails": ["alice@example.com"]},
    ).json()["trip"]
    tid = trip["id"]

    # 0. Oversized multipart uploads return 413 cleanly before hitting Gemini or buffering payload
    for upload_path in (f"/api/trips/{tid}/uploads", f"/api/trips/{tid}/extract-booking"):
        oversized = admin.post(
            upload_path,
            headers={
                **csrf_headers,
                "Content-Type": "multipart/form-data; boundary=----tbcap",
                "Content-Length": str(100 * 1024 * 1024),
            },
            content=b"",
        )
        assert oversized.status_code == 413
    with monkeypatch.context() as mp:
        mp.setattr(travel_uploads_route, "MAX_EXTRACT_BYTES", 64)
        oversized_stream = admin.post(
            f"/api/trips/{tid}/extract-booking",
            headers=csrf_headers,
            files={"file": ("big.png", b"x" * 256, "image/png")},
            data={"target": "schedule"},
        )
        assert oversized_stream.status_code == 413
    assert len(fake_extractor.calls) == 0

    # 1. Member booking extract records usage (1200 + 180 = 1380 tokens) -> 2nd member call blocked by member limit (1000)
    fake_extractor.next_result = {"title": "Hotel X", "booking_status": "booked", "confirmation_code": "HX1"}
    r1 = alice.post(
        f"/api/trips/{tid}/extract-booking",
        headers=csrf_headers,
        data={"target": "schedule", "snippet_text": "Hotel X confirmation HX1"},
    )
    assert r1.status_code == 200
    assert db.get_monthly_api_usage()["total_tokens"] == 1380
    assert db.get_monthly_usage(None)["total_tokens"] == 1380

    r2 = alice.post(
        f"/api/trips/{tid}/extract-booking",
        headers=csrf_headers,
        data={"target": "schedule", "snippet_text": "Second booking"},
    )
    assert r2.status_code == 429
    assert len(fake_extractor.calls) == 1

    # 2. Admin decision prefill succeeds once (adds 900 + 140 = 1040 -> app total 2420 >= 2200)
    fake_extractor.next_result = {"title": "Flight Y", "summary": "Nonstop"}
    p1 = admin.post(
        f"/api/trips/{tid}/decisions/prefill",
        headers=csrf_headers,
        json={"stage": "flights", "title_hint": "Flight Y"},
    )
    assert p1.status_code == 200
    assert db.get_monthly_api_usage()["total_tokens"] == 2420
    assert len(fake_extractor.calls) == 2

    # 3. Admin is now blocked by app_monthly_token_limit on BOTH prefill AND extract-booking!
    p2 = admin.post(
        f"/api/trips/{tid}/decisions/prefill",
        headers=csrf_headers,
        json={"stage": "flights", "title_hint": "Flight Z"},
    )
    assert p2.status_code == 429
    e_admin = admin.post(
        f"/api/trips/{tid}/extract-booking",
        headers=csrf_headers,
        data={"target": "schedule", "snippet_text": "Blocked extract"},
    )
    assert e_admin.status_code == 429
    assert len(fake_extractor.calls) == 2
