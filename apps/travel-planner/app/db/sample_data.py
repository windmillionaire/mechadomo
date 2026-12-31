"""Curated scenario seeders and strict-isolation reset for Travel Planner Sample Workspace."""

from __future__ import annotations

import shutil
from datetime import date, timedelta
from typing import Any

from fastapi import Request

from app.config import Settings
from app.db import Database
from app.prompts import ensure_trip_workspace
from toolbox_core.sample_workspace import (
    SampleScenario,
    SampleWorkspaceProvider,
    is_sample_email,
)

SAMPLE_COTRAVELERS: tuple[dict[str, str], ...] = (
    {"email": "maya+sample@example.local", "name": "Maya Chen", "role": "member"},
    {"email": "leo+sample@example.local", "name": "Leo Chen", "role": "member"},
)
SAMPLE_COTRAVELER_EMAILS: frozenset[str] = frozenset(c["email"] for c in SAMPLE_COTRAVELERS)

TRAVEL_SAMPLE_SCENARIOS: tuple[SampleScenario, ...] = (
    SampleScenario(
        key="rich",
        label="Collaborative family trips",
        description=(
            "Multi-leg Kyoto & Tokyo family trip with voting boards, comments, decisions, "
            "day-by-day schedule, AI thread, pending plan update, plus a weekend coastal trip"
        ),
        default_role="member",
    ),
    SampleScenario(
        key="near_cap",
        label="Member near budget cap",
        description="Collaborative family trips plus synthetic monthly AI usage near the member budget cap",
        default_role="member",
    ),
    SampleScenario(
        key="empty",
        label="Empty state",
        description="Blank workspace with zero trips for reviewing onboarding and empty states",
        default_role="member",
    ),
)


def reset_travel_sample(db: Database, cfg: Settings, user: dict[str, Any]) -> dict[str, int]:
    """Delete all sample trips, workspace directories, and usage owned by the sample user."""
    uid = str(user["id"])
    sample_email = str(user["email"] or "").strip().lower()
    if not is_sample_email(sample_email):
        return {"trips": 0, "api_usage": 0}

    removed_trips = 0
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT id FROM trips
            WHERE LOWER(created_by_email) = ?
              AND (
                  LOWER(created_by_email) LIKE '%+sample@%'
                  OR LOWER(created_by_email) LIKE '%-sample@%'
              )
            """,
            (sample_email,),
        ).fetchall()
        trip_ids = [str(r["id"]) for r in rows]

    for tid in trip_ids:
        trip_dir = (cfg.trips_dir / tid).resolve()
        if trip_dir.is_dir():
            shutil.rmtree(trip_dir, ignore_errors=True)
        if db.delete_trip(tid):
            removed_trips += 1

    with db.connect() as conn:
        cur_api = conn.execute("DELETE FROM api_usage WHERE user_id = ?", (uid,))
        removed_api = cur_api.rowcount
    return {"trips": removed_trips, "api_usage": removed_api}


def has_travel_sample_data(db: Database, user: dict[str, Any]) -> bool:
    return bool(
        db.list_trips_for_user(
            email=str(user["email"]),
            role=str(user.get("role") or "member"),
        )
    )


def _seed_rich_trips(
    db: Database,
    cfg: Settings,
    user: dict[str, Any],
    ref_today: date,
) -> dict[str, int]:
    sample_email = str(user["email"]).strip().lower()
    sample_name = str(user.get("name") or "Traveler (Sample)").strip()

    # Upsert ONLY synthetic +sample co-travelers — never real household users.
    cotraveler_users: dict[str, dict[str, Any]] = {}
    for spec in SAMPLE_COTRAVELERS:
        cotraveler_users[spec["email"]] = db.upsert_user(
            email=spec["email"],
            name=spec["name"],
            role=spec["role"],
        )
    maya = cotraveler_users["maya+sample@example.local"]
    leo = cotraveler_users["leo+sample@example.local"]
    sample_members = [sample_email, maya["email"], leo["email"]]

    # ── Trip 2 (created first so Trip 1 sits at the top of the trip list) ──
    wknd_start = ref_today + timedelta(days=75)
    wknd_end = wknd_start + timedelta(days=2)
    weekend = db.create_trip(
        title="Coastal Highway Weekend",
        description="Three-day Big Sur & Carmel road trip with redwood hikes, bakery stops, and ocean-view cabins.",
        home_origin="San Francisco (SFO)",
        budget_notes="~$1,400 total for 3 travelers · Cozy cabins & casual seafood",
        current_stage="accommodations",
        model="gemini-helium-high",
        effort="high",
        created_by_email=sample_email,
        member_emails=sample_members,
    )
    wknd_leg = db.create_leg(
        weekend["id"],
        name="Big Sur & Carmel",
        region="Central Coast",
        country="United States",
        start_date=wknd_start.isoformat(),
        end_date=wknd_end.isoformat(),
        nights=2,
        lat=36.2704,
        lng=-121.8081,
        timezone="America/Los_Angeles",
        notes="Leave Friday morning to beat Highway 1 afternoon fog.",
    )
    db.create_decision(
        trip_id=weekend["id"],
        stage="destinations",
        leg_id=wknd_leg["id"],
        title="Big Sur & Carmel-by-the-Sea (2 nights)",
        summary="Scenic Highway 1 loop with Point Lobos hike and Carmel bakery morning.",
        booking_status="decided",
        locked_by_email=sample_email,
        locked_by_name=sample_name,
    )
    wknd_stays = db.upsert_artifact(
        trip_id=weekend["id"],
        slug="big-sur-stays",
        stage="accommodations",
        template_type="stay_comparison",
        title="Big Sur & Carmel Cabin Shortlist",
        summary="Comparing redwood-creek cabins vs. walkable Carmel cottages",
        leg_id=wknd_leg["id"],
        data={
            "template_type": "stay_comparison",
            "stage": "accommodations",
            "title": "Big Sur & Carmel Cabin Shortlist",
            "summary": "Comparing redwood-creek cabins vs. walkable Carmel cottages",
            "leg_name": "Big Sur & Carmel",
            "options": [
                {
                    "id": "stay-redwood-cabins",
                    "name": "Fernwood Redwood Cabins",
                    "stay_type": "Cabin",
                    "neighborhood": "Big Sur River Valley",
                    "address": "47200 Highway 1, Big Sur, CA",
                    "nightly_rate": 310,
                    "total_estimate": 620,
                    "currency": "USD",
                    "cancellation_policy": "Free cancellation until 7 days prior",
                    "highlights": ["Right under the redwoods", "Walk to trailheads and grill"],
                    "tradeoffs": ["Spotty cell service", "25 min south of Carmel dining"],
                    "lat": 36.2508,
                    "lng": -121.7745,
                    "booking_url": "https://example.com/fernwood-cabins",
                    "notes": "Ask for a riverfront deck unit.",
                },
                {
                    "id": "stay-carmel-inn",
                    "name": "Cypress Courtyard Inn",
                    "stay_type": "Boutique Inn",
                    "neighborhood": "Carmel-by-the-Sea",
                    "address": "Lincoln St & 7th Ave, Carmel, CA",
                    "nightly_rate": 355,
                    "total_estimate": 710,
                    "currency": "USD",
                    "cancellation_policy": "Free cancellation until 72h prior",
                    "highlights": ["Walk to beach and bakeries", "Cozy fireplace rooms"],
                    "tradeoffs": ["Street parking can tighten Saturday midday"],
                    "lat": 36.5552,
                    "lng": -121.9233,
                    "booking_url": "https://example.com/cypress-inn",
                    "notes": "Includes morning pastry basket.",
                },
            ],
        },
        created_by_email=sample_email,
        created_by_name=sample_name,
    )
    db.toggle_artifact_approval(
        artifact_id=wknd_stays["id"],
        option_id="stay-redwood-cabins",
        user_email=maya["email"],
        user_name=maya["name"],
        vote="yes",
    )
    db.toggle_artifact_approval(
        artifact_id=wknd_stays["id"],
        option_id="stay-carmel-inn",
        user_email=leo["email"],
        user_name=leo["name"],
        vote="yes",
    )
    db.add_artifact_comment(
        artifact_id=wknd_stays["id"],
        option_id="stay-redwood-cabins",
        user_email=maya["email"],
        user_name=maya["name"],
        body="Waking up right by the redwoods sounds unbeatable for a quick 2-night reset.",
    )
    ensure_trip_workspace(cfg.trips_dir, db, weekend["id"])

    # ── Trip 1 (active multi-leg collaborative family trip, newest) ──
    kyoto_start = ref_today + timedelta(days=38)
    kyoto_end = kyoto_start + timedelta(days=4)
    tokyo_start = kyoto_end
    tokyo_end = tokyo_start + timedelta(days=4)

    japan = db.create_trip(
        title="Kyoto & Tokyo Spring Break",
        description=(
            "8-night family spring itinerary balancing Kyoto temples, gardens, and market lunches "
            "with Tokyo neighborhoods, design museums, and Shinkansen rail."
        ),
        home_origin="Seattle (SEA)",
        budget_notes="~$7,500 total for 3 travelers · Mid-range boutique hotels, Shinkansen, & great local food",
        current_stage="schedule",
        model="gemini-4-neon-medium",
        effort="high",
        created_by_email=sample_email,
        member_emails=sample_members,
    )
    kyoto_leg = db.create_leg(
        japan["id"],
        name="Kyoto",
        region="Kansai",
        country="Japan",
        start_date=kyoto_start.isoformat(),
        end_date=kyoto_end.isoformat(),
        nights=4,
        lat=35.0116,
        lng=135.7681,
        timezone="Asia/Tokyo",
        notes="Walkable base near Higashiyama or Kawaramachi for early temple visits.",
    )
    tokyo_leg = db.create_leg(
        japan["id"],
        name="Tokyo",
        region="Kanto",
        country="Japan",
        start_date=tokyo_start.isoformat(),
        end_date=tokyo_end.isoformat(),
        nights=4,
        lat=35.6762,
        lng=139.6503,
        timezone="Asia/Tokyo",
        notes="Shinkansen Nozomi from Kyoto Station (~2h 15m); book seats with Mount Fuji window on side E.",
    )

    # Voting Board 1: Flights
    flights_art = db.upsert_artifact(
        trip_id=japan["id"],
        slug="japan-flights",
        stage="flights",
        template_type="flight_transit_matrix",
        title="SEA → Japan Flights & Rail Matrix",
        summary="Comparing nonstop Haneda arrival vs. one-stop Kansai arrival",
        data={
            "template_type": "flight_transit_matrix",
            "stage": "flights",
            "title": "SEA → Japan Flights & Rail Matrix",
            "summary": "Comparing nonstop Haneda arrival vs. one-stop Kansai arrival",
            "options": [
                {
                    "id": "flt-ana-hnd",
                    "direction_or_leg": "Outbound (Seattle → Tokyo Haneda)",
                    "mode": "flight",
                    "carrier": "ANA (NH 177)",
                    "route_label": "SEA → HND",
                    "depart_time": "13:15",
                    "arrive_time": "16:10 (+1)",
                    "duration": "10h 55m",
                    "stops": "Nonstop",
                    "estimated_price": 1180,
                    "currency": "USD",
                    "pros": ["Nonstop with afternoon arrival", "Easy Shinkansen transfer via Shinagawa"],
                    "cons": ["Higher fare than one-stop routes"],
                    "booking_url": "https://www.google.com/travel/flights",
                    "notes": "2 checked bags included in standard economy.",
                },
                {
                    "id": "flt-jal-kix",
                    "direction_or_leg": "Outbound (Seattle → Osaka Kansai)",
                    "mode": "flight",
                    "carrier": "Japan Airlines",
                    "route_label": "SEA → NRT → KIX",
                    "depart_time": "12:40",
                    "arrive_time": "19:25 (+1)",
                    "duration": "14h 45m",
                    "stops": "1 stop (NRT)",
                    "estimated_price": 995,
                    "currency": "USD",
                    "pros": ["Saves ~$550 total for three tickets", "Haruka Express goes straight to Kyoto"],
                    "cons": ["Longer travel day with Narita connection"],
                    "booking_url": "https://www.google.com/travel/flights",
                    "notes": "90-minute connection at Narita.",
                },
            ],
        },
        created_by_email=sample_email,
        created_by_name=sample_name,
    )
    for who, vote in ((maya, "yes"), (leo, "yes"), ({"email": sample_email, "name": sample_name}, "yes")):
        db.toggle_artifact_approval(
            artifact_id=flights_art["id"],
            option_id="flt-ana-hnd",
            user_email=who["email"],
            user_name=who["name"],
            vote=vote,
        )

    # Voting Board 2: Kyoto Boutique Stays (with rich family votes + comments)
    kyoto_stays = db.upsert_artifact(
        trip_id=japan["id"],
        slug="kyoto-stays",
        stage="accommodations",
        template_type="stay_comparison",
        title="Kyoto Boutique Stays Shortlist",
        summary="Three walkable Kyoto neighborhoods compared for 4 nights",
        leg_id=kyoto_leg["id"],
        data={
            "template_type": "stay_comparison",
            "stage": "accommodations",
            "title": "Kyoto Boutique Stays Shortlist",
            "summary": "Three walkable Kyoto neighborhoods compared for 4 nights",
            "leg_name": "Kyoto",
            "options": [
                {
                    "id": "stay-higashiyama",
                    "name": "Higashiyama Machiya Inn",
                    "stay_type": "Boutique Townhouse",
                    "neighborhood": "Higashiyama / Gion",
                    "address": "412 Shinmonzen-dori, Higashiyama Ward, Kyoto",
                    "local_address": "〒605-0082 京都市東山区新門前通412",
                    "nightly_rate": 295,
                    "total_estimate": 1180,
                    "currency": "USD",
                    "cancellation_policy": "Free cancellation until 72h prior",
                    "highlights": ["Quiet lantern-lit side street", "10 min walk to Kiyomizu and Nishiki"],
                    "tradeoffs": ["Smaller lobby, no gym"],
                    "lat": 35.0074,
                    "lng": 135.7747,
                    "booking_url": "https://example.com/higashiyama-machiya",
                    "notes": "Has adjoining triple room + luggage forwarding desk.",
                },
                {
                    "id": "stay-kawaramachi",
                    "name": "Kamo River Courtyard Hotel",
                    "stay_type": "Boutique Hotel",
                    "neighborhood": "Kawaramachi / Central",
                    "address": "225 Kiyamachi-dori, Nakagyo Ward, Kyoto",
                    "local_address": "〒604-8002 京都市中京区木屋町通225",
                    "nightly_rate": 340,
                    "total_estimate": 1360,
                    "currency": "USD",
                    "cancellation_policy": "Free cancellation until 48h prior",
                    "highlights": ["Subway and bus hub right outside", "Great coffee shop on ground floor"],
                    "tradeoffs": ["Busier nightlife street on Friday evenings"],
                    "lat": 35.0088,
                    "lng": 135.7705,
                    "booking_url": "https://example.com/kamo-courtyard",
                    "notes": "Request river-facing upper floor.",
                },
                {
                    "id": "stay-arashiyama",
                    "name": "Arashiyama Cedar Ryokan",
                    "stay_type": "Ryokan",
                    "neighborhood": "Arashiyama",
                    "address": "18 Sagatenryuji, Ukyo Ward, Kyoto",
                    "local_address": "〒616-8385 京都市右京区嵯峨天龍寺18",
                    "nightly_rate": 410,
                    "total_estimate": 1640,
                    "currency": "USD",
                    "cancellation_policy": "Free cancellation until 7 days prior",
                    "highlights": ["Private cedar soaking tub", "Empty bamboo grove at 7 AM"],
                    "tradeoffs": ["30 min by train to eastern Kyoto sights"],
                    "lat": 35.0149,
                    "lng": 135.6768,
                    "booking_url": "https://example.com/arashiyama-ryokan",
                    "notes": "Half-board kaiseki dinner optional.",
                },
            ],
        },
        created_by_email=sample_email,
        created_by_name=sample_name,
    )
    db.toggle_artifact_approval(
        artifact_id=kyoto_stays["id"],
        option_id="stay-higashiyama",
        user_email=maya["email"],
        user_name=maya["name"],
        vote="yes",
    )
    db.toggle_artifact_approval(
        artifact_id=kyoto_stays["id"],
        option_id="stay-higashiyama",
        user_email=leo["email"],
        user_name=leo["name"],
        vote="yes",
    )
    db.toggle_artifact_approval(
        artifact_id=kyoto_stays["id"],
        option_id="stay-higashiyama",
        user_email=sample_email,
        user_name=sample_name,
        vote="yes",
    )
    db.toggle_artifact_approval(
        artifact_id=kyoto_stays["id"],
        option_id="stay-kawaramachi",
        user_email=maya["email"],
        user_name=maya["name"],
        vote="maybe",
    )
    db.toggle_artifact_approval(
        artifact_id=kyoto_stays["id"],
        option_id="stay-arashiyama",
        user_email=leo["email"],
        user_name=leo["name"],
        vote="no",
    )
    db.add_artifact_comment(
        artifact_id=kyoto_stays["id"],
        option_id="stay-higashiyama",
        user_email=maya["email"],
        user_name=maya["name"],
        body="Love being able to walk out at 7:30 AM before the tour buses reach Higashiyama.",
    )
    db.add_artifact_comment(
        artifact_id=kyoto_stays["id"],
        option_id="stay-higashiyama",
        user_email=leo["email"],
        user_name=leo["name"],
        body="Plus they handle Takkyubin luggage forwarding straight to our Tokyo hotel!",
    )

    # Voting Board 3: Tokyo Stays (open family vote — undecided so user can vote/lock!)
    tokyo_stays = db.upsert_artifact(
        trip_id=japan["id"],
        slug="tokyo-stays",
        stage="accommodations",
        template_type="stay_comparison",
        title="Tokyo Neighborhood Stays (Open Vote)",
        summary="Still deciding between Aoyama calm vs. Shinjuku rail convenience for our 4 Tokyo nights",
        leg_id=tokyo_leg["id"],
        data={
            "template_type": "stay_comparison",
            "stage": "accommodations",
            "title": "Tokyo Neighborhood Stays (Open Vote)",
            "summary": "Still deciding between Aoyama calm vs. Shinjuku rail convenience for our 4 Tokyo nights",
            "leg_name": "Tokyo",
            "options": [
                {
                    "id": "stay-aoyama",
                    "name": "Aoyama Terrace Hotel",
                    "stay_type": "Boutique Hotel",
                    "neighborhood": "Aoyama / Omotesando",
                    "address": "3-12-8 Minami-Aoyama, Minato-ku, Tokyo",
                    "local_address": "〒107-0062 東京都港区南青山3-12-8",
                    "nightly_rate": 335,
                    "total_estimate": 1340,
                    "currency": "USD",
                    "cancellation_policy": "Free cancellation until 48h prior",
                    "highlights": ["Leafy backstreets & bakeries", "Direct Ginza Line to Shibuya & Asakusa"],
                    "tradeoffs": ["Compact triple rooms"],
                    "lat": 35.6654,
                    "lng": 139.7124,
                    "booking_url": "https://example.com/aoyama-terrace",
                    "notes": "Quiet sleep after long walking days.",
                },
                {
                    "id": "stay-shinjuku",
                    "name": "Shinjuku South Garden Hotel",
                    "stay_type": "City Hotel",
                    "neighborhood": "Shinjuku South / Yoyogi",
                    "address": "2-8-1 Yoyogi, Shibuya-ku, Tokyo",
                    "local_address": "〒151-0053 東京都渋谷区代々木2-8-1",
                    "nightly_rate": 310,
                    "total_estimate": 1240,
                    "currency": "USD",
                    "cancellation_policy": "Free cancellation until 48h prior",
                    "highlights": ["5 min to JR Yamanote & Narita/Haneda limo bus", "Spacious family rooms"],
                    "tradeoffs": ["Station exits take a day to learn"],
                    "lat": 35.6869,
                    "lng": 139.6987,
                    "booking_url": "https://example.com/shinjuku-south",
                    "notes": "Easy morning start for Kamakura or Hakone day trip.",
                },
            ],
        },
        created_by_email=maya["email"],
        created_by_name=maya["name"],
    )
    db.toggle_artifact_approval(
        artifact_id=tokyo_stays["id"],
        option_id="stay-aoyama",
        user_email=maya["email"],
        user_name=maya["name"],
        vote="yes",
    )
    db.toggle_artifact_approval(
        artifact_id=tokyo_stays["id"],
        option_id="stay-shinjuku",
        user_email=leo["email"],
        user_name=leo["name"],
        vote="yes",
    )
    db.toggle_artifact_approval(
        artifact_id=tokyo_stays["id"],
        option_id="stay-aoyama",
        user_email=sample_email,
        user_name=sample_name,
        vote="maybe",
    )
    db.add_artifact_comment(
        artifact_id=tokyo_stays["id"],
        option_id="stay-aoyama",
        user_email=sample_email,
        user_name=sample_name,
        body="Aoyama is calmer at night—let's check room square footage before locking.",
    )

    # Voting Board 4: Kyoto Food & Activities Shortlist
    kyoto_food = db.upsert_artifact(
        trip_id=japan["id"],
        slug="kyoto-food-sights",
        stage="schedule",
        template_type="activity_food_shortlist",
        title="Kyoto Food, Temples & Walks",
        summary="Top family picks for morning temple routes and evening dining",
        leg_id=kyoto_leg["id"],
        data={
            "template_type": "activity_food_shortlist",
            "stage": "schedule",
            "title": "Kyoto Food, Temples & Walks",
            "summary": "Top family picks for morning temple routes and evening dining",
            "leg_name": "Kyoto",
            "options": [
                {
                    "id": "act-fushimi",
                    "name": "Fushimi Inari Dawn Loop",
                    "category": "sight",
                    "neighborhood": "Fushimi",
                    "best_time": "morning",
                    "duration_hours": 2.5,
                    "reservation_needed": False,
                    "estimated_cost": 0,
                    "currency": "USD",
                    "address": "68 Fukakusa Yabunouchicho, Fushimi Ward, Kyoto",
                    "local_address": "〒612-0882 京都市伏見区深草薮之内町68",
                    "lat": 34.9671,
                    "lng": 135.7727,
                    "why_go": "Thousands of vermilion torii gates winding through quiet cedar forest above the city.",
                    "tips": "Arrive by 7:15 AM and hike past the Yotsutsuji viewpoint to leave crowds behind.",
                },
                {
                    "id": "act-nishiki",
                    "name": "Nishiki Market Grazing Lunch",
                    "category": "food",
                    "neighborhood": "Central Kyoto",
                    "best_time": "morning",
                    "duration_hours": 1.5,
                    "reservation_needed": False,
                    "estimated_cost": 48,
                    "currency": "USD",
                    "address": "609 Nishidaimonjicho, Nakagyo Ward, Kyoto",
                    "local_address": "〒604-8054 京都市中京区西大文字町609",
                    "lat": 35.0050,
                    "lng": 135.7649,
                    "why_go": "Historic covered market for sesame dumplings, yuba, matcha soft serve, and knife shops.",
                    "tips": "Eat standing next to each stall rather than walking while eating.",
                },
                {
                    "id": "act-pontocho",
                    "name": "Pontocho Alley Obanzai Dinner",
                    "category": "food",
                    "neighborhood": "Pontocho / Kamo River",
                    "best_time": "dinner",
                    "duration_hours": 2.0,
                    "reservation_needed": True,
                    "estimated_cost": 145,
                    "currency": "USD",
                    "address": "Pontocho-dori, Nakagyo Ward, Kyoto",
                    "local_address": "〒604-8015 京都市中京区先斗町通",
                    "lat": 35.0067,
                    "lng": 135.7711,
                    "why_go": "Seasonal Kyoto home-style small plates overlooking the Kamo River.",
                    "tips": "Book counter seats 3 weeks in advance.",
                },
            ],
        },
        created_by_email=leo["email"],
        created_by_name=leo["name"],
    )
    for opt_id in ("act-fushimi", "act-nishiki", "act-pontocho"):
        db.toggle_artifact_approval(
            artifact_id=kyoto_food["id"],
            option_id=opt_id,
            user_email=maya["email"],
            user_name=maya["name"],
            vote="yes",
        )
    db.toggle_artifact_approval(
        artifact_id=kyoto_food["id"],
        option_id="act-fushimi",
        user_email=leo["email"],
        user_name=leo["name"],
        vote="yes",
    )

    # Voting Board 5: Prep & Packing Checklist (offline Pocket Plan ready)
    db.upsert_artifact(
        trip_id=japan["id"],
        slug="japan-prep-checklist",
        stage="schedule",
        template_type="prep_checklist",
        title="Japan Pre-Trip Checklist",
        summary="Key reservations, IC cards, and rail prep for offline reference",
        data={
            "template_type": "prep_checklist",
            "stage": "schedule",
            "title": "Japan Pre-Trip Checklist",
            "summary": "Key reservations, IC cards, and rail prep for offline reference",
            "groups": [
                {
                    "id": "grp-bookings",
                    "name": "Advance Bookings",
                    "items": [
                        {
                            "id": "chk-shinkansen",
                            "text": "Reserve Kyoto → Tokyo Shinkansen seats (D/E Mount Fuji side) on SmartEX",
                            "due_timing": "30 days before",
                            "checked": True,
                            "notes": "Link directly to Suica IC cards in Apple Wallet.",
                            "link": "",
                        },
                        {
                            "id": "chk-teamlab",
                            "text": "Book teamLab Borderless morning entry tickets",
                            "due_timing": "30 days before",
                            "checked": False,
                            "notes": "Aim for 10:00 AM slot on Day 6.",
                            "link": "",
                        },
                    ],
                },
                {
                    "id": "grp-transit",
                    "name": "Connectivity & Transit",
                    "items": [
                        {
                            "id": "chk-suica",
                            "text": "Load Welcome Suica / Apple Wallet IC cards (¥5,000 each)",
                            "due_timing": "1 week before",
                            "checked": False,
                            "notes": "Works on Kyoto buses, Tokyo metro, and convenience stores.",
                            "link": "",
                        },
                        {
                            "id": "chk-esim",
                            "text": "Activate Japan data eSIM profiles before boarding",
                            "due_timing": "1 day before",
                            "checked": False,
                            "notes": "",
                            "link": "",
                        },
                    ],
                },
            ],
        },
        created_by_email=sample_email,
        created_by_name=sample_name,
    )

    # Canonical Decisions (1 decided destination, 1 booked flight, 1 to_book Kyoto hotel)
    db.create_decision(
        trip_id=japan["id"],
        stage="destinations",
        title="Kyoto (4n) + Tokyo (4n) Spring Loop",
        summary="Classic rail loop minimizing hotel hops while giving each city four full days.",
        booking_status="decided",
        locked_by_email=sample_email,
        locked_by_name=sample_name,
    )
    db.create_decision(
        trip_id=japan["id"],
        stage="flights",
        artifact_id=flights_art["id"],
        option_id="flt-ana-hnd",
        title="NH 177 SEA → HND Nonstop (3 travelers)",
        summary="Depart 13:15 → Arrive Haneda 16:10 (+1) · Standard Economy",
        details={"direction_or_leg": "Outbound (Seattle → Tokyo Haneda)", "date": kyoto_start.isoformat()},
        booking_status="booked",
        confirmation_code="NH842K",
        estimated_cost=3540.0,
        currency="USD",
        locked_by_email=sample_email,
        locked_by_name=sample_name,
    )
    db.create_decision(
        trip_id=japan["id"],
        stage="accommodations",
        leg_id=kyoto_leg["id"],
        artifact_id=kyoto_stays["id"],
        option_id="stay-higashiyama",
        title="Higashiyama Machiya Inn (Kyoto · 4 nights)",
        summary="Quiet townhouse base in Higashiyama — unanimous family vote, ready to book.",
        details={
            "address": "412 Shinmonzen-dori, Higashiyama Ward, Kyoto",
            "local_address": "〒605-0082 京都市東山区新門前通412",
            "lat": 35.0074,
            "lng": 135.7747,
        },
        booking_status="to_book",
        booking_url="https://example.com/higashiyama-machiya",
        estimated_cost=1180.0,
        currency="USD",
        locked_by_email=sample_email,
        locked_by_name=sample_name,
    )

    # Day-by-Day Schedule Items (with approvals, comments, coords, & Japanese local_address)
    d1 = kyoto_start.isoformat()
    d2 = (kyoto_start + timedelta(days=1)).isoformat()
    d3 = (kyoto_start + timedelta(days=2)).isoformat()
    d5 = tokyo_start.isoformat()
    d6 = (tokyo_start + timedelta(days=1)).isoformat()

    item_fushimi = db.create_schedule_item(
        trip_id=japan["id"],
        leg_id=kyoto_leg["id"],
        day_date=d2,
        day_index=2,
        time_slot="morning",
        start_time="07:30",
        end_time="10:00",
        title="Fushimi Inari Dawn Loop",
        category="sight",
        location_name="Fushimi Inari Taisha",
        address="68 Fukakusa Yabunouchicho, Fushimi Ward, Kyoto",
        local_address="〒612-0882 京都市伏見区深草薮之内町68",
        lat=34.9671,
        lng=135.7727,
        notes="Jet lag makes an early 7:30 AM start easy — hike up to Yotsutsuji overlook.",
        booking_status="idea",
        source_artifact_id=kyoto_food["id"],
        source_option_id="act-fushimi",
        created_by_email=sample_email,
        created_by_name=sample_name,
    )
    db.create_schedule_item(
        trip_id=japan["id"],
        leg_id=kyoto_leg["id"],
        day_date=d1,
        day_index=1,
        time_slot="evening",
        start_time="19:30",
        title="Arrival & Gion Shirakawa Evening Walk",
        category="sight",
        location_name="Gion Shirakawa",
        address="Shinbashi-dori, Higashiyama Ward, Kyoto",
        local_address="〒605-0087 京都市東山区新橋通",
        lat=35.0056,
        lng=135.7734,
        notes="Easy stroll along the canal after hotel check-in, then casual ramen nearby.",
        booking_status="idea",
        estimated_cost=45.0,
        currency="USD",
        created_by_email=sample_email,
        created_by_name=sample_name,
    )
    item_nishiki = db.create_schedule_item(
        trip_id=japan["id"],
        leg_id=kyoto_leg["id"],
        day_date=d2,
        day_index=2,
        time_slot="afternoon",
        start_time="12:00",
        end_time="13:45",
        title="Nishiki Market Tasting Lunch",
        category="food",
        location_name="Nishiki Market",
        address="609 Nishidaimonjicho, Nakagyo Ward, Kyoto",
        local_address="〒604-8054 京都市中京区西大文字町609",
        lat=35.0050,
        lng=135.7649,
        notes="Sample sesame dumplings, tamagoyaki, and Uji matcha before Teramachi shopping.",
        booking_status="idea",
        estimated_cost=55.0,
        currency="USD",
        source_artifact_id=kyoto_food["id"],
        source_option_id="act-nishiki",
        created_by_email=maya["email"],
        created_by_name=maya["name"],
    )
    item_pontocho = db.create_schedule_item(
        trip_id=japan["id"],
        leg_id=kyoto_leg["id"],
        day_date=d2,
        day_index=2,
        time_slot="dinner",
        start_time="18:30",
        title="Pontocho Alley Obanzai Dinner",
        category="food",
        location_name="Pontocho Alley",
        address="Pontocho-dori, Nakagyo Ward, Kyoto",
        local_address="〒604-8015 京都市中京区先斗町通",
        lat=35.0067,
        lng=135.7711,
        notes="Confirmed counter reservation for 3; ask for seasonal bamboo shoots.",
        booking_status="booked",
        confirmation_code="KY-9921",
        estimated_cost=145.0,
        currency="USD",
        source_artifact_id=kyoto_food["id"],
        source_option_id="act-pontocho",
        created_by_email=sample_email,
        created_by_name=sample_name,
    )
    db.create_schedule_item(
        trip_id=japan["id"],
        leg_id=kyoto_leg["id"],
        day_date=d3,
        day_index=3,
        time_slot="morning",
        start_time="08:30",
        end_time="12:30",
        title="Arashiyama Bamboo Grove & Okochi Sanso Garden",
        category="sight",
        location_name="Arashiyama",
        address="Sagaogurayama, Ukyo Ward, Kyoto",
        local_address="〒616-8394 京都市右京区嵯峨小倉山",
        lat=35.0170,
        lng=135.6713,
        notes="Okochi Sanso ticket includes matcha & sweet overlooking the Hozu river valley.",
        booking_status="idea",
        estimated_cost=30.0,
        currency="USD",
        created_by_email=leo["email"],
        created_by_name=leo["name"],
    )
    db.create_schedule_item(
        trip_id=japan["id"],
        leg_id=tokyo_leg["id"],
        day_date=d5,
        day_index=5,
        time_slot="morning",
        start_time="10:12",
        end_time="12:27",
        title="Shinkansen Nozomi 222: Kyoto → Tokyo",
        category="transit",
        location_name="Kyoto Station Shinkansen Gate",
        address="Higashishiokoji Kamadonocho, Shimogyo Ward, Kyoto",
        local_address="〒600-8216 京都市下京区東塩小路釜殿町",
        lat=34.9858,
        lng=135.7588,
        notes="Pick up ekiben bento boxes at the platform; seats 8D/8E/9E for Mount Fuji views.",
        booking_status="booked",
        confirmation_code="EX-4108",
        estimated_cost=285.0,
        currency="USD",
        created_by_email=sample_email,
        created_by_name=sample_name,
    )
    db.create_schedule_item(
        trip_id=japan["id"],
        leg_id=tokyo_leg["id"],
        day_date=d6,
        day_index=6,
        time_slot="afternoon",
        start_time="14:00",
        title="Meiji Jingu & Omotesando Backstreets Walk",
        category="sight",
        location_name="Meiji Jingu Shrine",
        address="1-1 Yoyogikamizonocho, Shibuya-ku, Tokyo",
        local_address="〒151-8557 東京都渋谷区代々木神園町1-1",
        lat=35.6764,
        lng=139.6993,
        notes="Shade through the shrine forest, then coffee and architecture along Cat Street.",
        booking_status="idea",
        estimated_cost=25.0,
        currency="USD",
        created_by_email=maya["email"],
        created_by_name=maya["name"],
    )
    # Unscheduled Ideas Pool items
    db.create_schedule_item(
        trip_id=japan["id"],
        leg_id=tokyo_leg["id"],
        title="Yanaka Ginza Old-Town Stroll & Nezu Shrine",
        category="sight",
        location_name="Yanaka, Taito-ku",
        lat=35.7276,
        lng=139.7656,
        notes="Great rain-flexible afternoon backup if we want a quieter neighborhood.",
        booking_status="idea",
        created_by_email=leo["email"],
        created_by_name=leo["name"],
    )
    db.create_schedule_item(
        trip_id=japan["id"],
        leg_id=tokyo_leg["id"],
        title="Kamakura Coastal Day Trip (Great Buddha & Enoden Train)",
        category="day_trip",
        location_name="Kamakura Station",
        lat=35.3192,
        lng=139.5467,
        notes="1 hour on JR Yokosuka Line — ideal if Day 7 has clear weather.",
        booking_status="idea",
        estimated_cost=60.0,
        currency="USD",
        created_by_email=maya["email"],
        created_by_name=maya["name"],
    )

    # Schedule approvals & comments
    for item in (item_fushimi, item_nishiki, item_pontocho):
        db.toggle_schedule_approval(
            item_id=item["id"],
            user_email=maya["email"],
            user_name=maya["name"],
            vote="yes",
        )
        db.toggle_schedule_approval(
            item_id=item["id"],
            user_email=leo["email"],
            user_name=leo["name"],
            vote="yes",
        )
    db.toggle_schedule_approval(
        item_id=item_fushimi["id"],
        user_email=sample_email,
        user_name=sample_name,
        vote="yes",
    )
    db.add_schedule_comment(
        item_id=item_fushimi["id"],
        user_email=leo["email"],
        user_name=leo["name"],
        body="Should we grab coffee and onigiri at the convenience store before boarding the Keihan train?",
    )
    db.add_schedule_comment(
        item_id=item_pontocho["id"],
        user_email=maya["email"],
        user_name=maya["name"],
        body="Counter seats confirmed — remember to arrive 10 minutes early since Pontocho gets busy at 6:30 PM.",
    )

    # Pre-seeded multi-speaker AI planner turns thread
    turn1 = db.create_turn(
        trip_id=japan["id"],
        user_id=maya["id"],
        user_email=maya["email"],
        user_name=maya["name"],
        auth_mode="api_key",
        stage_context="accommodations",
        user_prompt="Can you compare 3 walkable Kyoto neighborhoods for our 4-night stay and flag luggage forwarding options?",
        attachments=[],
        model="gemini-4-neon-medium",
        effort="high",
    )
    db.finish_turn(
        turn1["id"],
        status="SUCCESS",
        response_md=(
            "I built a 3-way stay board comparing **Higashiyama**, **Kawaramachi**, and **Arashiyama** with nightly "
            "estimates, transit tradeoffs, and coordinates: [Open Kyoto Boutique Stays Shortlist](artifact://kyoto-stays).\n\n"
            "- **Best overall fit:** *Higashiyama Machiya Inn* keeps morning walks to Kiyomizu and Gion under 10 minutes "
            "and offers front-desk Takkyubin luggage forwarding to Tokyo (~¥2,400/bag next-day).\n"
            "- **Transit-first alternative:** *Kamo River Courtyard Hotel* sits right beside subway and bus lines if you prefer fewer walks."
        ),
        steps=[
            {
                "index": 0,
                "state": "DONE",
                "tool": "write_file",
                "detail": "artifacts/kyoto-stays/data.json",
                "duration": 0.4,
                "has_error": False,
            }
        ],
        input_tokens=1850,
        output_tokens=420,
        thinking_tokens=210,
        cache_read_tokens=0,
        duration_seconds=2.9,
    )
    turn2 = db.create_turn(
        trip_id=japan["id"],
        user_id=str(user["id"]),
        user_email=sample_email,
        user_name=sample_name,
        auth_mode="api_key",
        stage_context="schedule",
        user_prompt="We all voted yes on Higashiyama! Sketch Day 2 in Kyoto so we beat crowds at Fushimi Inari without rushing dinner.",
        attachments=[],
        model="gemini-4-neon-medium",
        effort="high",
    )
    db.finish_turn(
        turn2["id"],
        status="SUCCESS",
        response_md=(
            "Here is a relaxed Day 2 flow anchored from Higashiyama:\n\n"
            "1. **07:30 — Fushimi Inari Dawn Loop:** Take the direct Keihan Line (12 min) from Gion-Shijo so you hit the gates before tour groups arrive.\n"
            "2. **12:00 — Nishiki Market Grazing Lunch:** Return north for a slow food crawl and mid-afternoon break at the machiya.\n"
            "3. **18:30 — Pontocho Alley Obanzai Dinner:** Easy 10-minute walk across the Kamo River.\n\n"
            "All three stops are on the Day 2 timeline and plotted on the map—check [Open Kyoto Food, Temples & Walks](artifact://kyoto-food-sights) for backup picks."
        ),
        steps=[
            {
                "index": 0,
                "state": "DONE",
                "tool": "read_file",
                "detail": "trip_state.json",
                "duration": 0.15,
                "has_error": False,
            }
        ],
        input_tokens=2190,
        output_tokens=360,
        thinking_tokens=170,
        cache_read_tokens=1400,
        duration_seconds=2.3,
    )

    # Pre-seeded pending plan update from Maya (ready for 1-click Admin approval!)
    db.create_pending_plan_update(
        trip_id=japan["id"],
        turn_id=turn1["id"],
        proposed_by_email=maya["email"],
        proposed_by_name=maya["name"],
        summary="1 schedule item · teamLab Borderless Tokyo (10:00 AM booked entry)",
        payload={
            "summary": "1 schedule item · teamLab Borderless Tokyo (10:00 AM booked entry)",
            "legs": [],
            "decisions": [],
            "schedule_items": [
                {
                    "title": "teamLab Borderless — Azabudai Hills",
                    "leg_name": "Tokyo",
                    "day_date": d6,
                    "day_index": 6,
                    "time_slot": "morning",
                    "start_time": "10:00",
                    "end_time": "12:15",
                    "category": "experience",
                    "location_name": "Azabudai Hills Garden Plaza B",
                    "address": "1-2-4 Azabudai, Minato-ku, Tokyo",
                    "local_address": "〒106-0041 東京都港区麻布台1-2-4 麻布台ヒルズ",
                    "lat": 35.6606,
                    "lng": 139.7407,
                    "notes": "Timed entry tickets for 3 travelers (Maya booked via official portal).",
                    "booking_status": "booked",
                    "confirmation_code": "TLB-3049",
                    "estimated_cost": 92.0,
                    "currency": "USD",
                }
            ],
            "current_stage": "",
        },
    )

    ensure_trip_workspace(cfg.trips_dir, db, japan["id"])

    return {
        "trips": 2,
        "legs": 3,
        "artifacts": 6,
        "decisions": 4,
        "schedule_items": 9,
        "turns": 2,
        "pending_plan_updates": 1,
    }


def _seed_near_cap_usage(db: Database, cfg: Settings, uid: str) -> None:
    limits = cfg.effective_limits()
    usd_lim = float(limits.get("member_monthly_usd_limit") or 0.0)
    tok_lim = int(limits.get("member_monthly_token_limit") or 0)
    existing = db.user_monthly_usage(uid)
    existing_tok = int(existing.get("input_tokens") or 0) + int(existing.get("output_tokens") or 0)
    existing_usd = float(existing.get("estimated_cost_usd") or 0.0)

    target_usd = round(usd_lim * 0.85, 2) if usd_lim > 0 else 4.25
    target_tokens = int(tok_lim * 0.85) if tok_lim > 0 else 1_700_000
    delta_tokens = max(0, target_tokens - existing_tok)
    delta_usd = round(max(0.0, target_usd - existing_usd), 4)
    if delta_tokens == 0 and delta_usd == 0.0:
        return
    in_tok = int(delta_tokens * 0.75)
    out_tok = max(0, delta_tokens - in_tok)
    db.record_api_usage(
        uid,
        workflow="sample_travel_turn",
        model="gemini-4-neon-medium",
        input_tokens=in_tok,
        output_tokens=out_tok,
        cost_usd=delta_usd,
    )


def seed_travel_sample(
    db: Database,
    cfg: Settings,
    user: dict[str, Any],
    scenario: str,
    _request: Request | None = None,
) -> dict[str, int]:
    """Seed one curated Travel Planner scenario into the sample user's isolated workspace."""
    uid = str(user["id"])
    if scenario == "empty":
        return {"trips": 0}
    counts = _seed_rich_trips(db, cfg, user, date.today())
    if scenario == "near_cap":
        _seed_near_cap_usage(db, cfg, uid)
        counts["api_usage"] = 1
    return counts


def build_travel_sample_provider(db: Database, cfg: Settings) -> SampleWorkspaceProvider:
    return SampleWorkspaceProvider(
        scenarios=TRAVEL_SAMPLE_SCENARIOS,
        default_scenario="rich",
        seed=lambda user, scenario, request=None: seed_travel_sample(db, cfg, user, scenario, request),
        reset=lambda user, _request=None: reset_travel_sample(db, cfg, user),
        has_data=lambda user, _request=None: has_travel_sample_data(db, user),
    )
